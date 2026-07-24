"""Core chat logic - hybrid retrieval (BM25 + FAISS), query rewriting, NotebookLM-style."""

import os
import re
import time
import string

from app.config import STORAGE_PATH, DOCUMENTS_DIR
from app.bedrock_client import call_main_sync, call_vision_sync, generate_image
from app.document_loader import downscale_image, load_attachment, get_all_document_files, load_chunks_cache

from langchain_community.retrievers import BM25Retriever
from langchain_core.documents import Document

from PIL import Image, ImageDraw, ImageFont
import io

try:
    import graphviz as gv
    HAS_GRAPHVIZ = True
except ImportError:
    HAS_GRAPHVIZ = False

DIAGRAM_KEYWORDS = [
    "diagram", "architecture", "block diagram", "flowchart", "schematic",
    "topology", "layout", "structure", "system design", "tcu", "ecu",
    "module", "circuit", "pipeline", "dataflow", "network",
]
MODIFY_KEYWORDS = [
    "modify", "update", "redesign", "change", "add", "remove",
    "integrate", "replace", "upgrade", "new design", "restructure",
    "refactor", "revise", "improve", "enhanced", "better", "extend",
    "create new", "generate new", "draw new", "make it", "convert",
]
IMAGE_REQUEST_KEYWORDS = [
    "retrieve", "show me the image", "show the image", "show image",
    "get the image", "get image", "display image", "display the image",
    "view image", "see the image", "see image", "fetch image",
    "retrieve image", "retrieve the image", "show me images",
    "show images", "get images", "retrieve them images",
    "retrieve the images", "show pictures", "show the pictures",
]
GENERATE_IMAGE_KEYWORDS = [
    "generate image", "create image", "generate an image",
    "create a diagram", "draw a diagram", "make a diagram",
    "generate architecture", "create architecture",
    "generate a", "create a new", "draw a new",
    "produce image", "render image", "illustrate",
    "sketch", "compose image",
]
REFERENTIAL_WORDS = [
    "it", "this", "that", "these", "the above", "previous",
    "same", "the one", "based on this", "from this", "use this",
    "the diagram", "the image", "what you showed",
]
STOPWORDS = {
    "fetch", "get", "show", "me", "the", "a", "an", "of", "for", "is",
    "what", "where", "image", "picture", "display", "visual", "find",
    "give", "please", "can", "you", "this", "that", "it", "in", "to",
    "and", "how", "does", "do", "from", "with", "about",
}

# FAISS L2 distance thresholds for NORMALIZED BGE embeddings.
# With normalized embeddings, L2 distance ranges 0.0–2.0 (since ||a-b||^2 = 2 - 2*cos(a,b)).
# distance 0.0 = identical, 1.0 = orthogonal (unrelated), 2.0 = opposite.
RELEVANCE_THRESHOLD = 1.2       # anything beyond this is unrelated noise
HIGH_CONFIDENCE_THRESHOLD = 0.6  # below this = strong match


class ChatEngine:
    def __init__(self):
        self.db = None
        self.bm25 = None
        self.memory = []
        self.last_diagram = None
        self.attachment_context = None
        self.quick_file_context = None

    def set_db(self, db):
        self.db = db
        self._build_bm25()

    def _build_bm25(self):
        """Build BM25 retriever from cached chunks."""
        chunks = load_chunks_cache()
        if chunks:
            self.bm25 = BM25Retriever.from_documents(chunks, k=15)
            print(f"BM25 index built: {len(chunks)} chunks")
        else:
            self.bm25 = None
            print("Warning: No chunks cache found, BM25 disabled")

    def _build_history_messages(self, limit=10):
        """Build recent conversation turns for context in follow-up questions."""
        recent = self.memory[-(limit * 2):]
        messages = []
        for turn in recent:
            role = turn.get("role", "user")
            content = turn.get("content", "")
            if content:
                messages.append({"role": role, "content": content[:1000]})
        return messages

    def get_all_files(self):
        """Get all uploaded document filenames."""
        files = []
        docs_path = os.path.join(STORAGE_PATH, DOCUMENTS_DIR)
        if os.path.exists(docs_path):
            files.extend(f for f in os.listdir(docs_path) if os.path.isfile(os.path.join(docs_path, f)))
        # Legacy dept folders
        from app.config import DEPARTMENTS
        for dept in DEPARTMENTS:
            dept_path = os.path.join(STORAGE_PATH, dept)
            if os.path.exists(dept_path):
                files.extend(f for f in os.listdir(dept_path) if os.path.isfile(os.path.join(dept_path, f)))
        return sorted(set(files))

    def get_file_summary(self):
        """Get a summary of all uploaded files for the bot's awareness."""
        files = self.get_all_files()
        if not files:
            return "No documents uploaded yet."
        return f"Available documents ({len(files)} files): " + ", ".join(files)

    def extract_keywords(self, question):
        clean = question.lower().translate(str.maketrans("", "", string.punctuation))
        return [w for w in clean.split() if w not in STOPWORDS and len(w) > 1]

    def is_diagram_search(self, q):
        q_lower = q.lower()
        return any(k in q_lower for k in DIAGRAM_KEYWORDS)

    def is_modify_request(self, q):
        q_lower = q.lower()
        return any(k in q_lower for k in MODIFY_KEYWORDS)

    def is_image_retrieval_request(self, q):
        q_lower = q.lower()
        return any(k in q_lower for k in IMAGE_REQUEST_KEYWORDS)

    def is_extract_request(self, q):
        q_lower = q.lower()
        extract_keywords = ["extract", "focus on", "show only", "isolate", "get image of", "image of", "just the", "only"]
        return any(k in q_lower for k in extract_keywords)

    def is_generate_request(self, q):
        """Detect if user wants to generate/create a new image."""
        q_lower = q.lower()
        return any(k in q_lower for k in GENERATE_IMAGE_KEYWORDS)

    def is_referencing_previous(self, q):
        """Detect if user is referring to the previously shown image/diagram."""
        q_lower = q.lower()
        return any(k in q_lower for k in REFERENTIAL_WORDS)

    def is_standards_check(self, q):
        """Detect if user is asking to check against standards/codes."""
        q_lower = q.lower()
        standards_keywords = [
            "check", "verify", "validate", "compliance", "standard",
            "misra", "iso", "iec", "code review", "coding standard",
            "rule", "violation", "conform", "compliant", "audit",
        ]
        return any(k in q_lower for k in standards_keywords)

    def detect_target_file(self, question):
        """Auto-detect which file the user is asking about from their question."""
        q_lower = question.lower()
        files = self.get_all_files()

        # Direct filename mention
        for f in files:
            if f.lower() in q_lower:
                return f

        # File type references
        excel_refs = ["excel", "xlsx", "xls", "spreadsheet", "the sheet"]
        pdf_refs = ["pdf", "the document", "the pdf"]
        csv_refs = ["csv", "the csv"]
        pptx_refs = ["pptx", "powerpoint", "presentation", "ppt"]

        matched_type = None
        if any(r in q_lower for r in excel_refs):
            matched_type = (".xlsx", ".xls")
        elif any(r in q_lower for r in csv_refs):
            matched_type = (".csv",)
        elif any(r in q_lower for r in pptx_refs):
            matched_type = (".pptx", ".ppt")
        elif any(r in q_lower for r in pdf_refs):
            matched_type = (".pdf",)

        if matched_type:
            matches = [f for f in files if any(f.lower().endswith(ext) for ext in matched_type)]
            if len(matches) == 1:
                return matches[0]
            elif len(matches) > 1:
                # If user said "the excel" and there are multiple, pick the most recently referenced one from memory
                for turn in reversed(self.memory):
                    if turn.get("role") == "assistant":
                        for m in matches:
                            if m in turn.get("content", ""):
                                return m
                return matches[0]

        # "line X" or "row X" implies tabular data (excel/csv)
        if re.search(r"\b(line|row)\s+\d+\b", q_lower):
            tabular = [f for f in files if any(f.lower().endswith(ext) for ext in (".xlsx", ".xls", ".csv"))]
            if tabular:
                return tabular[0]

        return None

    def set_attachment(self, filepath):
        """Load an attached file for in-chat analysis."""
        docs = load_attachment(filepath)
        if docs:
            content = "\n\n".join(d.page_content[:2000] for d in docs[:10])
            filename = os.path.basename(filepath)
            self.attachment_context = {
                "filename": filename,
                "filepath": filepath,
                "content": content,
                "doc_count": len(docs),
            }
            return True
        return False

    def clear_attachment(self):
        self.attachment_context = None

    def set_quick_file(self, filepath):
        """Load a file for one-time Q&A. Not indexed, not permanently stored."""
        docs = load_attachment(filepath)
        if docs:
            # Store ALL content — no truncation at load time
            all_content = "\n\n".join(d.page_content for d in docs)
            filename = os.path.basename(filepath)
            self.quick_file_context = {
                "filename": filename,
                "filepath": filepath,
                "content": all_content,
                "chunks": [d.page_content for d in docs],
                "doc_count": len(docs),
            }
            # Clean up the temp file
            try:
                os.remove(filepath)
            except OSError:
                pass
            return True
        return False

    def clear_quick_file(self):
        self.quick_file_context = None

    def _distance_to_confidence(self, distance):
        """Convert FAISS L2 distance to a 0–100 confidence percentage.
        For normalized BGE embeddings: 0.0=identical, ~0.6=good match, ~1.2=unrelated."""
        dist = float(distance)
        if dist <= 0:
            return 100.0
        if dist >= RELEVANCE_THRESHOLD:
            return 0.0
        return round((1.0 - dist / RELEVANCE_THRESHOLD) * 100, 1)

    def find_diagrams(self, question, target_file=None, top_k=5):
        """Search FAISS for pages that contain diagrams matching the query.
        Only returns results that are actually diagrams AND relevant."""
        if not self.db:
            return []

        filter_dict = {"filename": target_file} if target_file else None
        results = self.db.similarity_search_with_score(question, k=20, filter=filter_dict)
        keywords = self.extract_keywords(question)

        scored = []
        for doc, distance in results:
            # Hard distance cutoff
            if distance > RELEVANCE_THRESHOLD:
                continue

            img_path = doc.metadata.get("img")
            if not img_path or not os.path.exists(img_path):
                continue

            # For diagram search, REQUIRE the page to actually be a diagram
            is_diagram = doc.metadata.get("has_diagram", False)
            visual_desc = doc.metadata.get("visual_description", "").lower()
            if not is_diagram and not any(k in visual_desc for k in ("diagram", "block", "flow", "schematic", "circuit")):
                continue

            content_lower = doc.page_content.lower()
            keyword_hits = sum(1 for w in keywords if w in content_lower or w in visual_desc)

            # Must have at least some keyword relevance unless very close match
            if keyword_hits == 0 and distance > HIGH_CONFIDENCE_THRESHOLD:
                continue

            confidence = self._distance_to_confidence(distance)
            # Boost for keyword hits
            confidence = min(100.0, confidence + keyword_hits * 3)

            scored.append({
                "score": confidence,
                "confidence": round(confidence, 1),
                "distance": round(float(distance), 4),
                "img_path": img_path,
                "source_file": doc.metadata.get("filename"),
                "page_num": doc.metadata.get("page_number"),
                "description": doc.metadata.get("visual_description", ""),
                "text_snippet": doc.page_content[:300],
            })

        scored.sort(key=lambda x: x["confidence"], reverse=True)
        return scored[:top_k]

    def find_page_images(self, question, target_file=None, top_k=5):
        """Search FAISS for pages matching the query and return their images.
        Only returns images with strong relevance — weak matches are excluded."""
        if not self.db:
            return []

        filter_dict = {"filename": target_file} if target_file else None
        results = self.db.similarity_search_with_score(question, k=15, filter=filter_dict)
        keywords = self.extract_keywords(question)

        scored = []
        seen_pages = set()
        for doc, distance in results:
            # Strict cutoff for image retrieval
            if distance > RELEVANCE_THRESHOLD:
                continue

            img_path = doc.metadata.get("img")
            if not img_path or not os.path.exists(img_path):
                continue
            page_key = f"{doc.metadata.get('filename')}_{doc.metadata.get('page_number')}"
            if page_key in seen_pages:
                continue
            seen_pages.add(page_key)

            content_lower = doc.page_content.lower()
            visual_desc = doc.metadata.get("visual_description", "").lower()
            keyword_hits = sum(1 for w in keywords if w in content_lower or w in visual_desc)

            # Must have keyword relevance for image results
            if keyword_hits == 0 and distance > HIGH_CONFIDENCE_THRESHOLD:
                continue

            confidence = self._distance_to_confidence(distance)
            confidence = min(100.0, confidence + keyword_hits * 3)

            scored.append({
                "score": confidence,
                "confidence": round(confidence, 1),
                "distance": round(float(distance), 4),
                "img_path": img_path,
                "source_file": doc.metadata.get("filename"),
                "page_num": doc.metadata.get("page_number"),
                "description": doc.metadata.get("visual_description", ""),
                "text_snippet": doc.page_content[:200],
            })

        scored.sort(key=lambda x: x["confidence"], reverse=True)
        return scored[:top_k]

    def _rewrite_query(self, question):
        """Rewrite vague/short queries into better search queries using the LLM."""
        if len(question.split()) >= 6 and not any(w in question.lower() for w in ["it", "this", "that", "above"]):
            return question
        try:
            rewritten = call_main_sync(
                [{"role": "user", "content": question}],
                system_prompt=(
                    "Rewrite the user's question as a specific, keyword-rich search query "
                    "for a technical document knowledge base. Output ONLY the rewritten query, "
                    "nothing else. Keep it under 30 words. If the question is already specific enough, "
                    "return it unchanged."
                ),
                max_tokens=60,
                temperature=0.0,
            )
            rewritten = rewritten.strip().strip('"').strip("'")
            if rewritten and len(rewritten) > 5:
                return rewritten
        except Exception:
            pass
        return question

    def retrieve_context(self, question, target_file=None):
        """Hybrid retrieval: BM25 (keyword) + FAISS (semantic), merged and re-ranked."""
        if not self.db:
            return "", []

        keywords = self.extract_keywords(question)
        filter_dict = {"filename": target_file} if target_file else None

        # --- FAISS (semantic) results ---
        faiss_results = self.db.similarity_search_with_score(question, k=20, filter=filter_dict)

        # --- BM25 (keyword) results ---
        bm25_docs = []
        if self.bm25:
            try:
                bm25_raw = self.bm25.invoke(question)
                if target_file:
                    bm25_docs = [d for d in bm25_raw if d.metadata.get("filename") == target_file]
                else:
                    bm25_docs = bm25_raw
            except Exception:
                pass

        # --- Merge and score ---
        chunk_scores = {}  # key: content snippet → {score, doc, source info}

        # Score FAISS results (weight: 0.6)
        for rank, (doc, distance) in enumerate(faiss_results):
            if distance > RELEVANCE_THRESHOLD:
                continue
            key = doc.page_content[:200]
            faiss_score = (1.0 - distance / RELEVANCE_THRESHOLD) * 0.6
            if key not in chunk_scores:
                chunk_scores[key] = {"score": 0, "doc": doc, "distance": distance}
            chunk_scores[key]["score"] += faiss_score

        # Score BM25 results (weight: 0.4)
        for rank, doc in enumerate(bm25_docs[:15]):
            key = doc.page_content[:200]
            bm25_score = (1.0 / (rank + 1)) * 0.4
            if key not in chunk_scores:
                chunk_scores[key] = {"score": 0, "doc": doc, "distance": 999}
            chunk_scores[key]["score"] += bm25_score

        # --- Keyword re-ranking boost ---
        for key, entry in chunk_scores.items():
            content_lower = entry["doc"].page_content.lower()
            keyword_hits = sum(1 for w in keywords if w in content_lower)
            entry["score"] += keyword_hits * 0.05

        # --- Filter junk (TOC, cover pages) ---
        filtered = []
        for key, entry in chunk_scores.items():
            content = entry["doc"].page_content
            content_lower = content.lower()

            toc_indicators = ["table of contents", "table of content", "contents\n", "page no"]
            if any(ind in content_lower for ind in toc_indicators):
                continue
            lines = [l.strip() for l in content.split("\n") if l.strip()]
            page_ref_lines = sum(1 for l in lines if l.strip().endswith(tuple("0123456789")) and len(l) < 80)
            if len(lines) > 3 and page_ref_lines > len(lines) * 0.5:
                continue

            filtered.append(entry)

        # Sort by combined score
        filtered.sort(key=lambda x: x["score"], reverse=True)

        # Take top 12 chunks (much more context than before)
        chunks = []
        sources = []
        for entry in filtered[:12]:
            doc = entry["doc"]
            fname = doc.metadata.get("filename", "?")
            page = doc.metadata.get("page_number", "?")
            confidence = self._distance_to_confidence(entry["distance"]) if entry["distance"] < 999 else 50.0
            chunks.append(f"[Source: {fname}, Page {page}]\n{doc.page_content}")
            if fname not in sources:
                sources.append(fname)

        return "\n---\n".join(chunks), sources

    def generate_modified_diagram(self, question, source_img_path, context_text):
        """Read existing diagram with vision, then generate a modified version via Graphviz."""
        visual_inventory = ""
        if source_img_path and os.path.exists(source_img_path):
            try:
                image_bytes = downscale_image(source_img_path)
                prompt = (
                    "Analyze this technical/architecture diagram carefully. List:\n"
                    "TITLE: (what this diagram represents)\n"
                    "COMPONENTS: (one per line, max 20)\n"
                    "CONNECTIONS: (SOURCE -> TARGET : label, max 20)\n"
                    "LAYOUT: (left-to-right or top-to-bottom)\n"
                    "Be precise and complete."
                )
                visual_inventory = call_vision_sync(image_bytes, prompt, max_tokens=800)
            except Exception as e:
                print(f"Vision inventory failed: {e}")

        if not visual_inventory:
            return None, "Could not read the source diagram.", None

        plan_prompt = f"""You are a systems architect. Plan modifications to an existing architecture diagram.

CURRENT DIAGRAM ANALYSIS:
{visual_inventory}

ADDITIONAL CONTEXT FROM DOCUMENTS:
{context_text[:4000]}

USER'S MODIFICATION REQUEST: {question}

Produce a structured plan:
TITLE: <title for modified diagram>
LAYOUT_DIRECTION: <LR or TB>
CLUSTERS: <grouped components, one group per line>
COMPONENTS: <id | label | EXISTING/NEW/MODIFIED/REMOVED>
CONNECTIONS: <source_id -> target_id | label>
CHANGES_SUMMARY: <bullet points of what changed>"""

        try:
            plan = call_main_sync(
                [{"role": "user", "content": plan_prompt}],
                max_tokens=2000,
                temperature=0.2,
            )
        except Exception as e:
            return None, f"Planning failed: {e}", None

        dot_prompt = f"""Convert this architecture plan to Graphviz DOT code.

PLAN:
{plan}

Rules:
- Output ONLY valid DOT code between [DOT_START] and [DOT_END]
- Use digraph G {{ ... }}
- Color scheme: EXISTING nodes -> fillcolor="#BBDEFB" (blue), NEW -> "#C8E6C9" (green), MODIFIED -> "#FFECB3" (yellow), REMOVED -> "#FFCDD2" (red, dashed)
- All nodes: style=filled, shape=box, fontname="Arial"
- Use subgraph cluster_X for component groups
- Every edge must have a label
- Use rankdir based on LAYOUT_DIRECTION"""

        try:
            response = call_main_sync(
                [{"role": "user", "content": dot_prompt}],
                max_tokens=2500,
                temperature=0.1,
            )
        except Exception as e:
            return None, f"DOT generation failed: {e}", None

        dot_code = self._extract_dot(response)
        if dot_code and HAS_GRAPHVIZ:
            img_path = self._render_dot(dot_code)
            if img_path:
                changes = re.search(r"CHANGES_SUMMARY:\s*(.+?)(?:\n\n|\Z)", plan, re.DOTALL)
                summary = changes.group(1).strip() if changes else "Diagram modified as requested."
                return img_path, summary, dot_code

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

    def generate_focused_image(self, request, source_img_path, context_text):
        """Generate a focused image on a specific part extracted from the original."""
        extraction_prompt = f"""You are creating a detailed prompt for an AI image generator to create a FOCUSED IMAGE.

USER REQUEST: {request}

CONTEXT FROM DOCUMENT:
{context_text[:1500]}

Create a detailed, specific prompt for generating a professional technical image FOCUSED ONLY on:
- The specific part the user is asking for
- Extract only that component/section (ignore everything else)
- Make it clear, professional, and detailed
- Include technical specifications if relevant

OUTPUT ONLY the image generation prompt (no explanations):"""

        try:
            image_prompt = call_main_sync(
                [{"role": "user", "content": extraction_prompt}],
                max_tokens=800,
                temperature=0.5,
            )
        except Exception as e:
            return None, f"Failed to create extraction prompt: {e}", None

        print(f"Generating focused image: {image_prompt[:80]}...")
        img_path = generate_image(image_prompt)

        if img_path:
            return img_path, f"Extracted and generated image of: {request.split()[-3:]}...", image_prompt
        else:
            return None, "Failed to generate focused image", image_prompt

    def generate_new_image(self, request, source_img_path, context_text):
        """Generate a completely new image using Stable Diffusion based on user request."""
        if not os.path.exists(source_img_path):
            return None, "Source image not found", None

        try:
            image_bytes = downscale_image(source_img_path)
            analysis_prompt = (
                "Analyze this document/diagram image and describe it in detail:\n"
                "1. What is the main topic/title?\n"
                "2. What are the key components/elements?\n"
                "3. What style/format is used?\n"
                "Keep it concise."
            )
            original_analysis = call_vision_sync(image_bytes, analysis_prompt, max_tokens=300)
        except Exception as e:
            return None, f"Failed to analyze original image: {e}", None

        generation_prompt = f"""You are creating a detailed prompt for an AI image generator (Stable Diffusion).

ORIGINAL IMAGE ANALYSIS:
{original_analysis}

CONTEXT:
{context_text[:1500]}

USER REQUEST: {request}

Create a detailed, specific prompt for generating a professional technical document/diagram image with the requested changes.

The prompt should:
- Describe the layout, design, and content clearly
- Include specific technical details
- Specify text content and labels
- Describe colors, style, and professional appearance
- Be suitable for Stable Diffusion image generation

OUTPUT ONLY the image generation prompt (no explanations)."""

        try:
            image_prompt = call_main_sync(
                [{"role": "user", "content": generation_prompt}],
                max_tokens=1000,
                temperature=0.5,
            )
        except Exception as e:
            return None, f"Failed to create image prompt: {e}", None

        print(f"Generating image with prompt: {image_prompt[:100]}...")
        img_path = generate_image(image_prompt)

        if img_path:
            return img_path, f"Generated brand new image based on: {request}", image_prompt
        else:
            return None, "Failed to generate image using Stable Diffusion", image_prompt

    def _build_image_conversation_context(self):
        """Build conversation history summary for iterative image generation."""
        recent = self.memory[-(20):]
        if not recent:
            return ""

        turns = []
        for turn in recent:
            role = turn.get("role", "user")
            content = turn.get("content", "")
            if not content:
                continue
            prefix = "USER" if role == "user" else "ASSISTANT"
            turns.append(f"{prefix}: {content[:300]}")

        if not turns:
            return ""
        return "\n".join(turns)

    def generate_from_scratch(self, request, context_text, reference_img_path=None):
        """Generate a brand new image from scratch, optionally using a reference image."""
        reference_desc = ""
        if reference_img_path and os.path.exists(reference_img_path):
            try:
                image_bytes = downscale_image(reference_img_path)
                ref_prompt = (
                    "Describe this image in detail: what it shows, its layout, "
                    "components, style, colors. Be specific and concise."
                )
                reference_desc = call_vision_sync(image_bytes, ref_prompt, max_tokens=400)
            except Exception as e:
                print(f"Reference image analysis failed: {e}")

        conversation_context = self._build_image_conversation_context()

        prompt_parts = [
            "You are creating a detailed prompt for an AI image generator (FLUX/Stable Diffusion).",
        ]
        if conversation_context:
            prompt_parts.append(f"\nCONVERSATION HISTORY (the user is iterating on image generation — use this to understand what they want changed or continued):\n{conversation_context}")
        prompt_parts.append(f"\nCURRENT USER REQUEST: {request}")
        if context_text:
            prompt_parts.append(f"\nPREVIOUS IMAGE PROMPT (this is the EXACT prompt used to generate the last image — use this as the BASE and apply ONLY the user's requested changes to it):\n{context_text[:2000]}")
        if reference_desc:
            prompt_parts.append(f"\nVISUAL DESCRIPTION OF PREVIOUS IMAGE:\n{reference_desc}")
        prompt_parts.append("""
INSTRUCTIONS:
- If the user is refining a previous image, carry forward ALL details from the previous prompt/description and apply ONLY the requested changes.
- If this is a new request, create a complete detailed prompt from scratch.
- Describe exactly what to draw/render with layout, composition, and style details.
- Specify colors, labels, and technical details if relevant.
- Optimized for AI image generation.

STRICT RULES FOR THE GENERATED PROMPT:
- Show ONLY the requested subject/object itself, filling the entire frame.
- NEVER include surrounding context like a full vehicle, person holding it, hands, steering wheel, car interior, motorcycle body, or any background scene.
- For instrument clusters/dashboards: show ONLY the cluster display screen/panel as a standalone isolated view on a plain dark background. No car, no bike, no driver, no dashboard surround.
- The output image should look like a direct screenshot or product photo of the display/UI itself, NOT a photo of it installed in a vehicle.
- Plain black or very dark background behind the subject unless the user specifies otherwise.

OUTPUT ONLY the image generation prompt (no explanations, no preamble):""")

        full_prompt = "\n".join(prompt_parts)

        try:
            image_prompt = call_main_sync(
                [{"role": "user", "content": full_prompt}],
                max_tokens=800,
                temperature=0.5,
            )
        except Exception as e:
            return None, f"Failed to create generation prompt: {e}", None

        print(f"Generating image: {image_prompt[:100]}...")
        img_path = generate_image(image_prompt)

        if img_path:
            return img_path, f"Generated image based on your request.", image_prompt
        else:
            return None, "Image generation failed. Please try again.", image_prompt

    def check_against_standards(self, question, attachment_content, doc_context):
        """Check attached file against standards found in knowledge base."""
        prompt = f"""You are SUPRABOT, a Technical Standards Compliance Checker.

ATTACHED FILE CONTENT (to be checked):
{attachment_content[:6000]}

RELEVANT STANDARDS/RULES FROM KNOWLEDGE BASE:
{doc_context[:6000]}

USER REQUEST: {question}

INSTRUCTIONS:
1. Analyze the attached file content against the standards/rules from the knowledge base.
2. List any violations, non-conformances, or areas of concern.
3. For each issue, cite the specific standard/rule and the specific line/section in the attached file.
4. If the file conforms, state that clearly.
5. Provide actionable recommendations for any issues found.

Be thorough and specific."""

        try:
            return call_main_sync(
                [{"role": "user", "content": prompt}],
                max_tokens=2500,
                temperature=0.2,
            )
        except Exception as e:
            return f"Standards check failed: {e}"

    def _expand_query_with_history(self, question):
        """Expand vague follow-up questions using recent conversation context."""
        q_lower = question.lower()
        referential = any(w in q_lower for w in [
            "this", "that", "it", "the above", "this failure", "this case",
            "the issue", "the problem", "how to", "come up from",
            "detailed", "clarification", "more details", "explain more",
        ])
        if not referential or not self.memory:
            return question

        for turn in reversed(self.memory[-10:]):
            if turn.get("role") == "assistant":
                content = turn.get("content", "")
                # Extract the topic from the last assistant response
                lines = content.split("\n")
                topic_hint = " ".join(lines[:3])[:300]
                return f"{question}\n\n[Context from previous conversation: {topic_hint}]"
        return question

    def ask(self, question, mode="Enterprise", target_file=None):
        """Main entry point. Bot is aware of ALL uploaded files."""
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

        # Image Studio mode - pure image generation, no document awareness
        # In this mode, always use the last generated image as reference for iterative flow
        if mode == "ImageGen":
            reference_img = None
            previous_prompt = ""
            if self.last_diagram:
                reference_img = self.last_diagram["img_path"]
                previous_prompt = self.last_diagram.get("context", "")

            img_path, msg, spec = self.generate_from_scratch(question, previous_prompt, reference_img)
            if img_path:
                self.last_diagram = {
                    "img_path": img_path,
                    "source_file": "Generated",
                    "page_num": None,
                    "context": spec or "",
                }
                reply = f"**{msg}**"
                if spec:
                    reply += f"\n\n*Prompt: {spec[:200]}...*"
                self.memory.append({"role": "assistant", "content": reply})
                return {"text": reply, "sources": [], "image": img_path}
            else:
                reply = f"**{msg}**\n\nTry describing the image in more detail."
                self.memory.append({"role": "assistant", "content": reply})
                return {"text": reply, "sources": [], "image": None}

        # MISRA Check mode - pure code compliance checking
        if mode == "MISRA":
            reply = self._misra_check(question)
            self.memory.append({"role": "assistant", "content": reply})
            return {"text": reply, "sources": [], "image": None}

        # Quick File mode - answer only from the temporary loaded file
        if mode == "QuickFile":
            reply = self._quick_file_answer(question)
            self.memory.append({"role": "assistant", "content": reply})
            source = self.quick_file_context["filename"] if self.quick_file_context else "No file loaded"
            return {"text": reply, "sources": [source], "image": None}

        # Auto-detect target file from the question if not explicitly set
        if not target_file:
            detected = self.detect_target_file(question)
            if detected:
                target_file = detected

        # Direct page request: "page 9", "show page 5", etc.
        page_match = re.search(r"page\s+(\d+)", question.lower())
        if page_match:
            page_num = int(page_match.group(1))
            visuals_dir = os.path.join(STORAGE_PATH, "Visual_Assets")
            page_img_path = None
            source_file = None

            for filename in os.listdir(visuals_dir) if os.path.exists(visuals_dir) else []:
                if f"_page_{page_num}.png" in filename:
                    page_img_path = os.path.join(visuals_dir, filename)
                    source_file = filename.rsplit("_page_", 1)[0] if "_page_" in filename else filename
                    break

            if page_img_path and os.path.exists(page_img_path):
                reply = f"**Page {page_num}**"
                self.last_diagram = {
                    "img_path": page_img_path,
                    "source_file": source_file,
                    "page_num": page_num,
                    "context": "",
                }
                self.memory.append({"role": "assistant", "content": reply})
                return {"text": reply, "sources": [source_file] if source_file else [], "image": page_img_path}

        # IMAGE RETRIEVAL flow
        if self.is_image_retrieval_request(question) and self.db:
            pages = self.find_page_images(question, target_file, top_k=5)
            if pages:
                best = pages[0]
                self.last_diagram = {
                    "img_path": best["img_path"],
                    "source_file": best["source_file"],
                    "page_num": best["page_num"],
                    "context": best.get("text_snippet", ""),
                }

                reply = f"**Retrieved from: {best['source_file']}** (Page {best['page_num']}) — Confidence: {best['confidence']}%"
                if best["description"]:
                    reply += f"\n\n{best['description']}"

                if len(pages) > 1:
                    reply += "\n\n**Other relevant pages:**"
                    for p in pages[1:]:
                        reply += f"\n- {p['source_file']}, Page {p['page_num']} (Confidence: {p['confidence']}%)"

                images = [p["img_path"] for p in pages]
                self.memory.append({"role": "assistant", "content": reply})
                return {
                    "text": reply,
                    "sources": list({p["source_file"] for p in pages}),
                    "image": best["img_path"],
                    "images": images,
                    "confidence": best["confidence"],
                }

        # GENERATE IMAGE flow: user wants to create/generate a new image
        # Image generation is independent — no document retrieval
        if self.is_generate_request(question) and not self.is_modify_request(question):
            reference_img = None
            previous_prompt = ""
            sources = []

            # If user refers to previously shown image, use it as reference
            if self.is_referencing_previous(question) and self.last_diagram:
                reference_img = self.last_diagram["img_path"]
                previous_prompt = self.last_diagram.get("context", "")

            img_path, msg, spec = self.generate_from_scratch(question, previous_prompt, reference_img)

            if img_path:
                self.last_diagram = {
                    "img_path": img_path,
                    "source_file": "Generated",
                    "page_num": None,
                    "context": spec or "",
                }
                reply = f"**Generated Image**\n\n{msg}"
                if spec:
                    reply += f"\n\n**Prompt used:**\n{spec[:300]}..."
                reply += "\n\n*You can ask me to modify this, generate a new one, or use this as reference.*"
                self.memory.append({"role": "assistant", "content": reply})
                return {"text": reply, "sources": [], "image": img_path}
            else:
                reply = f"**Generation Failed**\n\n{msg}"
                self.memory.append({"role": "assistant", "content": reply})
                return {"text": reply, "sources": [], "image": None}

        # STANDARDS CHECK flow: user attached a file and wants to check it
        if self.attachment_context and self.is_standards_check(question):
            context, sources = self.retrieve_context(question, target_file)
            reply = self.check_against_standards(
                question,
                self.attachment_context["content"],
                context,
            )
            reply += f"\n\n*Checked: {self.attachment_context['filename']}*"
            if sources:
                reply += f"\n*Against standards from: {', '.join(sources)}*"
            self.memory.append({"role": "assistant", "content": reply})
            return {"text": reply, "sources": sources, "image": None}

        # File listing
        if any(k in question.lower() for k in ["what files", "list documents", "show me the files", "list files", "what documents", "uploaded files"]):
            files = self.get_all_files()
            if not files:
                return {"text": "No documents uploaded yet.", "sources": [], "image": None}
            reply = f"**All Documents ({len(files)} files):**\n" + "\n".join(f"- {f}" for f in files)
            return {"text": reply, "sources": files, "image": None}

        # Summarize request
        if any(k in question.lower() for k in ["summarize", "summary", "overview", "summarise"]):
            return self._handle_summarize(question, target_file)

        if not self.db:
            return {"text": "No documents indexed. Upload files first.", "sources": [], "image": None}

        # EXTRACT flow
        if self.is_extract_request(question):
            source_img = None
            context = ""
            sources = []

            if self.last_diagram:
                source_img = self.last_diagram["img_path"]
                context = self.last_diagram.get("context", "")
                sources = [self.last_diagram.get("source_file", "")]

                img_path, msg, spec = self.generate_focused_image(question, source_img, context)
                if img_path:
                    reply = f"**Extracted Image**\n\n{msg}\n\nYour focused image is ready!"
                    self.last_diagram["img_path"] = img_path
                    self.memory.append({"role": "assistant", "content": reply})
                    return {"text": reply, "sources": sources, "image": img_path}
            else:
                context, sources = self.retrieve_context(question, target_file)
                if context:
                    img_path, msg, spec = self.generate_focused_image(question, None, context)
                    if img_path:
                        reply = f"**Generated Image**\n\n{msg}\n\nImage created and ready for download!"
                        self.memory.append({"role": "assistant", "content": reply})
                        return {"text": reply, "sources": sources, "image": img_path}

        # MODIFY flow
        if self.is_modify_request(question):
            source_img = None
            context = ""
            sources = []

            if self.last_diagram:
                source_img = self.last_diagram["img_path"]
                context = self.last_diagram.get("context", "")
                sources = [self.last_diagram.get("source_file", "")]

                img_path, msg, spec = self.generate_new_image(question, source_img, context)
                if img_path:
                    reply = f"**New Image Generated**\n\n{msg}\n\nYour brand new image is ready for download!"
                    if spec:
                        reply += f"\n\n**Design Specification:**\n{spec[:500]}..."
                    self.last_diagram["img_path"] = img_path
                    self.memory.append({"role": "assistant", "content": reply})
                    return {"text": reply, "sources": sources, "image": img_path}
            else:
                diagrams = self.find_diagrams(question, target_file, top_k=1)
                if diagrams:
                    best = diagrams[0]
                    source_img = best["img_path"]
                    sources = [best["source_file"]]

            if not source_img:
                context, sources = self.retrieve_context(question, target_file)

            if not context:
                context, ctx_sources = self.retrieve_context(question, target_file)
                sources = list(set(sources + ctx_sources))

            img_path, explanation, dot_code = self.generate_modified_diagram(
                question, source_img, context
            )

            reply = f"**Modified Architecture:**\n\n{explanation}"
            if sources:
                reply += f"\n\n*Based on: {', '.join(sources)}*"

            if img_path:
                self.last_diagram = {
                    "img_path": img_path,
                    "source_file": "Generated",
                    "page_num": None,
                    "context": context,
                }

            self.memory.append({"role": "assistant", "content": reply})
            return {"text": reply, "sources": sources, "image": img_path}

        # FIND diagram flow
        if self.is_diagram_search(question):
            diagrams = self.find_diagrams(question, target_file, top_k=3)

            if diagrams:
                best = diagrams[0]
                context, sources = self.retrieve_context(question, target_file)
                self.last_diagram = {
                    "img_path": best["img_path"],
                    "source_file": best["source_file"],
                    "page_num": best["page_num"],
                    "context": context,
                }

                # Warn user if confidence is low
                if best["confidence"] < 50:
                    reply = f"**Closest match (low confidence {best['confidence']}%):** {best['source_file']} (Page {best['page_num']})"
                    reply += "\n\n⚠️ This may not be what you're looking for. The uploaded documents may not contain the exact diagram you need."
                else:
                    reply = f"**Found: {best['source_file']}** (Page {best['page_num']}) — Confidence: {best['confidence']}%"
                if best["description"]:
                    reply += f"\n\n{best['description']}"
                if best["confidence"] >= 50:
                    reply += "\n\n*You can ask me to modify this diagram or retrieve more images.*"

                if len(diagrams) > 1:
                    reply += "\n\n**Other matches:**"
                    for d in diagrams[1:]:
                        reply += f"\n- {d['source_file']}, Page {d['page_num']} (Confidence: {d['confidence']}%)"

                self.memory.append({"role": "assistant", "content": reply})
                return {
                    "text": reply,
                    "sources": [d["source_file"] for d in diagrams],
                    "image": best["img_path"],
                    "confidence": best["confidence"],
                }

            reply = "No architecture diagrams found matching your query. Try uploading PDFs with diagrams."
            self.memory.append({"role": "assistant", "content": reply})
            return {"text": reply, "sources": [], "image": None}

        # GENERAL Q&A with full document awareness
        expanded_question = self._expand_query_with_history(question)
        # Rewrite vague queries for better retrieval
        search_query = self._rewrite_query(expanded_question)
        context, sources = self.retrieve_context(search_query, target_file)

        # Include attachment context if present
        attachment_note = ""
        if self.attachment_context:
            attachment_note = f"\n\nATTACHED FILE ({self.attachment_context['filename']}):\n{self.attachment_context['content'][:3000]}"

        if (not context or not sources) and not self.attachment_context:
            reply = "I cannot find this specific information in the uploaded documents."
            self.memory.append({"role": "assistant", "content": reply})
            return {"text": reply, "sources": [], "image": None}

        # Only attach images when the query is explicitly about diagrams/visuals
        # NOT for general text Q&A — this was causing irrelevant images to show
        best_image = None
        best_confidence = None
        images = []
        if self.is_diagram_search(question) or self.is_image_retrieval_request(question):
            page_images = self.find_page_images(question, target_file, top_k=3)
            if page_images:
                best_image = page_images[0]["img_path"]
                best_confidence = page_images[0]["confidence"]
                images = [p["img_path"] for p in page_images]
                self.last_diagram = {
                    "img_path": best_image,
                    "source_file": page_images[0]["source_file"],
                    "page_num": page_images[0]["page_num"],
                    "context": context,
                }

        file_awareness = self.get_file_summary()

        system_prompt = f"""You are SUPRABOT, a Technical Enterprise Knowledge Assistant with full awareness of all uploaded documents.

YOUR KNOWLEDGE BASE:
{file_awareness}

RELEVANT DOCUMENT CONTENT:
{context}
{attachment_note}

RULES:
1. Answer ONLY if the retrieved document content above contains the ACTUAL substantive information that answers the question — not just mentions of the topic.
2. A table of contents entry, a page heading, or a passing mention of a keyword is NOT an answer. You need real content: definitions, specifications, descriptions, data.
3. If the retrieved content only mentions the topic without providing the actual information asked for, respond with: "I cannot find detailed information about this in the uploaded documents."
4. Do NOT piece together an answer from scattered fragments, headings, or TOC entries. Do NOT speculate or fill gaps with general knowledge.
5. When you do answer, quote or paraphrase the actual content and cite the exact source (file name and page number).
6. For Excel/CSV data, reference specific rows/columns.
7. Pay attention to conversation history for follow-up questions. If the user refers to "this", "it", "the failure", etc., resolve the reference from prior messages.
8. Do NOT mention diagrams or images unless the user specifically asked for them."""

        history = self._build_history_messages(limit=10)
        history.append({"role": "user", "content": question})

        reply = call_main_sync(
            history,
            system_prompt=system_prompt,
            max_tokens=1500,
            temperature=0.2,
        )
        reply += f"\n\n*Sources: {', '.join(sources)}*"
        self.memory.append({"role": "assistant", "content": reply})
        result = {"text": reply, "sources": sources, "image": best_image, "images": images}
        if best_confidence is not None:
            result["confidence"] = best_confidence
        return result

    def _misra_check(self, question):
        """MISRA C/C++ compliance check on code provided by user."""
        # If there's an attachment, use its content
        code_content = ""
        if self.attachment_context:
            code_content = self.attachment_context["content"]

        prompt = f"""You are a MISRA C/C++ compliance expert. Analyze the code below for MISRA violations.

{"CODE FROM ATTACHED FILE (" + self.attachment_context['filename'] + "):" if self.attachment_context else "USER INPUT:"}
{code_content if code_content else question}

{"ADDITIONAL CONTEXT FROM USER: " + question if code_content else ""}

INSTRUCTIONS:
1. Check against MISRA C:2012 and MISRA C++:2008 rules.
2. For each violation found, report:
   - Rule number (e.g., Rule 8.4, Rule 11.3)
   - Severity: Required / Advisory / Mandatory
   - Line or section where the violation occurs
   - Explanation of why it violates the rule
   - How to fix it
3. If no code is provided, explain what MISRA is and ask the user to paste code or attach a file.
4. At the end, give a compliance summary (total violations by severity).

Be thorough and specific. Only flag actual MISRA violations, not general coding style issues."""

        try:
            return call_main_sync(
                [{"role": "user", "content": prompt}],
                max_tokens=3000,
                temperature=0.1,
            )
        except Exception as e:
            return f"MISRA check failed: {e}"

    def _quick_file_answer(self, question):
        """Answer questions using only the temporary quick file content."""
        if not self.quick_file_context:
            return "No file loaded. Click **Quick File Q&A** and select a file first."

        filename = self.quick_file_context["filename"]
        chunks = self.quick_file_context.get("chunks", [])
        full_content = self.quick_file_context["content"]

        # Expand vague follow-ups using history for better chunk retrieval
        expanded_question = self._expand_query_with_history(question)
        keywords = self.extract_keywords(expanded_question)
        q_lower = expanded_question.lower()

        if chunks and len(full_content) > 15000:
            # Score each chunk by keyword relevance
            scored = []
            for i, chunk in enumerate(chunks):
                chunk_lower = chunk.lower()
                score = sum(2 for w in keywords if w in chunk_lower)
                # Boost exact phrase matches
                if q_lower in chunk_lower:
                    score += 10
                scored.append((score, i, chunk))

            scored.sort(key=lambda x: x[0], reverse=True)
            # Take the most relevant chunks that fit
            relevant_content = "\n\n".join(chunk for _, _, chunk in scored[:8])
        else:
            relevant_content = full_content

        system_prompt = f"""You are SUPRABOT. Answer the user's question using ONLY the file content below.
This is a temporary file — not part of the permanent knowledge base.

FILE: {filename} ({self.quick_file_context['doc_count']} sections/chunks loaded)
CONTENT:
{relevant_content[:20000]}

RULES:
1. Answer ONLY from the file content above. Do not use any other knowledge.
2. If the answer is not in the file, say "This information is not in {filename}."
3. For tabular data (Excel/CSV), reference row numbers and column headers exactly.
4. Be specific and cite the exact data you found.
5. If asked about a specific row/line, quote the full row data.
6. Pay attention to conversation history for follow-up questions. If the user refers to "this", "it", "the failure", "this case", etc., resolve the reference from prior messages."""

        history = self._build_history_messages(limit=10)
        history.append({"role": "user", "content": question})

        try:
            return call_main_sync(
                history,
                system_prompt=system_prompt,
                max_tokens=2000,
                temperature=0.1,
            )
        except Exception as e:
            return f"Error processing question: {e}"

    def _handle_summarize(self, question, target_file=None):
        """Handle summarization requests across all documents."""
        context, sources = self.retrieve_context(question, target_file)

        if not context:
            files = self.get_all_files()
            if not files:
                return {"text": "No documents to summarize.", "sources": [], "image": None}
            # Try a broad search
            context, sources = self.retrieve_context("document overview summary content", target_file)

        if not context:
            return {"text": "Could not retrieve document content for summarization.", "sources": [], "image": None}

        file_list = self.get_file_summary()

        prompt = f"""You are SUPRABOT. Provide a comprehensive summary of the documents.

AVAILABLE DOCUMENTS:
{file_list}

DOCUMENT CONTENT:
{context}

USER REQUEST: {question}

Provide a structured summary covering:
1. Main topics and themes across all documents
2. Key technical details
3. Important specifications or requirements
4. Any standards or compliance information mentioned

Be thorough and organized."""

        reply = call_main_sync(
            [{"role": "user", "content": prompt}],
            max_tokens=2000,
            temperature=0.2,
        )
        reply += f"\n\n*Sources: {', '.join(sources)}*"
        self.memory.append({"role": "assistant", "content": reply})
        return {"text": reply, "sources": sources, "image": None}
