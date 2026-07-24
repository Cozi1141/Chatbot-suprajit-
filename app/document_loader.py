"""Handles reading documents (PDF, PPTX, DOCX, TXT, Excel, CSV) and building the FAISS index."""

import os
import json
import hashlib
import base64
from io import BytesIO

import fitz  # PyMuPDF
import pptx
from PIL import Image
from langchain_community.document_loaders import TextLoader, Docx2txtLoader
from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter
from langchain_huggingface import HuggingFaceEmbeddings
from langchain_community.vectorstores import FAISS

from app.config import STORAGE_PATH, DEPARTMENTS, DOCUMENTS_DIR
from app.bedrock_client import call_vision_sync

# OCR for image-heavy PDFs
try:
    from paddleocr import PaddleOCR
    OCR_AVAILABLE = True
except ImportError:
    OCR_AVAILABLE = False
    print("Warning: PaddleOCR not installed - image-heavy PDFs will extract less text")

# Excel support
try:
    import openpyxl
    EXCEL_AVAILABLE = True
except ImportError:
    EXCEL_AVAILABLE = False
    print("Warning: openpyxl not installed - Excel files won't be processed")

import csv

FAISS_INDEX_DIR = os.path.join(STORAGE_PATH, "faiss_index")
FILE_MANIFEST_PATH = os.path.join(STORAGE_PATH, "file_manifest.json")
CHUNKS_CACHE_PATH = os.path.join(STORAGE_PATH, "chunks_cache.json")


def ensure_storage_dirs():
    """Create all required storage directories."""
    # Flat documents directory
    os.makedirs(os.path.join(STORAGE_PATH, DOCUMENTS_DIR), exist_ok=True)
    os.makedirs(os.path.join(STORAGE_PATH, "Visual_Assets"), exist_ok=True)
    os.makedirs(os.path.join(STORAGE_PATH, "Generated_Diagrams"), exist_ok=True)
    os.makedirs(os.path.join(STORAGE_PATH, "Attachments"), exist_ok=True)
    os.makedirs(FAISS_INDEX_DIR, exist_ok=True)
    # Legacy department dirs for migration
    for dept in DEPARTMENTS:
        os.makedirs(os.path.join(STORAGE_PATH, dept), exist_ok=True)


def _file_fingerprint(filepath):
    """Return a hash based on file path, size, and modification time."""
    st = os.stat(filepath)
    key = f"{filepath}|{st.st_size}|{int(st.st_mtime)}"
    return hashlib.md5(key.encode()).hexdigest()


def _compute_current_manifest():
    """Scan the documents folder and legacy dept folders, compute fingerprints."""
    manifest = {}
    # Main documents folder
    docs_path = os.path.join(STORAGE_PATH, DOCUMENTS_DIR)
    if os.path.exists(docs_path):
        for filename in os.listdir(docs_path):
            filepath = os.path.join(docs_path, filename)
            if os.path.isfile(filepath):
                manifest[filepath] = _file_fingerprint(filepath)
    # Legacy department folders
    for dept in DEPARTMENTS:
        dept_path = os.path.join(STORAGE_PATH, dept)
        if not os.path.exists(dept_path):
            continue
        for filename in os.listdir(dept_path):
            filepath = os.path.join(dept_path, filename)
            if os.path.isfile(filepath):
                manifest[filepath] = _file_fingerprint(filepath)
    return manifest


def _load_saved_manifest():
    """Load the previously saved file manifest."""
    if not os.path.exists(FILE_MANIFEST_PATH):
        return None
    try:
        with open(FILE_MANIFEST_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _save_manifest(manifest):
    """Save the current file manifest to disk."""
    with open(FILE_MANIFEST_PATH, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)


def _has_files_changed():
    """Check if any files have been added, removed, or modified since last index."""
    saved = _load_saved_manifest()
    if saved is None:
        return True
    current = _compute_current_manifest()
    return current != saved


def _load_cached_index():
    """Load the FAISS index from disk if it exists."""
    index_path = os.path.join(FAISS_INDEX_DIR, "index.faiss")
    if not os.path.exists(index_path):
        return None
    try:
        return FAISS.load_local(FAISS_INDEX_DIR, _get_embeddings(), allow_dangerous_deserialization=True)
    except Exception as e:
        print(f"Failed to load cached index: {e}")
        return None


def _save_index(db):
    """Save the FAISS index to disk."""
    try:
        db.save_local(FAISS_INDEX_DIR)
    except Exception as e:
        print(f"Failed to save index: {e}")


def get_vision_cache_path():
    return os.path.join(STORAGE_PATH, "vision_cache.json")


def load_vision_cache():
    path = get_vision_cache_path()
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_vision_cache(cache):
    try:
        with open(get_vision_cache_path(), "w", encoding="utf-8") as f:
            json.dump(cache, f, indent=2)
    except Exception as e:
        print(f"Warning: Could not save vision cache: {e}")


def vision_cache_key(filepath, page_num):
    try:
        st = os.stat(filepath)
        return f"{filepath}|p{page_num}|{st.st_size}|{int(st.st_mtime)}"
    except OSError:
        return f"{filepath}|p{page_num}|nostat"


def extract_text_with_ocr(img_path) -> str:
    """Extract text from image using PaddleOCR."""
    if not OCR_AVAILABLE:
        return ""
    try:
        ocr = PaddleOCR(use_angle_cls=True, lang='en')
        result = ocr.ocr(img_path, cls=True)
        if result:
            text_lines = []
            for line in result:
                for word_info in line:
                    text_lines.append(word_info[1])
            return " ".join(text_lines)
        return ""
    except Exception as e:
        print(f"OCR failed for {img_path}: {e}")
        return ""


def downscale_image(img_path, max_dim=1024) -> bytes:
    """Resize image for vision model to prevent timeouts."""
    with Image.open(img_path) as im:
        im = im.convert("RGB")
        w, h = im.size
        scale = min(max_dim / w, max_dim / h, 1.0)
        if scale < 1.0:
            im = im.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)
        buf = BytesIO()
        im.save(buf, format="PNG", optimize=True)
        return buf.getvalue()


def describe_page_with_vision(img_path, filename, page_num) -> str:
    """Use Bedrock vision to describe a PDF page."""
    if not os.path.exists(img_path):
        return ""

    try:
        image_bytes = downscale_image(img_path)
        prompt = (
            f"Analyze page {page_num} of '{filename}' briefly.\n\n"
            "Respond in EXACTLY this format:\n"
            "TYPE: <cover | text | diagram | table | chart | mixed>\n"
            "TOPIC: <one short line>\n"
            "COMPONENTS: <comma-separated list if diagram, else 'none'>\n"
            "SUMMARY: <one sentence>\n\n"
            "Keep total response under 100 words."
        )
        return call_vision_sync(image_bytes, prompt, max_tokens=300)
    except Exception as e:
        print(f"Vision failed for {filename} p{page_num}: {e}")
        return ""


def _load_excel_file(filepath, filename):
    """Load Excel (.xlsx, .xls) file into Document objects with sheet/row awareness."""
    docs = []
    if not EXCEL_AVAILABLE:
        print(f"Skipping {filename}: openpyxl not installed")
        return docs

    try:
        wb = openpyxl.load_workbook(filepath, read_only=True, data_only=True)
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            rows = list(ws.iter_rows(values_only=True))
            if not rows:
                continue

            # First row as headers
            headers = [str(cell) if cell is not None else f"Col{i}" for i, cell in enumerate(rows[0])]

            # Process in chunks of 20 rows for better retrieval granularity
            chunk_size = 20
            for chunk_start in range(1, len(rows), chunk_size):
                chunk_rows = rows[chunk_start:chunk_start + chunk_size]
                chunk_text_parts = []
                chunk_text_parts.append(f"Sheet: {sheet_name}")
                chunk_text_parts.append(f"Columns: {', '.join(headers)}")
                chunk_text_parts.append(f"Rows {chunk_start + 1} to {chunk_start + len(chunk_rows)}:")
                chunk_text_parts.append("")

                for row_idx, row in enumerate(chunk_rows):
                    row_parts = []
                    for col_idx, cell in enumerate(row):
                        if cell is not None:
                            header = headers[col_idx] if col_idx < len(headers) else f"Col{col_idx}"
                            row_parts.append(f"{header}: {cell}")
                    if row_parts:
                        chunk_text_parts.append(f"  Row {chunk_start + row_idx + 1}: {' | '.join(row_parts)}")

                chunk_text = "\n".join(chunk_text_parts)
                docs.append(Document(
                    page_content=chunk_text,
                    metadata={
                        "filename": filename,
                        "filepath": filepath,
                        "page_number": chunk_start,
                        "total_pages": len(rows) - 1,
                        "sheet_name": sheet_name,
                        "headers": headers,
                        "file_type": "excel",
                    },
                ))
        wb.close()
    except Exception as e:
        print(f"Error loading Excel file {filename}: {e}")

    return docs


def _load_csv_file(filepath, filename):
    """Load CSV file into Document objects."""
    docs = []
    try:
        with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
            # Detect delimiter
            sample = f.read(4096)
            f.seek(0)
            try:
                dialect = csv.Sniffer().sniff(sample)
                reader = csv.reader(f, dialect)
            except csv.Error:
                reader = csv.reader(f)

            rows = list(reader)
            if not rows:
                return docs

            headers = rows[0]

            # Process in chunks
            chunk_size = 20
            for chunk_start in range(1, len(rows), chunk_size):
                chunk_rows = rows[chunk_start:chunk_start + chunk_size]
                chunk_text_parts = []
                chunk_text_parts.append(f"File: {filename}")
                chunk_text_parts.append(f"Columns: {', '.join(headers)}")
                chunk_text_parts.append(f"Rows {chunk_start + 1} to {chunk_start + len(chunk_rows)}:")
                chunk_text_parts.append("")

                for row_idx, row in enumerate(chunk_rows):
                    row_parts = []
                    for col_idx, cell in enumerate(row):
                        if cell and cell.strip():
                            header = headers[col_idx] if col_idx < len(headers) else f"Col{col_idx}"
                            row_parts.append(f"{header}: {cell.strip()}")
                    if row_parts:
                        chunk_text_parts.append(f"  Row {chunk_start + row_idx + 1}: {' | '.join(row_parts)}")

                chunk_text = "\n".join(chunk_text_parts)
                docs.append(Document(
                    page_content=chunk_text,
                    metadata={
                        "filename": filename,
                        "filepath": filepath,
                        "page_number": chunk_start,
                        "total_pages": len(rows) - 1,
                        "headers": headers,
                        "file_type": "csv",
                    },
                ))
    except Exception as e:
        print(f"Error loading CSV file {filename}: {e}")

    return docs


def _load_files(file_paths, status_callback=None):
    """Load documents from a list of file paths. Returns list of Document objects."""
    def status(msg):
        if status_callback:
            status_callback(msg)
        print(msg)

    vision_cache = load_vision_cache()
    all_docs = []
    visuals_dir = os.path.join(STORAGE_PATH, "Visual_Assets")

    for filepath in file_paths:
        filename = os.path.basename(filepath)
        ext = os.path.splitext(filename)[1].lower()

        try:
            if ext == ".pdf":
                doc = fitz.open(filepath)
                for page_idx in range(len(doc)):
                    page = doc[page_idx]
                    page_text = page.get_text().strip()

                    mat = fitz.Matrix(2.0, 2.0)
                    pix = page.get_pixmap(matrix=mat)
                    img_filename = f"{filename}_page_{page_idx + 1}.png"
                    img_path = os.path.join(visuals_dir, img_filename)
                    pix.save(img_path)

                    if not page_text and OCR_AVAILABLE:
                        status(f"Extracting text via OCR: {filename} page {page_idx + 1}...")
                        ocr_text = extract_text_with_ocr(img_path)
                        if ocr_text:
                            page_text = ocr_text.strip()

                    cache_key = vision_cache_key(filepath, page_idx + 1)
                    if cache_key in vision_cache:
                        visual_desc = vision_cache[cache_key]
                    else:
                        status(f"Analyzing {filename} page {page_idx + 1}...")
                        visual_desc = describe_page_with_vision(img_path, filename, page_idx + 1)
                        if visual_desc:
                            vision_cache[cache_key] = visual_desc
                            if (page_idx + 1) % 3 == 0:
                                save_vision_cache(vision_cache)

                    if not page_text:
                        page_text = f"[Page {page_idx + 1} of {filename} - no extractable text]"

                    # Only embed actual document text into FAISS — vision
                    # descriptions are stored in metadata for image retrieval
                    # but NOT in page_content to avoid polluting text search
                    # (e.g. "architecture" in vision desc matching datasheet pages)
                    all_docs.append(Document(
                        page_content=page_text,
                        metadata={
                            "filename": filename,
                            "filepath": filepath,
                            "page_number": page_idx + 1,
                            "total_pages": len(doc),
                            "img": img_path,
                            "visual_description": visual_desc,
                            "has_diagram": any(
                                k in visual_desc.lower()
                                for k in ("diagram", "block", "flowchart", "schematic", "circuit")
                            ) if visual_desc else False,
                        },
                    ))
                doc.close()

            elif ext in (".pptx", ".ppt"):
                prs = pptx.Presentation(filepath)
                for slide_idx, slide in enumerate(prs.slides):
                    slide_text = []
                    for shape in slide.shapes:
                        if hasattr(shape, "text") and shape.text.strip():
                            slide_text.append(shape.text.strip())
                    text = "\n".join(slide_text) if slide_text else f"[Slide {slide_idx + 1}]"
                    all_docs.append(Document(
                        page_content=text,
                        metadata={
                            "filename": filename,
                            "filepath": filepath,
                            "page_number": slide_idx + 1,
                            "total_pages": len(prs.slides),
                        },
                    ))

            elif ext in (".docx", ".doc"):
                loader = Docx2txtLoader(filepath)
                for d in loader.load():
                    d.metadata.update({
                        "filename": filename,
                        "filepath": filepath,
                        "page_number": 1,
                    })
                    all_docs.append(d)

            elif ext in (".xlsx", ".xls"):
                excel_docs = _load_excel_file(filepath, filename)
                all_docs.extend(excel_docs)
                if excel_docs:
                    status(f"Loaded {filename}: {len(excel_docs)} chunks from spreadsheet")

            elif ext == ".csv":
                csv_docs = _load_csv_file(filepath, filename)
                all_docs.extend(csv_docs)
                if csv_docs:
                    status(f"Loaded {filename}: {len(csv_docs)} chunks from CSV")

            else:
                loader = TextLoader(filepath, encoding="utf-8", autodetect_encoding=True)
                for d in loader.load():
                    d.metadata.update({
                        "filename": filename,
                        "filepath": filepath,
                        "page_number": 1,
                    })
                    all_docs.append(d)

        except Exception as e:
            print(f"Skipping {filename}: {e}")

    save_vision_cache(vision_cache)
    return all_docs


class BGEEmbeddings(HuggingFaceEmbeddings):
    """HuggingFaceEmbeddings subclass that prepends BGE query instruction.
    BGE models need asymmetric retrieval: queries get a prefix, documents don't."""

    query_instruction: str = "Represent this sentence for searching relevant passages: "

    def embed_query(self, text: str) -> list[float]:
        return super().embed_query(self.query_instruction + text)


def _get_embeddings():
    """Return a shared embeddings instance."""
    if not hasattr(_get_embeddings, "_instance"):
        from app.config import EMBEDDING_MODEL
        encode_kwargs = {"normalize_embeddings": True}
        model_kwargs = {"trust_remote_code": True}

        if "bge" in EMBEDDING_MODEL.lower():
            _get_embeddings._instance = BGEEmbeddings(
                model_name=EMBEDDING_MODEL,
                model_kwargs=model_kwargs,
                encode_kwargs=encode_kwargs,
            )
        else:
            _get_embeddings._instance = HuggingFaceEmbeddings(
                model_name=EMBEDDING_MODEL,
                model_kwargs=model_kwargs,
                encode_kwargs=encode_kwargs,
            )
    return _get_embeddings._instance


def _get_changed_files():
    """Return list of files that are new or modified since last index."""
    saved = _load_saved_manifest()
    if saved is None:
        return None
    current = _compute_current_manifest()
    changed = []
    for filepath, fingerprint in current.items():
        if filepath not in saved or saved[filepath] != fingerprint:
            changed.append(filepath)
    for filepath in saved:
        if filepath not in current:
            return None
    return changed


def get_all_document_files():
    """Get all files from the documents folder and legacy dept folders."""
    all_files = []
    # Main documents dir
    docs_path = os.path.join(STORAGE_PATH, DOCUMENTS_DIR)
    if os.path.exists(docs_path):
        for filename in os.listdir(docs_path):
            filepath = os.path.join(docs_path, filename)
            if os.path.isfile(filepath):
                all_files.append(filepath)
    # Legacy department folders
    for dept in DEPARTMENTS:
        dept_path = os.path.join(STORAGE_PATH, dept)
        if not os.path.exists(dept_path):
            continue
        for filename in os.listdir(dept_path):
            filepath = os.path.join(dept_path, filename)
            if os.path.isfile(filepath):
                all_files.append(filepath)
    return all_files


def load_attachment(filepath, status_callback=None):
    """Load a single attachment file and return its documents (not added to index)."""
    return _load_files([filepath], status_callback=status_callback)


def build_index(status_callback=None, force=False):
    """
    Read all documents from storage, optionally describe PDF pages with vision,
    and build a FAISS vector index. Returns the FAISS db or None.
    Supports incremental indexing: only processes new/changed files.
    """
    def status(msg):
        if status_callback:
            status_callback(msg)
        print(msg)

    ensure_storage_dirs()

    if not force:
        changed_files = _get_changed_files()
        if changed_files is not None and len(changed_files) == 0:
            status("Loading cached index (no file changes detected)...")
            db = _load_cached_index()
            if db:
                status("Index ready (from cache).")
                return db
            status("Cache invalid, rebuilding...")
        elif changed_files is not None and len(changed_files) > 0:
            # Files changed — do a full rebuild so BM25 cache stays in sync
            status(f"{len(changed_files)} file(s) changed — rebuilding index...")
            force = True  # fall through to full rebuild

    # Full rebuild
    all_files = get_all_document_files()
    all_docs = _load_files(all_files, status_callback=status)

    if not all_docs:
        status("No documents found.")
        _save_manifest(_compute_current_manifest())
        return None

    splitter = RecursiveCharacterTextSplitter(
        chunk_size=1500, chunk_overlap=300,
        separators=["\n\n", "\n", ". ", "; ", ", ", " "],
    )
    chunks = splitter.split_documents(all_docs)
    status(f"Indexed {len(all_docs)} pages into {len(chunks)} chunks.")

    # Save chunks for BM25 retriever (needs raw text at runtime)
    _save_chunks_cache(chunks)

    status("Building FAISS embeddings...")
    db = FAISS.from_documents(chunks, _get_embeddings())

    status("Saving index to disk...")
    _save_index(db)
    _save_manifest(_compute_current_manifest())

    status("Index ready.")
    return db


def _save_chunks_cache(chunks):
    """Save chunk texts + metadata so BM25 can be built at runtime without re-parsing."""
    cache = []
    for doc in chunks:
        cache.append({
            "text": doc.page_content,
            "metadata": {k: v for k, v in doc.metadata.items() if isinstance(v, (str, int, float, bool, type(None)))},
        })
    try:
        with open(CHUNKS_CACHE_PATH, "w", encoding="utf-8") as f:
            json.dump(cache, f)
    except Exception as e:
        print(f"Warning: Could not save chunks cache: {e}")


def load_chunks_cache():
    """Load cached chunks for BM25. Returns list of Document objects."""
    if not os.path.exists(CHUNKS_CACHE_PATH):
        return None
    try:
        with open(CHUNKS_CACHE_PATH, "r", encoding="utf-8") as f:
            cache = json.load(f)
        return [Document(page_content=item["text"], metadata=item.get("metadata", {})) for item in cache]
    except Exception as e:
        print(f"Warning: Could not load chunks cache: {e}")
        return None
