# ==============================================================================
# SUPRABOT v9 — Enterprise Knowledge Assistant
# ==============================================================================
# Built on the v4 retrieval base (which worked exceptionally well) plus:
#   - Status indicator in header (Initializing / Ready / Not Ready)
#   - Send button is disabled until the bot is fully loaded
#   - Vision model (llava:13b) describes every PDF page during indexing,
#     so retrieval understands what diagrams actually contain
#   - Vision description cache (one small JSON file) — vision only runs on
#     new/changed files, restarts stay fast
#   - Memory tracks WHICH file/page was last shown, so follow-ups like
#     "improve it" or "modify that diagram" resolve correctly
#
# REQUIRED INSTALLATIONS (PyCharm terminal):
#   pip install langchain-community langchain-huggingface langchain-ollama
#   pip install langchain-text-splitters faiss-cpu langchain-core
#   pip install pymupdf python-pptx docx2txt pillow graphviz
#
# GRAPHVIZ SYSTEM BINARY:
#   https://graphviz.org/download/  (MSI installer, check "Add to PATH")
#
# OLLAMA MODELS — pull both:
#   ollama pull llama3.1:8b
#   ollama pull llava:13b
# ==============================================================================

import os
import re
import shutil
import string
import time
import json
import base64
import tkinter as tk
from tkinter import scrolledtext, filedialog, messagebox
import threading
from PIL import Image, ImageTk

import fitz  # PyMuPDF
import pptx
from langchain_community.document_loaders import TextLoader, Docx2txtLoader
from langchain_core.documents import Document as LangchainDocument
from langchain_core.messages import HumanMessage
from langchain_text_splitters import RecursiveCharacterTextSplitter
from langchain_huggingface import HuggingFaceEmbeddings
from langchain_ollama import ChatOllama
from langchain_community.vectorstores import FAISS

try:
    import graphviz as gv
    HAS_GRAPHVIZ = True
except ImportError:
    HAS_GRAPHVIZ = False
    print("⚠️ graphviz package not installed. Run: pip install graphviz")

# ==============================================================================
# CONFIGURATION
# ==============================================================================
OLLAMA_MODEL = "qwen2.5:32b"          # text reasoning + Graphviz generation
VISION_MODEL = "llava:13b"            # describes diagrams / pages visually
OLLAMA_BASE_URL = "http://127.0.0.1:11434"

LOGO_PATH = r"C:\Users\sel.nandakumar.k\Downloads\SUPRAJIT.NS.D.png"

BG_DARK = "#050505"
BG_CARD = "#1C1C1E"
ACCENT_PRIMARY = "#D946EF"
ACCENT_SECONDARY = "#8B5CF6"
ENTERPRISE_COLOR = "#10b981"
GENERAL_COLOR = "#3b82f6"
TEXT_WHITE = "#FFFFFF"
TEXT_GRAY = "#A1A1AA"
INPUT_BG = "#2C2C2E"

# Status indicator colors
STATUS_INIT_COLOR = "#F59E0B"   # amber
STATUS_READY_COLOR = "#10B981"  # green
STATUS_ERROR_COLOR = "#EF4444"  # red

# --- KEYWORD SETS (unchanged from v4) ---
VISUAL_KEYWORDS = [
    "diagram", "architecture", "image", "picture", "show", "visual",
    "display", "flowchart", "schematic", "fetch", "get", "block diagram",
]
MODIFY_KEYWORDS = [
    "modify", "update", "redesign", "change", "add", "remove",
    "integrate", "replace", "upgrade", "new design", "restructure",
    "refactor", "revise", "improve", "improved", "enhance", "enhanced",
    "better", "extend", "create new", "generate", "create", "draw",
    "provide improved", "provide me with",
]
ARCHITECTURE_KEYWORDS = [
    "architecture", "diagram", "flow", "schematic", "design",
    "system", "block diagram", "topology", "layout", "structure",
    "block", "circuit",
]
STOPWORDS = {
    "fetch", "get", "show", "me", "the", "a", "an", "of", "for", "is",
    "what", "where", "image", "picture", "display", "visual", "find",
    "give", "please", "can", "you", "this", "that", "it", "in", "to",
    "and", "how", "does", "do", "from", "with", "about",
}
DIAGRAM_PAGE_INDICATORS = [
    "block diagram", "architecture/block", "schematic", "flowchart",
    "circuit diagram", "system diagram", "pin", "connector", "interface",
    "regulator", "transceiver", "converter", "controller", "module",
    "gpio", "uart", "spi", "i2c", "can", "bus", "antenna",
]
# Words that signal a follow-up referring to something earlier in the chat
REFERENTIAL_WORDS = {
    "it", "this", "that", "these", "those", "current", "above", "shown",
    "previous", "same", "the diagram", "the architecture",
}


class ChatbotBackend:
    def __init__(self):
        self.llm = ChatOllama(
            model=OLLAMA_MODEL,
            temperature=0.1,
            num_ctx=16384,           # qwen2.5:32b handles long context well;
                                      # two-pass diagrams need room for plan
                                      # + format prompts + memory + RAG context
            base_url=OLLAMA_BASE_URL,
        )
        self.vision_llm = ChatOllama(
            model=VISION_MODEL,
            temperature=0.1,
            num_ctx=4096,
            num_predict=400,        # HARD CAP on output tokens — prevents
                                     # the infinite-generation hang that
                                     # llava:13b sometimes falls into on
                                     # complex diagrams.
            timeout=120,             # 2 min hard ceiling per call
            base_url=OLLAMA_BASE_URL,
        )
        self.db = None
        self.memory = []  # list of {role, content, meta?}

        self.storage_base = os.path.join(os.path.expanduser("~"), "Suprabot_Storage")
        self.visuals_base = os.path.join(self.storage_base, "Visual_Assets")
        self.generated_base = os.path.join(self.storage_base, "Generated_Diagrams")
        self.vision_cache_path = os.path.join(self.storage_base, "vision_cache.json")
        self.departments = ["AI", "Electronics", "Mechanical", "General"]

        for dept in self.departments:
            os.makedirs(os.path.join(self.storage_base, dept), exist_ok=True)
        os.makedirs(self.visuals_base, exist_ok=True)
        os.makedirs(self.generated_base, exist_ok=True)

    # ------------------------------------------------------------------
    # OLLAMA HEALTH CHECK
    # ------------------------------------------------------------------
    def test_ollama_connection(self):
        """Verify both LLMs respond. Returns (ok: bool, message: str)."""
        # Main LLM
        try:
            r = self.llm.invoke("Reply with the single word: OK")
            if not (r.content or "").strip():
                return False, "Main LLM returned empty content."
        except Exception as e:
            err = str(e).lower()
            if "not found" in err or "404" in err or "model" in err:
                return False, (f"Model '{OLLAMA_MODEL}' is not installed. "
                               f"Run:  ollama pull {OLLAMA_MODEL}")
            if "connection" in err or "refused" in err or "11434" in err:
                return False, ("Cannot reach Ollama. Make sure the Ollama app "
                               "is running (check the system tray).")
            return False, f"Ollama error: {e}"

        # Vision LLM
        try:
            r = self.vision_llm.invoke("Reply with the single word: OK")
            if not (r.content or "").strip():
                return False, "Vision LLM returned empty content."
        except Exception as e:
            err = str(e).lower()
            if "not found" in err or "404" in err:
                return False, (f"Vision model '{VISION_MODEL}' is not installed. "
                               f"Run:  ollama pull {VISION_MODEL}")
            return False, f"Vision model error: {e}"

        return True, f"Both models ready ({OLLAMA_MODEL}, {VISION_MODEL})."

    # ------------------------------------------------------------------
    # FILE / FOLDER HELPERS  (unchanged from v4)
    # ------------------------------------------------------------------
    def get_files_in_dept(self, dept):
        p = os.path.join(self.storage_base, dept)
        if not os.path.exists(p):
            return []
        return [f for f in os.listdir(p) if os.path.isfile(os.path.join(p, f))]

    def get_all_files(self, target_dept="All"):
        files = []
        if target_dept == "All":
            for d in self.departments:
                files.extend(self.get_files_in_dept(d))
        else:
            files.extend(self.get_files_in_dept(target_dept))
        return list(set(files))

    def find_file_path(self, filename):
        for d in self.departments:
            p = os.path.join(self.storage_base, d, filename)
            if os.path.exists(p):
                return p
        return None

    def read_full_text(self, path):
        try:
            ext = path.lower()
            if ext.endswith(".pdf"):
                doc = fitz.open(path)
                text = "\n\n".join([
                    f"--- PAGE {i + 1} ---\n{page.get_text()}"
                    for i, page in enumerate(doc)
                ])
                doc.close()
                return text
            elif ext.endswith((".pptx", ".ppt")):
                prs = pptx.Presentation(path)
                runs = []
                for slide in prs.slides:
                    for shape in slide.shapes:
                        if hasattr(shape, "text") and shape.text.strip():
                            runs.append(shape.text.strip())
                return "\n".join(runs)
            elif ext.endswith((".docx", ".doc")):
                loader = Docx2txtLoader(path)
                return "\n".join([d.page_content for d in loader.load()])
            else:
                with open(path, "r", encoding="utf-8", errors="ignore") as f:
                    return f.read()
        except Exception as e:
            return f"[Error reading file: {e}]"

    # ------------------------------------------------------------------
    # VISION DESCRIPTION + CACHE
    # ------------------------------------------------------------------
    def _downscale_for_vision(self, img_path, max_dim=1024):
        """
        llava chokes on huge images (long latency, sometimes infinite
        generation). Downscale to a sane max dimension and return raw bytes.
        We do NOT modify the saved file — only the bytes we send to llava.
        """
        try:
            with Image.open(img_path) as im:
                im = im.convert("RGB")
                w, h = im.size
                scale = min(max_dim / w, max_dim / h, 1.0)
                if scale < 1.0:
                    new_size = (int(w * scale), int(h * scale))
                    im = im.resize(new_size, Image.Resampling.LANCZOS)
                import io
                buf = io.BytesIO()
                im.save(buf, format="PNG", optimize=True)
                return buf.getvalue()
        except Exception as e:
            print(f"⚠️ Downscale failed ({e}); using original")
            with open(img_path, "rb") as f:
                return f.read()

    def _invoke_vision_with_timeout(self, messages, timeout_sec=90):
        """
        Run vision_llm.invoke in a worker thread with a hard timeout.
        ChatOllama has no native timeout that always works, so we enforce
        one ourselves. Returns the response content, or None on timeout.
        """
        result = {"content": None, "error": None}

        def worker():
            try:
                r = self.vision_llm.invoke(messages)
                result["content"] = (r.content or "").strip()
            except Exception as e:
                result["error"] = str(e)

        t = threading.Thread(target=worker, daemon=True)
        t.start()
        t.join(timeout_sec)

        if t.is_alive():
            print(f"⏱️ Vision call exceeded {timeout_sec}s — abandoning")
            return None
        if result["error"]:
            print(f"⚠️ Vision call error: {result['error']}")
            return None
        return result["content"]

    def _load_vision_cache(self):
        if not os.path.exists(self.vision_cache_path):
            return {}
        try:
            with open(self.vision_cache_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def _save_vision_cache(self, cache):
        try:
            with open(self.vision_cache_path, "w", encoding="utf-8") as f:
                json.dump(cache, f, indent=2)
        except Exception as e:
            print(f"⚠️ Could not save vision cache: {e}")

    def _vision_cache_key(self, filepath, page_num):
        """Cache key invalidates if the source file changes (mtime/size)."""
        try:
            st = os.stat(filepath)
            return f"{filepath}|p{page_num}|{st.st_size}|{int(st.st_mtime)}"
        except OSError:
            return f"{filepath}|p{page_num}|nostat"

    def _vision_describe_page(self, img_path, filename, page_num):
        """
        Ask llava what's on this page. Short focused prompt to avoid the
        infinite-generation hang. Downscaled image + hard timeout.
        """
        try:
            if not os.path.exists(img_path):
                return ""

            image_bytes = self._downscale_for_vision(img_path, max_dim=1024)
            image_data = base64.b64encode(image_bytes).decode('utf-8')

            prompt_text = (
                f"Analyze page {page_num} of '{filename}' briefly.\n\n"
                "Respond in EXACTLY this format, nothing more:\n"
                "TYPE: <cover | text | diagram | table | chart | mixed>\n"
                "TOPIC: <one short line>\n"
                "COMPONENTS: <comma-separated list of labeled blocks if "
                "diagram, else 'none'>\n"
                "SUMMARY: <one sentence>\n\n"
                "Keep total response under 100 words. Stop after SUMMARY."
            )

            msg = HumanMessage(content=[
                {"type": "text", "text": prompt_text},
                {"type": "image_url",
                 "image_url": {"url": f"data:image/png;base64,{image_data}"}},
            ])
            desc = self._invoke_vision_with_timeout([msg], timeout_sec=60)
            return (desc or "")[:1500]
        except Exception as e:
            print(f"⚠️ Vision failed for {filename} p{page_num}: {e}")
            return ""

    def _vision_describe_diagram_detailed(self, img_path):
        """
        For architecture modification — get a short list of components and
        connections from the source diagram. Kept compact to avoid hangs.
        """
        try:
            if not os.path.exists(img_path):
                return ""

            image_bytes = self._downscale_for_vision(img_path, max_dim=1024)
            image_data = base64.b64encode(image_bytes).decode('utf-8')

            prompt_text = (
                "Look at this technical diagram. Respond in EXACTLY this "
                "format, nothing more:\n\n"
                "COMPONENTS:\n"
                "- <label of each block, one per line, max 15 lines>\n\n"
                "CONNECTIONS:\n"
                "- <SOURCE -> TARGET (signal/protocol)>, one per line, max "
                "15 lines\n\n"
                "GROUPS:\n"
                "- <any visible subsystem or cluster>, one per line, max 5\n\n"
                "Be concise. Only list what you actually see. "
                "Total response must be under 200 words. Stop after GROUPS."
            )

            msg = HumanMessage(content=[
                {"type": "text", "text": prompt_text},
                {"type": "image_url",
                 "image_url": {"url": f"data:image/png;base64,{image_data}"}},
            ])
            desc = self._invoke_vision_with_timeout([msg], timeout_sec=90)
            return (desc or "")[:2500]
        except Exception as e:
            print(f"⚠️ Detailed vision describe failed: {e}")
            return ""

    # ------------------------------------------------------------------
    # INDEXING — Per-page text + vision description
    # ------------------------------------------------------------------
    def build_index(self, status):
        # 1. Health check
        status("🔌 Checking Ollama and models...")
        ok, msg = self.test_ollama_connection()
        if ok:
            status(f"✅ {msg}", tag="success")
        else:
            status(f"❌ {msg}")
            status("⚠️ Indexing will continue, but answers will fail until "
                   "Ollama and the models are available.")

        # 2. Count PDF pages up front so the user sees real progress
        total_pdf_pages = 0
        for dept in self.departments:
            dpath = os.path.join(self.storage_base, dept)
            if not os.path.exists(dpath):
                continue
            for filename in os.listdir(dpath):
                if filename.lower().endswith(".pdf"):
                    try:
                        d = fitz.open(os.path.join(dpath, filename))
                        total_pdf_pages += len(d)
                        d.close()
                    except Exception:
                        pass

        # 3. Load vision cache so we skip pages we've already analyzed
        vision_cache = self._load_vision_cache()
        cached_count = len(vision_cache)
        if total_pdf_pages > 0:
            status(f"📚 Found {total_pdf_pages} PDF page(s). "
                   f"Vision cache has {cached_count} previously-analyzed page(s).")

        # 4. Read, extract, vision-describe every document
        status("⏳ Indexing documents (this is the slow step on first run)...")
        all_docs = []
        pages_done = 0

        for dept in self.departments:
            dept_path = os.path.join(self.storage_base, dept)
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

                            # Save page as a high-res image
                            mat = fitz.Matrix(2.0, 2.0)
                            pix = page.get_pixmap(matrix=mat)
                            img_filename = f"{filename}_page_{page_idx + 1}.png"
                            img_path = os.path.join(self.visuals_base, img_filename)
                            pix.save(img_path)

                            # Vision description (cached)
                            cache_key = self._vision_cache_key(filepath, page_idx + 1)
                            if cache_key in vision_cache:
                                visual_desc = vision_cache[cache_key]
                            else:
                                pages_done += 1
                                status(f"🔍 Analyzing {filename} — page "
                                       f"{page_idx + 1}/{len(doc)} "
                                       f"(this is the slow part)...")
                                visual_desc = self._vision_describe_page(
                                    img_path, filename, page_idx + 1
                                )
                                if visual_desc:
                                    vision_cache[cache_key] = visual_desc
                                # Save cache periodically so progress isn't lost
                                if pages_done % 3 == 0:
                                    self._save_vision_cache(vision_cache)

                            # Combine OCR'd text with vision description.
                            # The vision description is what makes "fetch
                            # the block diagram of TCU ECU" retrieve the
                            # correct page — llava literally writes
                            # "PAGE_TYPE: block diagram" + "COMPONENTS: CAN
                            # transceiver, EC200U, BUCK CONVERTER..." which
                            # FAISS can then match against the query.
                            if not page_text:
                                page_text = (f"[Page {page_idx + 1} of {filename} "
                                             f"— image only]")
                            if visual_desc:
                                combined = (page_text +
                                            "\n\n[VISUAL ANALYSIS]\n" + visual_desc)
                            else:
                                combined = page_text

                            all_docs.append(LangchainDocument(
                                page_content=combined,
                                metadata={
                                    "filename": filename,
                                    "filepath": filepath,
                                    "department": dept,
                                    "page_number": page_idx + 1,
                                    "total_pages": len(doc),
                                    "img": img_path,
                                    "text_length": len(combined),
                                    "visual_description": visual_desc,
                                    "has_diagram": ("diagram" in visual_desc.lower()
                                                    or "block" in visual_desc.lower()
                                                    or "flowchart" in visual_desc.lower()),
                                }
                            ))
                        doc.close()

                    elif ext in (".pptx", ".ppt"):
                        prs = pptx.Presentation(filepath)
                        for slide_idx, slide in enumerate(prs.slides):
                            slide_text = []
                            for shape in slide.shapes:
                                if hasattr(shape, "text") and shape.text.strip():
                                    slide_text.append(shape.text.strip())
                            text = ("\n".join(slide_text) if slide_text
                                    else f"[Slide {slide_idx + 1}]")
                            all_docs.append(LangchainDocument(
                                page_content=text,
                                metadata={
                                    "filename": filename, "filepath": filepath,
                                    "department": dept,
                                    "page_number": slide_idx + 1,
                                    "total_pages": len(prs.slides),
                                    "text_length": len(text),
                                }
                            ))

                    elif ext in (".docx", ".doc"):
                        loader = Docx2txtLoader(filepath)
                        for d in loader.load():
                            d.metadata.update({
                                "filename": filename, "filepath": filepath,
                                "department": dept, "page_number": 1,
                                "text_length": len(d.page_content),
                            })
                            all_docs.append(d)
                    else:
                        loader = TextLoader(filepath, encoding="utf-8",
                                            autodetect_encoding=True)
                        for d in loader.load():
                            d.metadata.update({
                                "filename": filename, "filepath": filepath,
                                "department": dept, "page_number": 1,
                                "text_length": len(d.page_content),
                            })
                            all_docs.append(d)

                except Exception as e:
                    print(f"⚠️ Skipping {filename}: {e}")
                    continue

        # 5. Final save of vision cache
        self._save_vision_cache(vision_cache)

        if not all_docs:
            self.db = None
            status("✨ SUPRABOT READY (No documents found)", tag="success")
            return

        # 6. Chunk + embed
        splitter = RecursiveCharacterTextSplitter(chunk_size=800, chunk_overlap=200)
        chunks = splitter.split_documents(all_docs)
        print(f"📊 Indexed {len(all_docs)} pages → {len(chunks)} chunks")

        status("🧠 Building embeddings (FAISS index)...")
        embeddings = HuggingFaceEmbeddings(
            model_name="nomic-ai/nomic-embed-text-v1.5",
            model_kwargs={"trust_remote_code": True}
        )
        self.db = FAISS.from_documents(chunks, embeddings)
        status("✨ SUPRABOT READY", tag="success")

    # ------------------------------------------------------------------
    # FILE MANAGEMENT  (unchanged from v4)
    # ------------------------------------------------------------------
    def upload_file(self, source_path, target_dept):
        try:
            filename = os.path.basename(source_path)
            target_path = os.path.join(self.storage_base, target_dept, filename)
            shutil.copy2(source_path, target_path)
            self.build_index(lambda x, tag="system": print(x))
            return True, target_path
        except Exception as e:
            return False, str(e)

    def delete_file(self, target_dept, filename):
        try:
            target_path = os.path.join(self.storage_base, target_dept, filename)
            if os.path.exists(target_path):
                os.remove(target_path)
                self.build_index(lambda x, tag="system": print(x))
                return True, "File deleted."
            return False, "File not found."
        except Exception as e:
            return False, str(e)

    # ------------------------------------------------------------------
    # INTENT HELPERS  (unchanged from v4)
    # ------------------------------------------------------------------
    @staticmethod
    def wants_visual(q):
        return any(k in q.lower() for k in VISUAL_KEYWORDS)

    @staticmethod
    def wants_modification(q):
        q_lower = q.lower()
        return (any(k in q_lower for k in MODIFY_KEYWORDS)
                and any(k in q_lower for k in ARCHITECTURE_KEYWORDS))

    @staticmethod
    def wants_file_list(q):
        return any(k in q.lower() for k in
                   ["what files", "list documents", "show me the files",
                    "fetch the documents", "what documents", "list files",
                    "available documents"])

    @staticmethod
    def wants_native_open(q):
        return any(k in q.lower() for k in
                   ["open the document", "open this document", "open file",
                    "view the document", "open it", "launch"])

    @staticmethod
    def extract_subject_keywords(question):
        clean = question.lower().translate(str.maketrans('', '', string.punctuation))
        return [w for w in clean.split() if w not in STOPWORDS and len(w) > 1]

    @staticmethod
    def is_diagram_page(page_text):
        tl = page_text.lower()
        hits = sum(1 for ind in DIAGRAM_PAGE_INDICATORS if ind in tl)
        return hits >= 2 and len(page_text.strip()) > 200

    @staticmethod
    def is_cover_page(page_text):
        text = page_text.strip()
        if len(text) < 200:
            return True
        lines = [l for l in text.split('\n') if l.strip()]
        return len(lines) < 5

    @staticmethod
    def is_referential_query(question):
        """True if the user is referring back to something earlier in the chat."""
        q = question.lower()
        # Check word boundaries for short words
        words = re.findall(r'\b\w+\b', q)
        if any(w in REFERENTIAL_WORDS for w in words):
            return True
        for phrase in REFERENTIAL_WORDS:
            if " " in phrase and phrase in q:
                return True
        return False

    # ------------------------------------------------------------------
    # MEMORY HELPERS
    # ------------------------------------------------------------------
    def _last_shown_image(self):
        """Return (img_path, source_file, page_num) for the most recent image
        shown to the user, or (None, None, None)."""
        for turn in reversed(self.memory):
            if turn.get('role') == 'assistant':
                meta = turn.get('meta') or {}
                if meta.get('shown_image_path'):
                    return (meta['shown_image_path'],
                            meta.get('shown_source'),
                            meta.get('shown_page'))
        return None, None, None

    def _format_history_for_llm(self, last_n=6):
        """Conversation history with metadata so the LLM knows what was shown."""
        parts = []
        for m in self.memory[-last_n:]:
            role = m['role'].upper()
            content = (m.get('content') or '')[:400]
            meta = m.get('meta') or {}
            tag = ""
            if m['role'] == 'assistant':
                if meta.get('shown_source'):
                    tag = (f" [Showed image from {meta['shown_source']} "
                           f"page {meta.get('shown_page', '?')}]")
                elif meta.get('files'):
                    tag = f" [Used files: {', '.join(meta['files'][:3])}]"
            parts.append(f"{role}{tag}: {content}")
        return "\n".join(parts)

    # ------------------------------------------------------------------
    # GRAPHVIZ DIAGRAM GENERATION  (enhanced — accepts target image)
    # ------------------------------------------------------------------
    def generate_modified_diagram(self, question, context_text,
                                  target_image_path=None, status_cb=None):
        """
        Generate a modified architecture as Graphviz DOT and render to PNG.
        If target_image_path is given, the vision model describes that image
        FIRST and the description becomes part of the prompt — this prevents
        the LLM from inventing a totally unrelated architecture.
        """
        visual_inventory = ""
        if target_image_path and os.path.exists(target_image_path):
            if status_cb:
                status_cb("🔍 Examining the current architecture image "
                          "(this can take up to 90 seconds)...")
            visual_inventory = self._vision_describe_diagram_detailed(
                target_image_path
            )
            if visual_inventory:
                if status_cb:
                    status_cb("✅ Vision inventory complete. Generating "
                              "modified diagram...")
                visual_inventory = (
                    "\n\n=================================================\n"
                    "STRUCTURAL INVENTORY OF THE CURRENT DIAGRAM\n"
                    "(extracted directly from the source image — these are\n"
                    "the REAL components and connections you must work with)\n"
                    "=================================================\n"
                    + visual_inventory
                )
            else:
                # Vision call returned nothing (timeout or empty). Tell the
                # user, then proceed with text-only context.
                if status_cb:
                    status_cb("⚠️ Vision could not produce an inventory in "
                              "time. Falling back to text-only context for "
                              "the diagram generation.")

        # ==============================================================
        # TWO-PASS DIAGRAM GENERATION
        # ==============================================================
        # Pass 1 — Reasoning: produce a clean structural plan in plain
        #          English (components, connections, clusters, what's new).
        #          Lets the LLM think about WHAT to draw without simultaneously
        #          worrying about HOW to format DOT.
        # Pass 2 — Formatting: convert the plan to syntactically valid DOT.
        #          Now the LLM only has to focus on syntax/styling, not on
        #          remembering which components exist.
        # This separation dramatically improves both correctness and visual
        # quality vs trying to do both at once.
        # ==============================================================

        # ---------- PASS 1: STRUCTURAL PLAN ----------
        if status_cb:
            status_cb("📐 Pass 1/2: planning the modified architecture...")

        plan_prompt = f"""You are a senior systems architect. Read the existing architecture and the user's modification request, then produce a STRUCTURAL PLAN for the modified diagram.

EXISTING DOCUMENTATION:
{context_text[:10000]}
{visual_inventory}

USER REQUEST: {question}

Produce a PLAN in exactly this format (no DOT code yet, just the plan):

TITLE: <short descriptive title for the modified architecture>

LAYOUT_DIRECTION: <LR if it's a signal-flow / pipeline diagram, or TB if it's a layered / hierarchical diagram>

CLUSTERS:
- <cluster_name>: <list of components in this group>
- <cluster_name>: <list of components in this group>
(2-5 clusters typically; use clusters for logical groupings like Power, Communication, Processing, Storage)

COMPONENTS:
- <component_id> | <human label, may be multi-line with \\n> | <status: EXISTING / NEW / MODIFIED>
(list every block that should appear in the diagram, including ones from the source AND ones the user wants to add)

CONNECTIONS:
- <source_id> -> <target_id> | <signal/protocol label, e.g. CAN, UART, 3.3V, data>
(every edge in the diagram with a meaningful label)

NOTES: <one short paragraph explaining what you changed and why>

CRITICAL RULES:
- Base the plan on REAL components from the documentation/inventory above. Do NOT invent unrelated systems.
- If the source is TCU/ECU electronics, the plan must be about TCU/ECU electronics — not OCR pipelines, not image processing.
- Every component in the inventory should appear in your plan unless the user explicitly asked to remove it.
- Mark any user-added components as NEW; modified ones as MODIFIED; original ones as EXISTING.
- Component IDs should be short uppercase identifiers (e.g. BAT, CAN, EC200U).
- Be precise and concrete."""

        try:
            plan_text = self.llm.invoke(plan_prompt).content
            print(f"✅ Plan generated ({len(plan_text)} chars)")
        except Exception as e:
            print(f"❌ Pass 1 failed: {e}")
            return None, f"❌ Error during planning: {e}", None

        # ---------- PASS 2: DOT FORMATTING ----------
        if status_cb:
            status_cb("🎨 Pass 2/2: rendering the diagram in Graphviz...")

        format_prompt = f"""You are a Graphviz DOT formatter. Convert the structural plan below into clean, valid DOT code.

STRUCTURAL PLAN:
{plan_text}

OUTPUT REQUIREMENTS:
- Output ONLY the DOT code between [DOT_START] and [DOT_END] markers, nothing else.
- Use 'digraph G {{ ... }}'.
- Apply colors based on component status:
    EXISTING components -> fillcolor="#BBDEFB"
    NEW components      -> fillcolor="#C8E6C9"
    MODIFIED components -> fillcolor="#FFECB3"
- Use style=filled for every node.
- Use shape=box for components, shape=ellipse for interfaces/signals if any.
- Use the rankdir from LAYOUT_DIRECTION (LR or TB).
- Wrap groups in subgraph cluster_X with style=filled, fillcolor="#F5F5F5", and a clear label.
- Every edge must have a label= from the CONNECTIONS section.
- Use the TITLE as the graph's main label (labelloc=t, fontsize=14).
- node [style=filled, shape=box, fontsize=10] as default.
- Use \\n inside labels for line breaks.
- Ensure all brackets, quotes, and semicolons are balanced.

EXAMPLE OUTPUT FORMAT:
[DOT_START]
digraph G {{
    rankdir=LR;
    label="Title from the plan";
    labelloc=t;
    fontsize=14;
    node [style=filled, shape=box, fontsize=10];

    subgraph cluster_power {{
        label="Power"; style=filled; fillcolor="#F5F5F5";
        BAT  [label="Battery\\n12V", fillcolor="#BBDEFB"];
    }}

    BAT -> BUCK [label="12V"];
}}
[DOT_END]

Now produce the DOT code:"""

        try:
            response = self.llm.invoke(format_prompt).content
            dot_code = self._extract_dot_code(response)

            if dot_code:
                print(f"✅ DOT code extracted ({len(dot_code)} chars)")
                if HAS_GRAPHVIZ:
                    img_path = self._render_dot(dot_code)
                    if img_path:
                        # Stitch the plan's NOTES into the response so the
                        # user sees a clear explanation alongside the image
                        notes_match = re.search(
                            r'NOTES:\s*(.+?)(?:\n\n|\Z)',
                            plan_text, re.DOTALL
                        )
                        notes = (notes_match.group(1).strip()
                                 if notes_match else "")
                        full_response = (
                            f"{notes}\n\n" if notes else ""
                        ) + response
                        return img_path, full_response, dot_code
                    print("⚠️ Graphviz rendering failed")
                else:
                    print("⚠️ Graphviz not installed")
            else:
                print("⚠️ Could not extract DOT code from LLM response")

            # Fallback: at least show the plan so the user gets something
            fallback_response = (
                f"I created a structural plan but could not produce a "
                f"renderable diagram:\n\n{plan_text}\n\n"
                f"Raw model output:\n{response}"
            )
            return None, fallback_response, dot_code
        except Exception as e:
            print(f"❌ Pass 2 failed: {e}")
            return None, f"❌ Error during DOT generation: {e}", None

    def _extract_dot_code(self, text):
        m = re.search(r'\[DOT_START\]\s*(.*?)\s*\[DOT_END\]', text, re.DOTALL)
        if m: return m.group(1).strip()
        m = re.search(r'```(?:dot|graphviz)?\s*(digraph\s+\w*\s*\{.*?\})\s*```',
                      text, re.DOTALL)
        if m: return m.group(1).strip()
        m = re.search(r'(digraph\s+\w*\s*\{.*\})', text, re.DOTALL)
        if m: return m.group(1).strip()
        return None

    def _render_dot(self, dot_code):
        try:
            timestamp = int(time.time() * 1000)
            output_path = os.path.join(self.generated_base,
                                       f"modified_arch_{timestamp}")
            src = gv.Source(dot_code)
            src.render(output_path, format='png', cleanup=True)
            png_path = output_path + '.png'
            if os.path.exists(png_path):
                print(f"✅ Rendered diagram: {png_path}")
                return png_path
        except Exception as e:
            print(f"⚠️ Graphviz render error: {e}")
        return None

    # ------------------------------------------------------------------
    # MAIN ASK METHOD
    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # STICKY SCOPE — LLM decides if a query is a follow-up or new topic
    # ------------------------------------------------------------------
    def _classify_followup_vs_newtopic(self, question):
        """
        Ask the LLM whether the current question is a follow-up to what we
        just discussed (and thus should stay scoped to the last-shown file)
        or a new topic (which should run a fresh global search).

        Returns the filename to bias retrieval toward, or None for global.

        Cost: one fast LLM call per turn. The prompt is tiny so it stays
        under ~3 seconds even on a 32B model.
        """
        # Find the most recent assistant turn that showed a file
        last_topic = None
        last_file = None
        for turn in reversed(self.memory):
            if turn.get('role') == 'assistant':
                meta = turn.get('meta') or {}
                if meta.get('shown_source') and meta['shown_source'] != "Generated_Diagram":
                    last_file = meta['shown_source']
                    last_topic = meta.get('topic') or ''
                    break
                if meta.get('files'):
                    last_file = meta['files'][0]
                    last_topic = meta.get('topic') or ''
                    break

        if not last_file:
            return None  # nothing to stick to

        # Also need to know what the user asked previously
        last_user_q = ""
        for turn in reversed(self.memory[:-1]):  # skip the current turn
            if turn.get('role') == 'user':
                last_user_q = turn.get('content', '')[:200]
                break

        classifier_prompt = f"""You are a query classifier for a document chatbot.

PREVIOUS USER QUESTION: "{last_user_q}"
DOCUMENT WE SHOWED IN RESPONSE: "{last_file}"
TOPIC OF THAT DOCUMENT: "{last_topic[:100]}"

CURRENT USER QUESTION: "{question}"

Decide: is the CURRENT question a FOLLOW-UP about the same document/topic, or a NEW TOPIC that needs a different document?

Examples of FOLLOW-UPs:
- "improve it" / "modify that" / "explain more"
- "give me a detailed version of the diagram you generated"
- "what about the CAN bus part" (if the previous doc was about CAN bus)
- "show me the next page" / "tell me about the components"

Examples of NEW TOPICs:
- "now show me the OCR pipeline" (different system entirely)
- "what is the cluster size spec" (clearly different document)
- "fetch the mechanical drawings"

Respond with ONLY one word: FOLLOWUP or NEW"""

        try:
            r = self.llm.invoke(classifier_prompt).content
            decision = (r or "").strip().upper()
            if "FOLLOWUP" in decision or "FOLLOW-UP" in decision or "FOLLOW UP" in decision:
                print(f"🔗 Classifier: FOLLOWUP — sticking to {last_file}")
                return last_file
            else:
                print(f"🆕 Classifier: NEW TOPIC — clearing stickiness")
                return None
        except Exception as e:
            print(f"⚠️ Stickiness classifier failed ({e}); defaulting to global")
            return None

    def ask(self, question, chat_mode="Enterprise", target_dept="All",
            target_file=None, status_cb=None):
        # Append user turn
        self.memory.append({"role": "user", "content": question})
        history = self._format_history_for_llm(last_n=6)

        # ===== GENERAL MODE =====
        if chat_mode == "General":
            prompt = f"""You are SUPRABOT, a general AI assistant. Answer directly and helpfully.

Conversation so far:
{history}

User: {question}"""
            try:
                reply = self.llm.invoke(prompt).content
                self.memory.append({"role": "assistant", "content": reply})
                return reply
            except Exception as e:
                return f"❌ Error: {e}"

        # ===== FILE LISTING =====
        if self.wants_file_list(question):
            files = self.get_all_files(target_dept)
            if not files:
                return f"📂 No documents in {target_dept} yet."
            reply = (f"📂 **Documents in {target_dept}:**\n"
                     + "\n".join(f"- {f}" for f in sorted(set(files))))
            self.memory.append({"role": "assistant", "content": reply})
            return reply

        if not self.db:
            return "❌ No documents indexed. Upload files via Document Hub."

        # ===== NATIVE OPEN =====
        if target_file and self.wants_native_open(question):
            filepath = self.find_file_path(target_file)
            if filepath:
                try:
                    os.startfile(filepath)
                    return f"📂 Opened **{target_file}**."
                except Exception:
                    pass

        # ===== MODIFICATION PATH =====
        if self.wants_modification(question):
            # Decide which image to use as the visual reference.
            # Priority:
            #   1) If user uses referential language ("improve it") and we
            #      recently showed an image, use THAT image.
            #   2) Otherwise, if a file is locked, find the best diagram page
            #      in that file and use that image.
            #   3) Otherwise, no image grounding — text-only.
            target_image_path = None
            target_image_meta = ""

            last_img, last_src, last_pg = self._last_shown_image()
            if self.is_referential_query(question) and last_img:
                target_image_path = last_img
                target_image_meta = f"{last_src} page {last_pg}"

            if not target_image_path and target_file:
                # Find best diagram page in the locked file
                ranked_files, ranked_pages = self._score_results(
                    "diagram architecture block", target_dept, target_file
                )
                if ranked_pages:
                    p = ranked_pages[0]
                    target_image_path = p.get("img")
                    target_image_meta = f"{p['filename']} page {p['page']}"

            # Build text context (full file if locked, otherwise FAISS retrieval)
            if target_file:
                filepath = self.find_file_path(target_file)
                context_for_modify = (self.read_full_text(filepath)
                                      if filepath else "")
                source_files = [target_file]
            else:
                context_for_modify, source_files = self._retrieve_context(
                    question, target_dept, target_file
                )

            img_path, llm_response, dot_code = self.generate_modified_diagram(
                question, context_for_modify,
                target_image_path=target_image_path,
                status_cb=status_cb,
            )

            reply = ""
            if img_path:
                reply += f"[SHOW_IMAGE: {img_path}]\n\n"
                reply += "**Modified Architecture Diagram**\n\n"

            if target_image_meta:
                reply += (f"_Based on the existing diagram from "
                          f"{target_image_meta}._\n\n")

            # Clean DOT code out of the visible response
            display_text = llm_response
            if dot_code:
                display_text = llm_response.replace(dot_code, "").strip()
                display_text = re.sub(
                    r'\[DOT_START\].*?\[DOT_END\]', '',
                    display_text, flags=re.DOTALL).strip()
                display_text = re.sub(
                    r'```(?:dot|graphviz)?.*?```', '',
                    display_text, flags=re.DOTALL).strip()
            display_text = re.sub(r'!\[.*?\]\(https?://.*?\)', '',
                                  display_text).strip()

            if display_text:
                reply += display_text
            elif not img_path:
                reply += llm_response

            if not img_path and not dot_code:
                reply += "\n\n⚠️ Could not generate a diagram image. "
                if not HAS_GRAPHVIZ:
                    reply += ("Graphviz is not installed. Install it from "
                              "https://graphviz.org/download/")
                else:
                    reply += ("The model could not produce valid diagram code. "
                              "Try rephrasing your request.")

            if source_files:
                reply += f"\n\n*Based on: {', '.join(source_files)}*"
                reply += f"\n[CONTEXT_BUTTONS:{'|'.join(source_files)}]"

            # Memory: record what we showed
            self.memory.append({
                "role": "assistant",
                "content": reply,
                "meta": {
                    "files": source_files,
                    "shown_image_path": img_path,
                    "shown_source": "Generated_Diagram" if img_path else None,
                    "shown_page": None,
                    "topic": question[:80],
                },
            })
            return reply

        # ===== STANDARD RETRIEVAL PATH =====
        # Sticky scope: if user hasn't manually locked a file, ask the LLM
        # whether this query is a follow-up to the last-shown file. If yes,
        # auto-scope retrieval to that file. This is what makes the bot
        # behave like a "normal person" expects in multi-turn chat — it
        # stays on topic until you clearly switch.
        effective_target_file = target_file
        sticky_applied = False
        if not target_file and chat_mode == "Enterprise":
            sticky_file = self._classify_followup_vs_newtopic(question)
            if sticky_file and self.find_file_path(sticky_file):
                effective_target_file = sticky_file
                sticky_applied = True
                if status_cb:
                    status_cb(f"🔗 Continuing on **{sticky_file}** "
                              f"(follow-up detected)")

        rag_context, faiss_sources = self._retrieve_context(
            question, target_dept, effective_target_file
        )
        ranked_files, ranked_pages = self._score_results(
            question, target_dept, effective_target_file
        )

        if not faiss_sources:
            reply = "I cannot find this information in the organization's documents."
            self.memory.append({"role": "assistant", "content": reply})
            return reply

        # Visual retrieval
        wants_vis = self.wants_visual(question)
        show_image_path = None
        show_image_source = None
        show_image_page = None
        show_file_picker = False
        picker_files = []

        if wants_vis and ranked_pages:
            files_with_images = {}
            for p in ranked_pages:
                if p["filename"] not in files_with_images:
                    files_with_images[p["filename"]] = p
            if len(files_with_images) == 1:
                best = ranked_pages[0]
                show_image_path = best["img"]
                show_image_source = best["filename"]
                show_image_page = best["page"]
            elif len(files_with_images) >= 2:
                scores = sorted(
                    [(f, d["score"]) for f, d in files_with_images.items()],
                    key=lambda x: x[1], reverse=True
                )
                if scores[0][1] > scores[1][1] * 1.8:
                    best = files_with_images[scores[0][0]]
                    show_image_path = best["img"]
                    show_image_source = best["filename"]
                    show_image_page = best["page"]
                else:
                    show_file_picker = True
                    picker_files = [f for f, _ in scores]

        # LLM answer
        prompt = f"""You are SUPRABOT, a Technical Enterprise Knowledge Assistant.

COMPANY DOCUMENTS (with vision-extracted descriptions where available):
{rag_context}

CONVERSATION SO FAR (with notes on what was previously shown):
{history}

RULES:
1. Answer using ONLY the company documents above.
2. Mention which file and page information came from.
3. Treat words like "fetch", "get", "show" as "provide the information" — answer directly.
4. If the user uses pronouns (it, this, that), look at CONVERSATION SO FAR and the notes in square brackets to resolve them. For example, "improve it" right after you showed a TCU diagram refers to that TCU diagram.
5. If the topic is not in the documents, say: "I cannot find this information in the organization's documents."
6. Do NOT generate URLs, image links, or markdown image references like ![...](...).
7. Do NOT apologize for not being able to show images — just describe what's in the documents.

USER: {question}"""

        try:
            reply = self.llm.invoke(prompt).content
        except Exception as e:
            return f"❌ AI error: {e}"

        reply = re.sub(r'!\[.*?\]\(https?://.*?\)', '', reply).strip()

        # Source filtering
        # Source filter: tighter than v4's 15%-relative threshold which let
        # weakly-related files like 'DLP on Cluster_Technical' leak through
        # whenever a long doc accumulated incidental hits.
        #
        # New rule, two gates a file must pass:
        #   GATE 1 — Absolute floor: file's best chunk must beat a minimum
        #            score. Filters out files with only weak partial matches.
        #   GATE 2 — Gap to leader: file's score must be at least 40% of the
        #            top file's score. Filters out "honorable mentions" that
        #            are an order of magnitude weaker than the real answer.
        if ranked_files:
            top_score = ranked_files[0][1]
            ABSOLUTE_FLOOR = 0.35     # roughly: must have at least one
                                       # chunk in FAISS top-3 OR a clear
                                       # keyword match
            GAP_RATIO = 0.40           # must be within ~2.5x of the leader
            min_threshold = max(ABSOLUTE_FLOOR, top_score * GAP_RATIO)
            relevant_sources = [f for f, s in ranked_files
                                if s >= min_threshold][:5]
            # Safety: always keep at least the top file so we never
            # accidentally filter ourselves down to zero sources
            if not relevant_sources:
                relevant_sources = [ranked_files[0][0]]
        else:
            relevant_sources = faiss_sources[:1]

        final_reply = ""
        if wants_vis:
            if show_file_picker:
                file_list = "\n".join(f"  • **{f}**" for f in picker_files)
                final_reply += (
                    f"📂 Found in **{len(picker_files)} documents**. "
                    f"Select one to explore:\n\n{file_list}\n\n"
                )
                final_reply += reply
                relevant_sources = picker_files
            elif show_image_path:
                page_info = f" (Page {show_image_page})" if show_image_page else ""
                final_reply += (f"📍 Found in **{show_image_source}**"
                                f"{page_info}:\n\n")
                final_reply += f"[SHOW_IMAGE: {show_image_path}]\n\n"
                final_reply += reply
            else:
                final_reply += reply
        else:
            final_reply += reply

        if relevant_sources and "cannot find" not in final_reply.lower():
            final_reply += (f"\n\n*Information retrieved from: "
                            f"{', '.join(relevant_sources)}*")
            final_reply += f"\n[CONTEXT_BUTTONS:{'|'.join(relevant_sources)}]"

        # Memory: record what we showed (for future "improve it" resolution)
        self.memory.append({
            "role": "assistant",
            "content": final_reply,
            "meta": {
                "files": relevant_sources,
                "shown_image_path": show_image_path,
                "shown_source": show_image_source,
                "shown_page": show_image_page,
                "topic": question[:80],
            },
        })
        return final_reply

    # ------------------------------------------------------------------
    # RETRIEVAL HELPERS  (unchanged scoring logic from v4)
    # ------------------------------------------------------------------
    def _retrieve_context(self, question, target_dept, target_file):
        search_filter = {}
        if target_file:
            search_filter = {"filename": target_file}
        elif target_dept != "All":
            search_filter = {"department": target_dept}
        search_kwargs = {"k": 25}
        if search_filter:
            search_kwargs["filter"] = search_filter

        docs = self.db.similarity_search(question, **search_kwargs)
        if not docs:
            return "", []

        seen = set()
        rag_chunks = []
        sources = []
        for doc in docs[:10]:
            snippet = doc.page_content[:500]
            if snippet not in seen:
                seen.add(snippet)
                fname = doc.metadata.get("filename", "?")
                page = doc.metadata.get("page_number", "?")
                rag_chunks.append(
                    f"[Source: {fname}, Page {page}]\n{doc.page_content}"
                )
                if fname not in sources:
                    sources.append(fname)
        return "\n---\n".join(rag_chunks[:8]), sources

    def _score_results(self, question, target_dept, target_file):
        search_filter = {}
        if target_file:
            search_filter = {"filename": target_file}
        elif target_dept != "All":
            search_filter = {"department": target_dept}
        search_kwargs = {"k": 25}
        if search_filter:
            search_kwargs["filter"] = search_filter

        docs = self.db.similarity_search(question, **search_kwargs)
        if not docs:
            return [], []

        subject_words = self.extract_subject_keywords(question)
        file_scores = {}
        page_data = {}

        for rank, doc in enumerate(docs):
            fname = doc.metadata.get("filename", "unknown")
            page_num = doc.metadata.get("page_number")
            img_path = doc.metadata.get("img")
            content = doc.page_content
            content_lower = content.lower()

            rr_score = 1.0 / (rank + 1)
            keyword_bonus = sum(0.3 for w in subject_words if w in content_lower)
            total = rr_score + keyword_bonus

            # File-level score = the BEST chunk score from this file, not the
            # sum. Summing inflates long files: a 30-chunk doc accumulating
            # tiny scores can outrank a 3-chunk doc with one strongly-relevant
            # chunk. Using max means a file's score = its single best hit,
            # which is what "relevance" actually means.
            file_scores[fname] = max(file_scores.get(fname, 0), total)

            if img_path and page_num:
                key = (fname, page_num)
                if key not in page_data:
                    page_data[key] = {
                        "img": img_path, "score": 0,
                        "filename": fname, "page": page_num,
                        "text": content,
                    }
                page_score = total
                if self.is_cover_page(content):
                    page_score *= 0.2
                if self.is_diagram_page(content):
                    page_score *= 2.5
                # NEW: vision-confirmed diagram pages get an extra boost
                if doc.metadata.get("has_diagram"):
                    page_score *= 1.5
                page_data[key]["score"] += page_score

        ranked_files = sorted(file_scores.items(),
                              key=lambda x: x[1], reverse=True)
        ranked_pages = sorted(page_data.values(),
                              key=lambda x: x["score"], reverse=True)
        return ranked_files, ranked_pages


# ==============================================================================
# GUI
# ==============================================================================
class SuprabotGUI:
    def __init__(self, root):
        self.root = root
        self.root.title("SUPRABOT - Enterprise Assistant")
        self.root.geometry("1100x800")
        self.root.configure(bg=BG_DARK)
        self.backend = ChatbotBackend()

        self.chat_visible = False
        self.active_dept = "All"
        self.active_file = None
        self.chat_images = []
        self.feature_index = 0
        self.chat_mode = "Enterprise"

        # Status indicator state
        self.is_ready = False
        self._pulse_state = 0

        self.create_ui()
        # Set the visible initializing state now that all widgets exist
        self.set_status_initializing("Initializing...")

        threading.Thread(
            target=self.backend.build_index,
            args=(self._backend_status,),
            daemon=True,
        ).start()

    # ------------------------------------------------------------------
    # PILL BUTTON FACTORY  (unchanged)
    # ------------------------------------------------------------------
    def create_pill_button(self, parent, text, command, width=170, height=44,
                           bg_color=ACCENT_PRIMARY, hover_color=ACCENT_SECONDARY):
        canvas = tk.Canvas(parent, width=width, height=height,
                           bg=BG_DARK, highlightthickness=0)
        radius = height // 2
        rect = canvas.create_rectangle(radius, 0, width - radius, height,
                                       fill=bg_color, outline="")
        lc = canvas.create_oval(0, 0, radius * 2, height,
                                fill=bg_color, outline="")
        rc = canvas.create_oval(width - radius * 2, 0, width, height,
                                fill=bg_color, outline="")
        tid = canvas.create_text(width // 2, height // 2, text=text,
                                 fill=TEXT_WHITE,
                                 font=("Segoe UI", 11, "bold"), tags="text")

        def on_enter(e):
            for item in (rect, lc, rc):
                canvas.itemconfig(item, fill=hover_color)
            canvas.config(cursor="hand2")

        def on_leave(e):
            for item in (rect, lc, rc):
                canvas.itemconfig(item, fill=bg_color)

        canvas.bind("<Enter>", on_enter)
        canvas.bind("<Leave>", on_leave)
        canvas.bind("<Button-1>", lambda e: command())

        canvas.rect_id = rect
        canvas.left_circle_id = lc
        canvas.right_circle_id = rc
        canvas.text_id = tid
        return canvas

    # ------------------------------------------------------------------
    # UI CONSTRUCTION  (v4 layout + status pill inserted into header)
    # ------------------------------------------------------------------
    def create_ui(self):
        header = tk.Frame(self.root, bg=BG_DARK, height=80)
        header.pack(fill=tk.X, padx=30, pady=(20, 0))
        header.pack_propagate(False)

        logo_frame = tk.Frame(header, bg=BG_DARK)
        logo_frame.pack(side=tk.LEFT)
        try:
            img = Image.open(LOGO_PATH).resize((40, 40), Image.Resampling.LANCZOS)
            self.logo = ImageTk.PhotoImage(img)
            tk.Label(logo_frame, image=self.logo, bg=BG_DARK).pack(
                side=tk.LEFT, padx=(0, 15))
        except Exception:
            pass
        tk.Label(logo_frame, text="SUPRABOT", font=("Segoe UI", 24, "bold"),
                 bg=BG_DARK, fg=TEXT_WHITE).pack(side=tk.LEFT)

        controls = tk.Frame(header, bg=BG_DARK)
        controls.pack(side=tk.RIGHT, pady=15)

        self.mode_btn = self.create_pill_button(
            controls, "🛡️ Enterprise Mode", self.toggle_mode,
            width=190, bg_color=ENTERPRISE_COLOR, hover_color="#059669"
        )
        self.mode_btn.pack(side=tk.LEFT, padx=(0, 20))

        # ---- STATUS INDICATOR PILL (always visible) ----
        self.status_frame = tk.Frame(controls, bg=BG_DARK)
        self.status_frame.pack(side=tk.LEFT, padx=(0, 20))
        self.status_dot = tk.Label(
            self.status_frame, text="●",
            font=("Segoe UI", 14, "bold"),
            bg=BG_DARK, fg=STATUS_INIT_COLOR,
        )
        self.status_dot.pack(side=tk.LEFT, padx=(0, 6))
        self.status_text = tk.Label(
            self.status_frame, text="Initializing...",
            font=("Segoe UI", 11, "bold"),
            bg=BG_DARK, fg=STATUS_INIT_COLOR,
        )
        self.status_text.pack(side=tk.LEFT)

        self.context_label = tk.Label(
            controls, text="Scope: Global Search",
            font=("Segoe UI", 11, "bold"), bg=BG_DARK, fg=ENTERPRISE_COLOR)
        self.context_label.pack(side=tk.LEFT, padx=(0, 10))

        self.clear_context_btn = tk.Button(
            controls, text="Reset Scope", command=self.reset_context,
            font=("Segoe UI", 10, "bold"), bg=BG_CARD, fg=TEXT_WHITE,
            relief=tk.FLAT, cursor="hand2")
        self.clear_context_btn.pack_forget()

        tk.Frame(controls, width=20, bg=BG_DARK).pack(side=tk.LEFT)
        self.create_pill_button(controls, "✨ Document Hub",
                                self.open_doc_hub).pack(side=tk.RIGHT)

        # Feature carousel
        self.features_container = tk.Frame(self.root, bg=BG_DARK)
        self.features_container.pack(fill=tk.BOTH, expand=True)
        center = tk.Frame(self.features_container, bg=BG_DARK)
        center.place(relx=0.5, rely=0.5, anchor="center")

        tk.Label(center, text="Enterprise Intelligence Engine",
                 font=("Segoe UI", 14, "bold"),
                 bg=BG_DARK, fg=TEXT_GRAY).pack(pady=(0, 40))

        self.features = [
            {"icon": "🛡️", "text": "Secure Enterprise Data",
             "color": ENTERPRISE_COLOR},
            {"icon": "👁️", "text": "Vision-Powered Page Understanding",
             "color": ACCENT_SECONDARY},
            {"icon": "🌐", "text": "General Knowledge Mode",
             "color": GENERAL_COLOR},
            {"icon": "📐", "text": "Architecture Modification",
             "color": ACCENT_PRIMARY},
        ]

        display = tk.Frame(center, bg=BG_DARK)
        display.pack()
        self.icon_label = tk.Label(display, text="", font=("Segoe UI", 48),
                                   bg=BG_DARK, fg=TEXT_WHITE)
        self.icon_label.pack(pady=10)
        self.feature_text = tk.Label(display, text="",
                                     font=("Segoe UI", 18, "bold"),
                                     bg=BG_DARK, fg=TEXT_WHITE)
        self.feature_text.pack(pady=5)

        dots = tk.Frame(center, bg=BG_DARK)
        dots.pack(pady=30)
        self.dot_labels = []
        for i in range(len(self.features)):
            dot = tk.Label(dots, text="●", font=("Segoe UI", 10),
                           bg=BG_DARK, fg=TEXT_GRAY)
            dot.pack(side=tk.LEFT, padx=5)
            self.dot_labels.append(dot)
        self.animate_features()

        # Chat area
        self.chat_container = tk.Frame(self.root, bg=BG_DARK)
        chat_frame = tk.Frame(self.chat_container, bg=BG_DARK)
        chat_frame.pack(fill=tk.BOTH, expand=True, padx=40, pady=(10, 10))

        self.chat = scrolledtext.ScrolledText(
            chat_frame, bg=BG_DARK, fg=TEXT_WHITE, font=("Segoe UI", 12),
            wrap=tk.WORD, relief=tk.FLAT, padx=20, pady=20, state=tk.DISABLED,
            insertbackground=TEXT_WHITE
        )
        self.chat.pack(fill=tk.BOTH, expand=True)

        self.chat.tag_config("user", foreground=ACCENT_PRIMARY,
                             font=("Segoe UI", 13, "bold"),
                             justify="right", spacing1=15, spacing3=5)
        self.chat.tag_config("response_bg", background=BG_CARD,
                             lmargin1=10, lmargin2=10, rmargin=100)
        self.chat.tag_config("response", foreground=TEXT_WHITE,
                             font=("Segoe UI", 11),
                             spacing1=5, spacing3=15,
                             lmargin1=15, lmargin2=15, rmargin=100)
        self.chat.tag_config("system", foreground=TEXT_GRAY,
                             font=("Segoe UI", 10), justify="center",
                             spacing1=10)
        self.chat.tag_config("success", foreground=ENTERPRISE_COLOR,
                             font=("Segoe UI", 10, "bold"), justify="center",
                             spacing1=10)
        self.chat.tag_config("code_block", foreground="#a5f3fc",
                             font=("Consolas", 11), background="#1E1E24",
                             lmargin1=25, lmargin2=25, spacing1=5, spacing3=5)
        self.chat.tag_config("heading", foreground=ACCENT_SECONDARY,
                             font=("Segoe UI", 12, "bold"), spacing1=10)
        self.chat.tag_config("image_tag", justify="left",
                             spacing1=15, spacing3=15, lmargin1=15)

        # Input bar
        bottom = tk.Frame(self.root, bg=BG_DARK)
        bottom.pack(fill=tk.X, side=tk.BOTTOM, padx=60, pady=(10, 40))

        input_box = tk.Frame(bottom, bg=INPUT_BG, height=64,
                             highlightthickness=1, highlightbackground="#333333")
        input_box.pack(fill=tk.X, pady=(5, 0))
        input_box.pack_propagate(False)

        self.entry = tk.Entry(input_box, font=("Segoe UI", 13),
                              bg=INPUT_BG, fg=TEXT_WHITE,
                              relief=tk.FLAT, insertbackground=ACCENT_PRIMARY,
                              borderwidth=0)
        self.entry.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(25, 0))
        self.entry.bind("<Return>", lambda e: self.send_message())

        self.placeholder = "Ask a question to search globally..."
        self.entry.insert(0, self.placeholder)
        self.entry.config(fg=TEXT_GRAY)
        self.entry.bind("<FocusIn>", lambda e: self._clear_ph())
        self.entry.bind("<FocusOut>", lambda e: self._restore_ph())

        self.send_canvas = tk.Canvas(input_box, width=40, height=40,
                                     bg=INPUT_BG, highlightthickness=0)
        self.send_canvas.pack(side=tk.RIGHT, padx=15, pady=12)
        self.send_circle = self.send_canvas.create_oval(
            2, 2, 38, 38, fill=ACCENT_PRIMARY, outline="")
        self.send_icon = self.send_canvas.create_text(
            20, 20, text="✨", fill=TEXT_WHITE, font=("Segoe UI", 16))

        self.send_canvas.bind("<Enter>", lambda e: (
            self.send_canvas.itemconfig(
                self.send_circle,
                fill=ACCENT_SECONDARY if self.is_ready else "#555555"),
            self.send_canvas.config(cursor="hand2")))
        self.send_canvas.bind("<Leave>", lambda e:
            self.send_canvas.itemconfig(
                self.send_circle,
                fill=ACCENT_PRIMARY if self.is_ready else "#555555"))

        click = lambda e: self.send_message()
        self.send_canvas.bind("<Button-1>", click)
        self.send_canvas.tag_bind(self.send_circle, "<Button-1>", click)
        self.send_canvas.tag_bind(self.send_icon, "<Button-1>", click)

    # ------------------------------------------------------------------
    # STATUS INDICATOR
    # ------------------------------------------------------------------
    def _pulse_status_dot(self):
        if (not hasattr(self, 'status_dot')
                or not self.status_dot.winfo_exists()):
            return
        if (not self.is_ready
                and self.status_dot.cget("fg") in (STATUS_INIT_COLOR, "#7A4900")):
            self._pulse_state = 1 - self._pulse_state
            self.status_dot.config(
                fg=STATUS_INIT_COLOR if self._pulse_state else "#7A4900")
            self.root.after(600, self._pulse_status_dot)

    def set_status_initializing(self, text="Initializing..."):
        self.is_ready = False
        self.status_dot.config(fg=STATUS_INIT_COLOR)
        self.status_text.config(text=text, fg=STATUS_INIT_COLOR)
        self._pulse_state = 0
        self._pulse_status_dot()
        if hasattr(self, 'send_canvas'):
            self.send_canvas.itemconfig(self.send_circle, fill="#555555")

    def set_status_ready(self):
        self.is_ready = True
        self.status_dot.config(fg=STATUS_READY_COLOR)
        self.status_text.config(text="Ready", fg=STATUS_READY_COLOR)
        if hasattr(self, 'send_canvas'):
            self.send_canvas.itemconfig(self.send_circle, fill=ACCENT_PRIMARY)

    def set_status_error(self, text="Not Ready"):
        self.is_ready = False
        self.status_dot.config(fg=STATUS_ERROR_COLOR)
        self.status_text.config(text=text, fg=STATUS_ERROR_COLOR)
        if hasattr(self, 'send_canvas'):
            self.send_canvas.itemconfig(self.send_circle, fill="#555555")

    def _backend_status(self, msg, tag="system"):
        """
        Status callback handed to the backend. Logs to chat AND flips
        the header status pill on terminal state transitions.
        """
        self.add_system(msg, tag=tag)

        if "SUPRABOT READY" in msg:
            self.root.after(0, self.set_status_ready)
            return
        if msg.startswith("❌"):
            short = msg.replace("❌", "").strip()
            short = short.split(".")[0][:40]
            self.root.after(0, lambda: self.set_status_error(
                short or "Not Ready"))
            return

    # ------------------------------------------------------------------
    # ANIMATION / PLACEHOLDER  (unchanged from v4)
    # ------------------------------------------------------------------
    def animate_features(self):
        if (not hasattr(self, 'features_container')
                or not self.features_container.winfo_exists()):
            return
        f = self.features[self.feature_index]
        self.icon_label.config(text=f["icon"])
        self.feature_text.config(text=f["text"], fg=f["color"])
        for i, dot in enumerate(self.dot_labels):
            active = i == self.feature_index
            dot.config(fg=f["color"] if active else TEXT_GRAY,
                       font=("Segoe UI", 12 if active else 10,
                             "bold" if active else "normal"))
        self.feature_index = (self.feature_index + 1) % len(self.features)
        self.root.after(2500, self.animate_features)

    def ensure_chat_visible(self):
        if not self.chat_visible:
            self.features_container.pack_forget()
            self.chat_container.pack(fill=tk.BOTH, expand=True,
                                     before=self.entry.master.master)
            self.chat_visible = True

    def _clear_ph(self):
        if self.entry.get() == self.placeholder:
            self.entry.delete(0, tk.END)
            self.entry.config(fg=TEXT_WHITE)

    def _restore_ph(self):
        if not self.entry.get():
            self.entry.insert(0, self.placeholder)
            self.entry.config(fg=TEXT_GRAY)

    # ------------------------------------------------------------------
    # MODE / CONTEXT  (unchanged from v4)
    # ------------------------------------------------------------------
    def toggle_mode(self):
        if self.chat_mode == "Enterprise":
            self.chat_mode = "General"
            color, text = GENERAL_COLOR, "🌐 General Mode"
            msg, tag = "🌐 General Mode. Documents bypassed.", "system"
        else:
            self.chat_mode = "Enterprise"
            color, text = ENTERPRISE_COLOR, "🛡️ Enterprise Mode"
            msg, tag = "🛡️ Enterprise Mode. Document search active.", "success"
        for iid in (self.mode_btn.rect_id, self.mode_btn.left_circle_id,
                    self.mode_btn.right_circle_id):
            self.mode_btn.itemconfig(iid, fill=color)
        self.mode_btn.itemconfig(self.mode_btn.text_id, text=text)
        self.ensure_chat_visible()
        self.add_system(msg, tag=tag)

    def set_active_context(self, dept_name, specific_file=None):
        self.active_dept = dept_name
        self.active_file = specific_file
        display = specific_file if specific_file else f"{dept_name} Unit"
        self.context_label.config(text=f"Scope: {display}",
                                  fg=ENTERPRISE_COLOR)
        self.clear_context_btn.pack(side=tk.LEFT, padx=(0, 5))

    def reset_context(self):
        self.active_dept = "All"
        self.active_file = None
        self.context_label.config(text="Scope: Global Search",
                                  fg=ENTERPRISE_COLOR)
        self.clear_context_btn.pack_forget()
        self.ensure_chat_visible()
        self.add_system("🌐 Scope reset. Searching all documents.",
                        tag="system")

    def set_active_context_from_chat(self, filename):
        dept = "All"
        for d in self.backend.departments:
            if filename in self.backend.get_files_in_dept(d):
                dept = d
                break
        self.set_active_context(dept, filename)
        if self.chat_mode == "General":
            self.toggle_mode()
        self.add_system(f"🔒 Scope locked to **{filename}**.", tag="success")

    def open_file_from_chat(self, filename):
        filepath = self.backend.find_file_path(filename)
        if filepath:
            try:
                os.startfile(filepath)
                self.add_system(f"📂 Launched {filename}", tag="success")
            except Exception as e:
                messagebox.showerror("Error", str(e))
        else:
            messagebox.showerror("Error", f"Could not locate {filename}")

    # ------------------------------------------------------------------
    # DOCUMENT HUB  (unchanged from v4)
    # ------------------------------------------------------------------
    def open_doc_hub(self):
        if hasattr(self, 'hub_window') and self.hub_window.winfo_exists():
            self.hub_window.lift()
            return
        self.hub_window = tk.Toplevel(self.root)
        self.hub_window.title("Document Manager Hub")
        self.hub_window.geometry("850x650")
        self.hub_window.configure(bg=BG_DARK)
        self.hub_window.transient(self.root)
        self.hub_window.grab_set()
        self.hub_window.hub_container = tk.Frame(self.hub_window, bg=BG_DARK)
        self.hub_window.hub_container.pack(fill=tk.BOTH, expand=True)
        self._show_hub_home(self.hub_window)

    def _show_hub_home(self, window):
        for w in window.hub_container.winfo_children():
            w.destroy()
        tk.Label(window.hub_container, text="Select a Unit",
                 font=("Segoe UI", 24, "bold"),
                 bg=BG_DARK, fg=TEXT_WHITE).pack(pady=(50, 40))
        cards = tk.Frame(window.hub_container, bg=BG_DARK)
        cards.pack(expand=True)

        depts = [("🤖 AI Unit", "AI", ACCENT_PRIMARY),
                 ("🔌 Electronics", "Electronics", ACCENT_SECONDARY),
                 ("⚙️ Mechanical", "Mechanical", "#f59e0b"),
                 ("📁 General", "General", TEXT_GRAY)]

        for i, (title, key, color) in enumerate(depts):
            card = tk.Frame(cards, bg=BG_CARD, width=280, height=140,
                            highlightbackground="#333333", highlightthickness=1)
            card.grid(row=i // 2, column=i % 2, padx=15, pady=15)
            card.pack_propagate(False)
            lbl = tk.Label(card, text=title, font=("Segoe UI", 16, "bold"),
                           bg=BG_CARD, fg=TEXT_WHITE)
            lbl.pack(expand=True)

            def on_click(e, d=key):
                self._show_dept_view(window, d)
            card.bind("<Button-1>", on_click)
            lbl.bind("<Button-1>", on_click)

    def _show_dept_view(self, window, dept_name):
        for w in window.hub_container.winfo_children():
            w.destroy()
        header = tk.Frame(window.hub_container, bg=BG_DARK)
        header.pack(fill=tk.X, padx=40, pady=25)
        left = tk.Frame(header, bg=BG_DARK)
        left.pack(side=tk.LEFT)
        tk.Button(left, text="← Back",
                  command=lambda: self._show_hub_home(window),
                  bg=BG_DARK, fg=TEXT_GRAY, font=("Segoe UI", 12),
                  relief=tk.FLAT).pack(side=tk.LEFT)
        tk.Label(left, text=f"{dept_name} Documents",
                 font=("Segoe UI", 20, "bold"),
                 bg=BG_DARK, fg=TEXT_WHITE).pack(side=tk.LEFT, padx=20)

        right = tk.Frame(header, bg=BG_DARK)
        right.pack(side=tk.RIGHT)

        list_frame = tk.Frame(window.hub_container, bg=BG_CARD,
                              highlightthickness=1, highlightbackground="#333333")
        list_frame.pack(fill=tk.BOTH, expand=True, padx=40, pady=(0, 20))
        scrollbar = tk.Scrollbar(list_frame, bg=BG_CARD)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        file_listbox = tk.Listbox(list_frame, bg=BG_CARD, fg=TEXT_WHITE,
                                  font=("Segoe UI", 12),
                                  yscrollcommand=scrollbar.set, relief=tk.FLAT,
                                  selectbackground=INPUT_BG, highlightthickness=0)
        file_listbox.pack(side=tk.LEFT, fill=tk.BOTH, expand=True,
                          padx=20, pady=20)
        scrollbar.config(command=file_listbox.yview)

        def refresh():
            file_listbox.delete(0, tk.END)
            files = self.backend.get_files_in_dept(dept_name)
            if not files:
                file_listbox.insert(tk.END, "  No documents uploaded yet.")
            else:
                for f in files:
                    file_listbox.insert(tk.END, f"  📄 {f}")
        refresh()

        def get_selected():
            sel = file_listbox.curselection()
            if not sel:
                return None
            text = file_listbox.get(sel[0])
            if "No documents" in text:
                return None
            return text.replace("  📄 ", "").strip()

        def trigger_upload():
            path = filedialog.askopenfilename(
                title=f"Select Document for {dept_name}",
                filetypes=[("Documents",
                            "*.pdf *.pptx *.ppt *.docx *.txt *.md *.py *.json *.csv")])
            if path:
                self.add_system(
                    f"⏳ Uploading to {dept_name}... (vision analysis runs "
                    f"on new pages; existing pages are cached)", tag="system")
                window.destroy()
                self.ensure_chat_visible()
                self.set_status_initializing("Re-indexing...")
                threading.Thread(
                    target=self._process_upload,
                    args=(path, dept_name), daemon=True).start()

        def confirm_context():
            fname = get_selected()
            if fname:
                self.set_active_context(dept_name, specific_file=fname)
                msg = f"💬 Scope locked to: {fname}"
                if self.chat_mode == "General":
                    self.toggle_mode()
            else:
                self.set_active_context(dept_name)
                msg = f"💬 Scope locked to: {dept_name} Unit"
            window.destroy()
            self.ensure_chat_visible()
            self.add_system(msg, tag="system")

        def preview():
            fname = get_selected()
            if not fname:
                messagebox.showwarning("No Selection", "Select a file first.")
                return
            filepath = os.path.join(self.backend.storage_base, dept_name, fname)
            try:
                os.startfile(filepath)
            except Exception as e:
                messagebox.showerror("Error", str(e))

        def delete():
            fname = get_selected()
            if not fname:
                return
            if messagebox.askyesno("Confirm", f"Delete {fname}?"):
                ok, msg = self.backend.delete_file(dept_name, fname)
                if ok:
                    refresh()
                    if self.active_file == fname:
                        self.reset_context()

        tk.Button(right, text="👁️ Preview", command=preview,
                  font=("Segoe UI", 10, "bold"),
                  bg=BG_CARD, fg=TEXT_WHITE, relief=tk.FLAT,
                  padx=12, pady=6).pack(side=tk.LEFT, padx=(0, 10))
        tk.Button(right, text="📤 Upload", command=trigger_upload,
                  font=("Segoe UI", 10, "bold"),
                  bg=BG_CARD, fg=TEXT_WHITE, relief=tk.FLAT,
                  padx=12, pady=6).pack(side=tk.LEFT, padx=(0, 10))
        tk.Button(right, text="✓ Lock Scope", command=confirm_context,
                  bg=ACCENT_PRIMARY, fg=TEXT_WHITE, relief=tk.FLAT,
                  font=("Segoe UI", 10, "bold"),
                  padx=12, pady=6).pack(side=tk.LEFT)

        action_bar = tk.Frame(window.hub_container, bg=BG_DARK)
        action_bar.pack(fill=tk.X, padx=40, pady=(0, 30))
        tk.Button(action_bar, text="🗑 Delete Selected", command=delete,
                  bg=BG_DARK, fg="#EF4444", relief=tk.FLAT,
                  font=("Segoe UI", 10, "bold"),
                  cursor="hand2").pack(side=tk.LEFT)

    def _process_upload(self, file_path, target_dept):
        success, msg = self.backend.upload_file(file_path, target_dept)
        fname = os.path.basename(file_path)
        if success:
            self.root.after(0, lambda: self.add_system(
                f"✅ Indexed {fname} to {target_dept}", tag="success"))
            self.root.after(0, self.set_status_ready)
        else:
            self.root.after(0, lambda: self.add_system(
                f"❌ Upload failed: {msg}"))
            self.root.after(0, lambda: self.set_status_error(
                "Upload failed"))

    # ------------------------------------------------------------------
    # MESSAGING
    # ------------------------------------------------------------------
    def send_message(self):
        msg = self.entry.get().strip()
        if not msg or msg == self.placeholder:
            return

        # GATE: block queries until backend is ready
        if not self.is_ready:
            self.ensure_chat_visible()
            self.add_system(
                "⏳ Please wait — SUPRABOT is still loading. Watch the "
                "status indicator in the top-right; it turns GREEN when ready.",
                tag="system")
            return

        self.entry.delete(0, tk.END)
        self._restore_ph()
        self.ensure_chat_visible()

        scope = ""
        if self.active_file:
            scope = f"[{self.active_file}] "
        elif self.active_dept != "All":
            scope = f"[{self.active_dept}] "

        self.add_user(f"({self.chat_mode}) {scope}{msg}")
        self._show_loading()
        threading.Thread(
            target=self._get_response,
            args=(msg, self.chat_mode, self.active_dept, self.active_file),
            daemon=True
        ).start()

    def _show_loading(self):
        self.chat.config(state=tk.NORMAL)
        self.chat.insert(tk.END, "✨ Retrieving and Generating...\n", "system")
        self.chat.config(state=tk.DISABLED)
        self.chat.see(tk.END)

    def _get_response(self, question, mode, dept, file):
        # Allow the backend to push intermediate status updates
        def status_cb(text):
            self.root.after(0, lambda: self.add_system(text, tag="system"))
        answer = self.backend.ask(question, chat_mode=mode, target_dept=dept,
                                  target_file=file, status_cb=status_cb)
        self.root.after(0, lambda: self._display_response(answer))

    # ------------------------------------------------------------------
    # RESPONSE RENDERING  (unchanged from v4)
    # ------------------------------------------------------------------
    def _display_response(self, message):
        self.chat.config(state=tk.NORMAL)
        self.chat.delete("end-2l", "end-1c")
        self.chat.insert(tk.END, "\n", "response_bg")

        lines = message.split('\n')
        i = 0
        while i < len(lines):
            line = lines[i]

            if "[SHOW_IMAGE:" in line:
                start = line.find("[SHOW_IMAGE:") + 12
                end = line.find("]", start)
                if end != -1:
                    img_path = line[start:end].strip()
                    try:
                        img = Image.open(img_path)
                        img.thumbnail((700, 700), Image.Resampling.LANCZOS)
                        photo = ImageTk.PhotoImage(img)
                        self.chat_images.append(photo)
                        self.chat.insert(tk.END, "\n", "response_bg")
                        self.chat.image_create(tk.END, image=photo,
                                               padx=15, pady=10)
                        self.chat.insert(tk.END, "\n", "response_bg")
                    except Exception as e:
                        self.chat.insert(tk.END,
                                         f"[Image load error: {e}]\n",
                                         "response")
                line = (line[:line.find("[SHOW_IMAGE:")]
                        + (line[end + 1:] if end != -1 else ""))

            if line.strip().startswith('[CONTEXT_BUTTONS:'):
                files_str = (line.strip()
                             .replace('[CONTEXT_BUTTONS:', '')
                             .replace(']', ''))
                files = [f.strip() for f in files_str.split('|') if f.strip()]
                self.chat.insert(tk.END, "\n", "response_bg")
                for f in files:
                    btn_frame = tk.Frame(self.chat, bg=BG_CARD)
                    tk.Button(btn_frame, text="📄 Lock Scope",
                              font=("Segoe UI", 10, "bold"),
                              bg=INPUT_BG, fg=ENTERPRISE_COLOR,
                              relief=tk.FLAT, cursor="hand2",
                              command=lambda fn=f:
                              self.set_active_context_from_chat(fn)
                              ).pack(side=tk.LEFT, padx=(0, 5))
                    tk.Button(btn_frame, text="📂 Open",
                              font=("Segoe UI", 10, "bold"),
                              bg=INPUT_BG, fg=ACCENT_PRIMARY,
                              relief=tk.FLAT, cursor="hand2",
                              command=lambda fn=f:
                              self.open_file_from_chat(fn)
                              ).pack(side=tk.LEFT)
                    tk.Label(btn_frame, text=f,
                             font=("Segoe UI", 10, "italic"),
                             bg=BG_CARD, fg=TEXT_GRAY).pack(
                                 side=tk.LEFT, padx=(10, 0))
                    self.chat.window_create(tk.END, window=btn_frame,
                                            padx=15, pady=5)
                    self.chat.insert(tk.END, "\n", "response_bg")
                self.chat.insert(tk.END, "\n", "response_bg")
                i += 1
                continue

            if line.strip().startswith('```'):
                i += 1
                code_lines = []
                while i < len(lines) and not lines[i].strip().startswith('```'):
                    code_lines.append(lines[i])
                    i += 1
                if code_lines:
                    self.chat.insert(tk.END, '\n'.join(code_lines) + '\n',
                                     "code_block")
                i += 1
                continue

            if line.strip().startswith('**') and line.strip().endswith('**'):
                self.chat.insert(tk.END,
                                 f"{line.strip().replace('**', '')}\n",
                                 "heading")
            elif any(c in line for c in ['📄', '📂', '❌', '✅', '📍', '⚠️']):
                self.chat.insert(tk.END, f"\n{line}\n", "heading")
            elif '**' in line:
                self.chat.insert(tk.END, line.replace('**', '') + "\n",
                                 "response")
            elif (line.strip().startswith('*Information retrieved')
                  or line.strip().startswith('*Based on')):
                self.chat.insert(tk.END, f"\n{line}\n", "success")
            else:
                self.chat.insert(tk.END,
                                 f"{line}\n" if line.strip() else "\n",
                                 "response")
            i += 1

        self.chat.insert(tk.END, "\n", "response_bg")
        self.chat.config(state=tk.DISABLED)
        self.chat.see(tk.END)

    def add_user(self, message):
        self.chat.config(state=tk.NORMAL)
        if message.strip():
            self.chat.insert(tk.END, f"{message}\n", "user")
        self.chat.config(state=tk.DISABLED)
        self.chat.see(tk.END)

    def add_system(self, msg, tag="system"):
        self.chat.config(state=tk.NORMAL)
        self.chat.insert(tk.END, f"{msg}\n", tag)
        self.chat.config(state=tk.DISABLED)
        self.chat.see(tk.END)


if __name__ == "__main__":
    root = tk.Tk()
    app = SuprabotGUI(root)
    root.mainloop()
