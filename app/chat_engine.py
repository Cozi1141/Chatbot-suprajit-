"""Core chat logic - diagram-first: find architecture diagrams, then modify on request."""

import os
import re
import time
import string

from app.config import STORAGE_PATH, DEPARTMENTS
from app.bedrock_client import call_main_sync, call_vision_sync, generate_image
from app.document_loader import downscale_image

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
        # Track the last shown diagram so user can say "modify this"
        self.last_diagram = None  # {img_path, source_file, page_num, context}

    def set_db(self, db):
        self.db = db

    def extract_keywords(self, question):
        clean = question.lower().translate(str.maketrans("", "", string.punctuation))
        return [w for w in clean.split() if w not in STOPWORDS and len(w) > 1]

    def is_diagram_search(self, q):
        q_lower = q.lower()
        return any(k in q_lower for k in DIAGRAM_KEYWORDS)

    def is_modify_request(self, q):
        q_lower = q.lower()
        return any(k in q_lower for k in MODIFY_KEYWORDS)

    def is_extract_request(self, q):
        """Check if user wants to extract/focus on a specific part and get an image."""
        q_lower = q.lower()
        extract_keywords = ["extract", "focus on", "show only", "isolate", "get image of", "image of", "just the", "only"]
        return any(k in q_lower for k in extract_keywords)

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

    def find_diagrams(self, question, target_dept="All", target_file=None, top_k=5):
        """Search FAISS for pages that contain diagrams matching the query."""
        if not self.db:
            return []

        search_filter = {}
        if target_file:
            search_filter = {"filename": target_file}
        elif target_dept != "All":
            search_filter = {"department": target_dept}

        search_kwargs = {"k": 20}
        if search_filter:
            search_kwargs["filter"] = search_filter

        docs = self.db.similarity_search(question, **search_kwargs)
        keywords = self.extract_keywords(question)

        scored = []
        for rank, doc in enumerate(docs):
            img_path = doc.metadata.get("img")
            if not img_path or not os.path.exists(img_path):
                continue

            content_lower = doc.page_content.lower()
            visual_desc = doc.metadata.get("visual_description", "").lower()

            score = 1.0 / (rank + 1)
            # Boost keyword matches
            score += sum(0.3 for w in keywords if w in content_lower or w in visual_desc)
            # Strong boost for diagram pages
            if doc.metadata.get("has_diagram"):
                score *= 3.0
            elif any(k in visual_desc for k in ("diagram", "block", "flow", "architecture", "schematic")):
                score *= 2.5
            elif "chart" in visual_desc or "table" in visual_desc:
                score *= 1.2

            scored.append({
                "score": score,
                "img_path": img_path,
                "source_file": doc.metadata.get("filename"),
                "page_num": doc.metadata.get("page_number"),
                "department": doc.metadata.get("department"),
                "description": doc.metadata.get("visual_description", ""),
                "text_snippet": doc.page_content[:300],
            })

        scored.sort(key=lambda x: x["score"], reverse=True)
        return scored[:top_k]

    def retrieve_context(self, question, target_dept="All", target_file=None):
        """Get text context for answering questions."""
        if not self.db:
            return "", []

        search_filter = {}
        if target_file:
            search_filter = {"filename": target_file}
        elif target_dept != "All":
            search_filter = {"department": target_dept}

        search_kwargs = {"k": 10}
        if search_filter:
            search_kwargs["filter"] = search_filter

        docs = self.db.similarity_search(question, **search_kwargs)
        if not docs:
            return "", []

        seen = set()
        chunks = []
        sources = []
        for doc in docs[:6]:
            snippet = doc.page_content[:500]
            if snippet not in seen:
                seen.add(snippet)
                fname = doc.metadata.get("filename", "?")
                page = doc.metadata.get("page_number", "?")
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

        # Pass 1: Plan the modification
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

        # Pass 2: Generate Graphviz DOT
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
        # Step 1: Analyze what needs to be extracted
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

        # Step 2: Generate the focused image
        print(f"Generating focused image: {image_prompt[:80]}...")
        img_path = generate_image(image_prompt)

        if img_path:
            return img_path, f"✅ Extracted and generated image of: {request.split()[-3:]}...", image_prompt
        else:
            return None, "Failed to generate focused image", image_prompt

    def generate_new_image(self, request, source_img_path, context_text):
        """Generate a completely new image using Stable Diffusion based on user request."""
        if not os.path.exists(source_img_path):
            return None, "Source image not found", None

        # Step 1: Analyze the original image with vision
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

        # Step 2: Create a detailed prompt for image generation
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

        # Step 3: Generate the image using Stable Diffusion
        print(f"Generating image with prompt: {image_prompt[:100]}...")
        img_path = generate_image(image_prompt)

        if img_path:
            return img_path, f"✅ Generated brand new image based on: {request}", image_prompt
        else:
            return None, "Failed to generate image using Stable Diffusion", image_prompt

    def _extract_svg(self, text):
        """Extract SVG code from Claude response."""
        m = re.search(r"\[SVG_START\](.*?)\[SVG_END\]", text, re.DOTALL)
        if m:
            return m.group(1).strip()
        m = re.search(r"(<svg.*?</svg>)", text, re.DOTALL)
        if m:
            return m.group(1).strip()
        return None

    def _render_svg_to_png(self, svg_code):
        """Convert SVG to PNG using PIL."""
        try:
            from io import BytesIO
            import base64

            output_dir = os.path.join(STORAGE_PATH, "Generated_Diagrams")
            os.makedirs(output_dir, exist_ok=True)
            timestamp = int(time.time() * 1000)

            # Try using cairosvg if available
            try:
                import cairosvg
                output_path = os.path.join(output_dir, f"generated_{timestamp}.png")
                cairosvg.svg2png(bytestring=svg_code.encode(), write_to=output_path, dpi=300)
                if os.path.exists(output_path):
                    return output_path
            except ImportError:
                pass

            # Fallback: Convert SVG to PIL Image using PIL's text rendering
            try:
                from PIL import Image, ImageDraw
                width, height = 1200, 800
                img = Image.new('RGB', (width, height), color=(255, 255, 255))
                draw = ImageDraw.Draw(img)

                # Extract text from SVG and render
                texts = re.findall(r'<text[^>]*x="([^"]*)"[^>]*y="([^"]*)"[^>]*>([^<]*)</text>', svg_code)
                for x, y, text in texts:
                    try:
                        draw.text((int(float(x)), int(float(y))), text, fill=(0, 0, 0))
                    except:
                        pass

                output_path = os.path.join(output_dir, f"generated_{timestamp}.png")
                img.save(output_path)
                return output_path
            except Exception as e:
                print(f"PIL rendering failed: {e}")

            return None

        except Exception as e:
            print(f"SVG to PNG conversion error: {e}")
            return None

    def modify_image_text(self, source_img_path, old_text, new_text):
        """Modify text in an image by replacing old_text with new_text."""
        try:
            if not os.path.exists(source_img_path):
                return None, "Source image not found"

            # Open image
            img = Image.open(source_img_path)
            img_copy = img.copy()

            # Convert to RGB if needed
            if img_copy.mode == 'RGBA':
                background = Image.new('RGB', img_copy.size, (255, 255, 255))
                background.paste(img_copy, mask=img_copy.split()[3] if len(img_copy.split()) > 3 else None)
                img_copy = background
            elif img_copy.mode != 'RGB':
                img_copy = img_copy.convert('RGB')

            # Use OCR to find text locations and replace
            try:
                from paddleocr import PaddleOCR
                ocr = PaddleOCR(use_angle_cls=True, lang='en')
                result = ocr.ocr(source_img_path, cls=True)

                draw = ImageDraw.Draw(img_copy)

                # Try to load a font, fall back to default
                try:
                    font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 24)
                except:
                    font = ImageFont.load_default()

                replaced_count = 0
                if result:
                    for line in result:
                        for word_info in line:
                            text = word_info[1]
                            confidence = word_info[2]

                            # Check if this text matches (case-insensitive)
                            if old_text.lower() in text.lower():
                                # Get bounding box
                                bbox = word_info[0]
                                x_min = min([p[0] for p in bbox])
                                y_min = min([p[1] for p in bbox])
                                x_max = max([p[0] for p in bbox])
                                y_max = max([p[1] for p in bbox])

                                # Draw white rectangle to cover old text
                                draw.rectangle([x_min-5, y_min-5, x_max+5, y_max+5], fill=(255, 255, 255))

                                # Draw new text
                                new_text_replaced = text.replace(old_text, new_text)
                                draw.text((x_min, y_min), new_text_replaced, fill=(0, 0, 0), font=font)
                                replaced_count += 1

                if replaced_count == 0:
                    return None, f"Text '{old_text}' not found in image"

                # Save modified image
                output_dir = os.path.join(STORAGE_PATH, "Generated_Diagrams")
                os.makedirs(output_dir, exist_ok=True)
                timestamp = int(time.time() * 1000)
                output_path = os.path.join(output_dir, f"modified_{timestamp}.png")
                img_copy.save(output_path)

                return output_path, f"Successfully replaced '{old_text}' with '{new_text}' ({replaced_count} instance(s))"

            except ImportError:
                return None, "PaddleOCR not available for text detection"

        except Exception as e:
            print(f"Image modification error: {e}")
            return None, f"Error modifying image: {str(e)}"

    def ask(self, question, mode="Enterprise", target_dept="All", target_file=None):
        """Main entry point. Workflow: find diagrams → show → modify on request."""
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

        # Direct page request: "page 9", "show page 5", etc.
        page_match = re.search(r"page\s+(\d+)", question.lower())
        if page_match:
            page_num = int(page_match.group(1))
            # Construct the page image path
            visuals_dir = os.path.join(STORAGE_PATH, "Visual_Assets")
            page_img_path = None

            for filename in os.listdir(visuals_dir) if os.path.exists(visuals_dir) else []:
                if f"_page_{page_num}.png" in filename:
                    page_img_path = os.path.join(visuals_dir, filename)
                    break

            if page_img_path and os.path.exists(page_img_path):
                # Get the original PDF page from documents
                reply = f"**Page {page_num}**"
                self.memory.append({"role": "assistant", "content": reply})
                return {"text": reply, "sources": ["DLP on Cluster_Technical data.pdf"], "image": page_img_path}

        # File listing
        if any(k in question.lower() for k in ["what files", "list documents", "show me the files"]):
            files = self.get_all_files(target_dept)
            if not files:
                return {"text": f"No documents in {target_dept} yet.", "sources": [], "image": None}
            reply = f"**Documents in {target_dept}:**\n" + "\n".join(f"- {f}" for f in files)
            return {"text": reply, "sources": files, "image": None}

        if not self.db:
            return {"text": "No documents indexed. Upload files first.", "sources": [], "image": None}

        # EXTRACT flow: user wants to focus on a specific part and get an IMAGE
        if self.is_extract_request(question):
            source_img = None
            context = ""
            sources = []

            # If we have a page/diagram shown, extract from that
            if self.last_diagram:
                source_img = self.last_diagram["img_path"]
                context = self.last_diagram.get("context", "")
                sources = [self.last_diagram.get("source_file", "")]

                # Generate a focused image on the requested part
                img_path, msg, spec = self.generate_focused_image(question, source_img, context)
                if img_path:
                    reply = f"**Extracted Image**\n\n{msg}\n\n✅ Your focused image is ready!"

                    self.last_diagram["img_path"] = img_path

                    self.memory.append({"role": "assistant", "content": reply})
                    return {"text": reply, "sources": sources, "image": img_path}
            else:
                # Search for content matching the extract request
                context, sources = self.retrieve_context(question, target_dept, target_file)
                if context:
                    img_path, msg, spec = self.generate_focused_image(question, None, context)
                    if img_path:
                        reply = f"**Generated Image**\n\n{msg}\n\n✅ Image created and ready for download!"
                        self.memory.append({"role": "assistant", "content": reply})
                        return {"text": reply, "sources": sources, "image": img_path}

        # MODIFY flow: user wants to change a diagram (either last shown or find + modify)
        if self.is_modify_request(question):
            source_img = None
            context = ""
            sources = []

            # If we showed a diagram/page before, generate new image based on it
            if self.last_diagram:
                source_img = self.last_diagram["img_path"]
                context = self.last_diagram.get("context", "")
                sources = [self.last_diagram.get("source_file", "")]

                # Generate a completely new image based on the request
                img_path, msg, spec = self.generate_new_image(question, source_img, context)
                if img_path:
                    reply = f"**New Image Generated**\n\n{msg}\n\n✅ Your brand new image is ready for download!"
                    if spec:
                        reply += f"\n\n**Design Specification:**\n{spec[:500]}..."

                    # Update last_diagram with the new generated image
                    self.last_diagram["img_path"] = img_path

                    self.memory.append({"role": "assistant", "content": reply})
                    return {"text": reply, "sources": sources, "image": img_path}
            else:
                # Find the best diagram first, then modify it
                diagrams = self.find_diagrams(question, target_dept, target_file, top_k=1)
                if diagrams:
                    best = diagrams[0]
                    source_img = best["img_path"]
                    sources = [best["source_file"]]

            if not source_img:
                context, sources = self.retrieve_context(question, target_dept, target_file)

            if not context:
                context, ctx_sources = self.retrieve_context(question, target_dept, target_file)
                sources = list(set(sources + ctx_sources))

            img_path, explanation, dot_code = self.generate_modified_diagram(
                question, source_img, context
            )

            reply = f"**Modified Architecture:**\n\n{explanation}"
            if sources:
                reply += f"\n\n*Based on: {', '.join(sources)}*"

            # Store the generated diagram as last_diagram for further modifications
            if img_path:
                self.last_diagram = {
                    "img_path": img_path,
                    "source_file": "Generated",
                    "page_num": None,
                    "context": context,
                }

            self.memory.append({"role": "assistant", "content": reply})
            return {"text": reply, "sources": sources, "image": img_path}

        # FIND flow: user is searching for a diagram
        if self.is_diagram_search(question):
            diagrams = self.find_diagrams(question, target_dept, target_file, top_k=3)

            if diagrams:
                best = diagrams[0]
                # Store for future "modify this" requests
                context, sources = self.retrieve_context(question, target_dept, target_file)
                self.last_diagram = {
                    "img_path": best["img_path"],
                    "source_file": best["source_file"],
                    "page_num": best["page_num"],
                    "context": context,
                }

                reply = f"**Found: {best['source_file']}** (Page {best['page_num']})"
                if best["description"]:
                    reply += f"\n\n{best['description']}"
                reply += "\n\n*You can ask me to modify this diagram — e.g., \"add a GPS module\" or \"replace the MCU with ARM Cortex\"*"

                # Show other matches if available
                if len(diagrams) > 1:
                    reply += "\n\n**Other matches:**"
                    for d in diagrams[1:]:
                        reply += f"\n- {d['source_file']}, Page {d['page_num']}"

                self.memory.append({"role": "assistant", "content": reply})
                return {
                    "text": reply,
                    "sources": [d["source_file"] for d in diagrams],
                    "image": best["img_path"],
                }

            # No diagram found, fall through to text answer
            reply = "No architecture diagrams found matching your query. Try uploading PDFs with diagrams."
            self.memory.append({"role": "assistant", "content": reply})
            return {"text": reply, "sources": [], "image": None}

        # GENERAL Q&A: text-based answer from documents
        context, sources = self.retrieve_context(question, target_dept, target_file)

        if not sources:
            reply = "I cannot find this information in the uploaded documents."
            self.memory.append({"role": "assistant", "content": reply})
            return {"text": reply, "sources": [], "image": None}

        prompt = f"""You are SUPRABOT, a Technical Enterprise Knowledge Assistant focused on architecture and design.

COMPANY DOCUMENTS:
{context}

RULES:
1. Answer using ONLY the company documents above.
2. Mention which file and page the information came from.
3. If a diagram/architecture is relevant, mention it so the user can ask to see it.
4. If not in documents, say: "I cannot find this in the uploaded documents."

USER: {question}"""

        reply = call_main_sync(
            [{"role": "user", "content": prompt}],
            max_tokens=1500,
            temperature=0.2,
        )
        reply += f"\n\n*Sources: {', '.join(sources)}*"
        self.memory.append({"role": "assistant", "content": reply})
        return {"text": reply, "sources": sources, "image": None}
