"""Core chat logic - handles queries, retrieval, and diagram generation."""

import os
import re
import time
import string

from app.config import STORAGE_PATH, DEPARTMENTS
from app.bedrock_client import call_main_sync, call_vision_sync
from app.document_loader import downscale_image

try:
    import graphviz as gv
    HAS_GRAPHVIZ = True
except ImportError:
    HAS_GRAPHVIZ = False

VISUAL_KEYWORDS = [
    "diagram", "architecture", "image", "picture", "show", "visual",
    "display", "flowchart", "schematic", "fetch", "get", "block diagram",
]
MODIFY_KEYWORDS = [
    "modify", "update", "redesign", "change", "add", "remove",
    "integrate", "replace", "upgrade", "new design", "restructure",
    "refactor", "revise", "improve", "enhanced", "better", "extend",
    "create new", "generate", "create", "draw",
]
ARCHITECTURE_KEYWORDS = [
    "architecture", "diagram", "flow", "schematic", "design",
    "system", "block diagram", "topology", "layout", "structure",
]
STOPWORDS = {
    "fetch", "get", "show", "me", "the", "a", "an", "of", "for", "is",
    "what", "where", "image", "picture", "display", "visual", "find",
    "give", "please", "can", "you", "this", "that", "it", "in", "to",
    "and", "how", "does", "do", "from", "with", "about",
}


class ChatEngine:
    def __init__(self):
        self.db = None
        self.memory = []

    def set_db(self, db):
        self.db = db

    def wants_visual(self, q):
        return any(k in q.lower() for k in VISUAL_KEYWORDS)

    def wants_modification(self, q):
        q_lower = q.lower()
        return (
            any(k in q_lower for k in MODIFY_KEYWORDS)
            and any(k in q_lower for k in ARCHITECTURE_KEYWORDS)
        )

    def extract_keywords(self, question):
        clean = question.lower().translate(str.maketrans("", "", string.punctuation))
        return [w for w in clean.split() if w not in STOPWORDS and len(w) > 1]

    def get_files_in_dept(self, dept):
        p = os.path.join(STORAGE_PATH, dept)
        if not os.path.exists(p):
            return []
        return [f for f in os.listdir(p) if os.path.isfile(os.path.join(p, f))]

    def get_all_files(self, target_dept="All"):
        files = []
        if target_dept == "All":
            for d in DEPARTMENTS:
                files.extend(self.get_files_in_dept(d))
        else:
            files.extend(self.get_files_in_dept(target_dept))
        return sorted(set(files))

    def find_file_path(self, filename):
        for d in DEPARTMENTS:
            p = os.path.join(STORAGE_PATH, d, filename)
            if os.path.exists(p):
                return p
        return None

    def retrieve_context(self, question, target_dept="All", target_file=None):
        """Search FAISS index and return relevant chunks + source filenames."""
        if not self.db:
            return "", []

        search_filter = {}
        if target_file:
            search_filter = {"filename": target_file}
        elif target_dept != "All":
            search_filter = {"department": target_dept}

        search_kwargs = {"k": 15}
        if search_filter:
            search_kwargs["filter"] = search_filter

        docs = self.db.similarity_search(question, **search_kwargs)
        if not docs:
            return "", []

        seen = set()
        chunks = []
        sources = []
        for doc in docs[:8]:
            snippet = doc.page_content[:500]
            if snippet not in seen:
                seen.add(snippet)
                fname = doc.metadata.get("filename", "?")
                page = doc.metadata.get("page_number", "?")
                chunks.append(f"[Source: {fname}, Page {page}]\n{doc.page_content}")
                if fname not in sources:
                    sources.append(fname)

        return "\n---\n".join(chunks), sources

    def find_best_image(self, question, target_dept="All", target_file=None):
        """Find the most relevant diagram image from the index."""
        if not self.db:
            return None, None, None

        search_filter = {}
        if target_file:
            search_filter = {"filename": target_file}
        elif target_dept != "All":
            search_filter = {"department": target_dept}

        search_kwargs = {"k": 15}
        if search_filter:
            search_kwargs["filter"] = search_filter

        docs = self.db.similarity_search(question, **search_kwargs)
        keywords = self.extract_keywords(question)

        best_score = 0
        best_img = None
        best_source = None
        best_page = None

        for rank, doc in enumerate(docs):
            img_path = doc.metadata.get("img")
            if not img_path:
                continue
            content_lower = doc.page_content.lower()
            score = 1.0 / (rank + 1)
            score += sum(0.3 for w in keywords if w in content_lower)
            if doc.metadata.get("has_diagram"):
                score *= 2.0
            if score > best_score:
                best_score = score
                best_img = img_path
                best_source = doc.metadata.get("filename")
                best_page = doc.metadata.get("page_number")

        return best_img, best_source, best_page

    def generate_diagram(self, question, context_text, target_image_path=None):
        """Two-pass diagram generation: plan then render as Graphviz DOT."""
        visual_inventory = ""
        if target_image_path and os.path.exists(target_image_path):
            try:
                image_bytes = downscale_image(target_image_path)
                prompt = (
                    "Look at this technical diagram. List:\n"
                    "COMPONENTS: (one per line, max 15)\n"
                    "CONNECTIONS: (SOURCE -> TARGET, max 15)\n"
                    "Be concise, under 200 words."
                )
                visual_inventory = call_vision_sync(image_bytes, prompt, max_tokens=500)
            except Exception as e:
                print(f"Vision inventory failed: {e}")

        # Pass 1: Plan
        plan_prompt = f"""You are a systems architect. Plan a modified architecture diagram.

EXISTING DOCS:
{context_text[:8000]}

{"CURRENT DIAGRAM INVENTORY:\n" + visual_inventory if visual_inventory else ""}

USER REQUEST: {question}

Produce a plan:
TITLE: <short title>
LAYOUT_DIRECTION: <LR or TB>
CLUSTERS: <grouped components>
COMPONENTS: <id | label | EXISTING/NEW/MODIFIED>
CONNECTIONS: <source -> target | label>
NOTES: <what changed>"""

        try:
            plan = call_main_sync(
                [{"role": "user", "content": plan_prompt}],
                max_tokens=2000,
                temperature=0.2,
            )
        except Exception as e:
            return None, f"Planning failed: {e}", None

        # Pass 2: DOT code
        format_prompt = f"""Convert this plan to Graphviz DOT code.

PLAN:
{plan}

Rules:
- Output ONLY DOT code between [DOT_START] and [DOT_END]
- Use digraph G {{ ... }}
- EXISTING -> fillcolor="#BBDEFB", NEW -> "#C8E6C9", MODIFIED -> "#FFECB3"
- style=filled, shape=box for all nodes
- Use subgraph clusters for groups
- Every edge must have a label"""

        try:
            response = call_main_sync(
                [{"role": "user", "content": format_prompt}],
                max_tokens=2000,
                temperature=0.1,
            )
        except Exception as e:
            return None, f"DOT generation failed: {e}", None

        dot_code = self._extract_dot(response)
        if dot_code and HAS_GRAPHVIZ:
            img_path = self._render_dot(dot_code)
            if img_path:
                notes_match = re.search(r"NOTES:\s*(.+?)(?:\n\n|\Z)", plan, re.DOTALL)
                notes = notes_match.group(1).strip() if notes_match else ""
                return img_path, notes, dot_code

        return None, plan, dot_code

    def _extract_dot(self, text):
        m = re.search(r"\[DOT_START\]\s*(.*?)\s*\[DOT_END\]", text, re.DOTALL)
        if m:
            return m.group(1).strip()
        m = re.search(r"```(?:dot|graphviz)?\s*(digraph\s+\w*\s*\{.*?\})\s*```", text, re.DOTALL)
        if m:
            return m.group(1).strip()
        m = re.search(r"(digraph\s+\w*\s*\{.*\})", text, re.DOTALL)
        if m:
            return m.group(1).strip()
        return None

    def _render_dot(self, dot_code):
        try:
            output_dir = os.path.join(STORAGE_PATH, "Generated_Diagrams")
            os.makedirs(output_dir, exist_ok=True)
            timestamp = int(time.time() * 1000)
            output_path = os.path.join(output_dir, f"diagram_{timestamp}")
            src = gv.Source(dot_code)
            src.render(output_path, format="png", cleanup=True)
            png_path = output_path + ".png"
            if os.path.exists(png_path):
                return png_path
        except Exception as e:
            print(f"Graphviz render error: {e}")
        return None

    def ask(self, question, mode="Enterprise", target_dept="All", target_file=None):
        """Main entry point for answering a user question."""
        self.memory.append({"role": "user", "content": question})

        # General mode - no document grounding
        if mode == "General":
            reply = call_main_sync(
                [{"role": "user", "content": question}],
                system_prompt="You are SUPRABOT, a helpful AI assistant. Answer directly.",
                max_tokens=1500,
            )
            self.memory.append({"role": "assistant", "content": reply})
            return {"text": reply, "sources": [], "image": None}

        # File listing
        if any(k in question.lower() for k in ["what files", "list documents", "show me the files"]):
            files = self.get_all_files(target_dept)
            if not files:
                return {"text": f"No documents in {target_dept} yet.", "sources": [], "image": None}
            reply = f"**Documents in {target_dept}:**\n" + "\n".join(f"- {f}" for f in files)
            return {"text": reply, "sources": files, "image": None}

        if not self.db:
            return {"text": "No documents indexed. Upload files first.", "sources": [], "image": None}

        # Modification / diagram generation
        if self.wants_modification(question):
            context, sources = self.retrieve_context(question, target_dept, target_file)
            target_img, _, _ = self.find_best_image(question, target_dept, target_file)
            img_path, explanation, dot_code = self.generate_diagram(question, context, target_img)
            reply = explanation
            if sources:
                reply += f"\n\n*Based on: {', '.join(sources)}*"
            self.memory.append({"role": "assistant", "content": reply})
            return {"text": reply, "sources": sources, "image": img_path}

        # Standard retrieval
        context, sources = self.retrieve_context(question, target_dept, target_file)

        if not sources:
            reply = "I cannot find this information in the organization's documents."
            self.memory.append({"role": "assistant", "content": reply})
            return {"text": reply, "sources": [], "image": None}

        # Check if user wants an image
        image_path = None
        if self.wants_visual(question):
            image_path, _, _ = self.find_best_image(question, target_dept, target_file)

        prompt = f"""You are SUPRABOT, a Technical Enterprise Knowledge Assistant.

COMPANY DOCUMENTS:
{context}

RULES:
1. Answer using ONLY the company documents above.
2. Mention which file and page information came from.
3. If not in the documents, say: "I cannot find this information in the organization's documents."
4. Do NOT generate URLs or image links.

USER: {question}"""

        reply = call_main_sync(
            [{"role": "user", "content": prompt}],
            max_tokens=1500,
            temperature=0.2,
        )
        reply += f"\n\n*Sources: {', '.join(sources)}*"
        self.memory.append({"role": "assistant", "content": reply})
        return {"text": reply, "sources": sources, "image": image_path}
