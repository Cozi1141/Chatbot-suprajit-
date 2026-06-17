"""Handles reading documents (PDF, PPTX, DOCX, TXT) and building the FAISS index."""

import os
import json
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

from app.config import STORAGE_PATH, DEPARTMENTS
from app.bedrock_client import call_vision_sync


def ensure_storage_dirs():
    """Create all required storage directories."""
    for dept in DEPARTMENTS:
        os.makedirs(os.path.join(STORAGE_PATH, dept), exist_ok=True)
    os.makedirs(os.path.join(STORAGE_PATH, "Visual_Assets"), exist_ok=True)
    os.makedirs(os.path.join(STORAGE_PATH, "Generated_Diagrams"), exist_ok=True)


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


def build_index(status_callback=None):
    """
    Read all documents from storage, optionally describe PDF pages with vision,
    and build a FAISS vector index. Returns the FAISS db or None.
    """
    def status(msg):
        if status_callback:
            status_callback(msg)
        print(msg)

    ensure_storage_dirs()
    vision_cache = load_vision_cache()
    all_docs = []
    visuals_dir = os.path.join(STORAGE_PATH, "Visual_Assets")

    for dept in DEPARTMENTS:
        dept_path = os.path.join(STORAGE_PATH, dept)
        if not os.path.exists(dept_path):
            continue

        for filename in os.listdir(dept_path):
            filepath = os.path.join(dept_path, filename)
            if not os.path.isfile(filepath):
                continue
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
                            page_text = f"[Page {page_idx + 1} of {filename} - image only]"
                        if visual_desc:
                            combined = page_text + "\n\n[VISUAL ANALYSIS]\n" + visual_desc
                        else:
                            combined = page_text

                        all_docs.append(Document(
                            page_content=combined,
                            metadata={
                                "filename": filename,
                                "filepath": filepath,
                                "department": dept,
                                "page_number": page_idx + 1,
                                "total_pages": len(doc),
                                "img": img_path,
                                "visual_description": visual_desc,
                                "has_diagram": any(
                                    k in visual_desc.lower()
                                    for k in ("diagram", "block", "flowchart")
                                ),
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
                                "department": dept,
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
                            "department": dept,
                            "page_number": 1,
                        })
                        all_docs.append(d)

                else:
                    loader = TextLoader(filepath, encoding="utf-8", autodetect_encoding=True)
                    for d in loader.load():
                        d.metadata.update({
                            "filename": filename,
                            "filepath": filepath,
                            "department": dept,
                            "page_number": 1,
                        })
                        all_docs.append(d)

            except Exception as e:
                print(f"Skipping {filename}: {e}")

    save_vision_cache(vision_cache)

    if not all_docs:
        status("No documents found.")
        return None

    splitter = RecursiveCharacterTextSplitter(chunk_size=800, chunk_overlap=200)
    chunks = splitter.split_documents(all_docs)
    status(f"Indexed {len(all_docs)} pages into {len(chunks)} chunks.")

    status("Building FAISS embeddings...")
    embeddings = HuggingFaceEmbeddings(
        model_name="nomic-ai/nomic-embed-text-v1.5",
        model_kwargs={"trust_remote_code": True},
    )
    db = FAISS.from_documents(chunks, embeddings)
    status("Index ready.")
    return db
