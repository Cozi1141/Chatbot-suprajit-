"""Flask routes - API endpoints and page rendering."""

import os
import shutil
import threading

from flask import Blueprint, render_template, request, jsonify, send_file

from app.config import STORAGE_PATH, DEPARTMENTS
from app.chat_engine import ChatEngine
from app.document_loader import build_index, ensure_storage_dirs

bp = Blueprint("main", __name__)

engine = ChatEngine()
app_state = {"ready": False, "status": "Initializing..."}


def init_index(force=False):
    """Background task: build the FAISS index on startup."""
    def status_cb(msg):
        app_state["status"] = msg

    try:
        db = build_index(status_callback=status_cb, force=force)
        engine.set_db(db)
        app_state["ready"] = True
        app_state["status"] = "Ready"
    except Exception as e:
        app_state["status"] = f"Error: {e}"


def start_background_index():
    ensure_storage_dirs()
    t = threading.Thread(target=init_index, daemon=True)
    t.start()


# --- Page Routes ---

@bp.route("/")
def index():
    return render_template("index.html")


# --- API Routes ---

@bp.route("/api/status")
def status():
    return jsonify({"ready": app_state["ready"], "status": app_state["status"]})


@bp.route("/api/chat", methods=["POST"])
def chat():
    data = request.json
    question = data.get("question", "").strip()
    mode = data.get("mode", "Enterprise")
    dept = data.get("department", "All")
    target_file = data.get("file")

    if not question:
        return jsonify({"error": "No question provided"}), 400

    if not app_state["ready"] and mode == "Enterprise":
        return jsonify({"error": "Still indexing documents. Please wait."}), 503

    try:
        result = engine.ask(question, mode=mode, target_dept=dept, target_file=target_file)
        return jsonify(result)
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@bp.route("/api/files")
def list_files():
    dept = request.args.get("department", "All")
    files = engine.get_all_files(dept)
    return jsonify({"files": files, "department": dept})


@bp.route("/api/departments")
def list_departments():
    return jsonify({"departments": DEPARTMENTS})


@bp.route("/api/upload", methods=["POST"])
def upload_file():
    if "file" not in request.files:
        return jsonify({"error": "No file provided"}), 400

    file = request.files["file"]
    dept = request.form.get("department", "General")

    if dept not in DEPARTMENTS:
        return jsonify({"error": f"Invalid department: {dept}"}), 400

    filename = file.filename
    target_path = os.path.join(STORAGE_PATH, dept, filename)
    file.save(target_path)

    # Re-index in background (incremental - only processes new/changed files)
    app_state["ready"] = False
    app_state["status"] = "Re-indexing..."
    threading.Thread(target=init_index, daemon=True).start()

    return jsonify({"success": True, "filename": filename, "department": dept})


@bp.route("/api/delete", methods=["POST"])
def delete_file():
    data = request.json
    dept = data.get("department")
    filename = data.get("filename")

    if not dept or not filename:
        return jsonify({"error": "Missing department or filename"}), 400

    filepath = os.path.join(STORAGE_PATH, dept, filename)
    if os.path.exists(filepath):
        os.remove(filepath)
        # File removed requires full rebuild (can't remove vectors from FAISS easily)
        app_state["ready"] = False
        app_state["status"] = "Re-indexing..."
        threading.Thread(target=init_index, args=(True,), daemon=True).start()
        return jsonify({"success": True})

    return jsonify({"error": "File not found"}), 404


@bp.route("/api/images")
def list_images():
    """List all PDF page images available."""
    visuals_dir = os.path.join(STORAGE_PATH, "Visual_Assets")
    images = []

    if os.path.exists(visuals_dir):
        for filename in sorted(os.listdir(visuals_dir)):
            if filename.endswith('.png'):
                filepath = os.path.join(visuals_dir, filename)
                images.append({
                    "filename": filename,
                    "path": filepath,
                    "url": f"/api/image?path={filepath}"
                })

    return jsonify({"images": images, "count": len(images)})


@bp.route("/api/page/<int:page_num>")
def get_page_image(page_num):
    """Get a specific PDF page image by page number."""
    visuals_dir = os.path.join(STORAGE_PATH, "Visual_Assets")

    # Search for the page in Visual_Assets
    for filename in os.listdir(visuals_dir):
        if f"_page_{page_num}.png" in filename:
            filepath = os.path.join(visuals_dir, filename)
            if os.path.exists(filepath):
                return send_file(filepath, mimetype="image/png")

    return jsonify({"error": f"Page {page_num} not found"}), 404


@bp.route("/api/image")
def serve_image():
    """Serve an image file from the storage directories."""
    path = request.args.get("path", "")
    if not path or not os.path.exists(path):
        return "Not found", 404
    if not path.startswith(STORAGE_PATH):
        return "Forbidden", 403
    return send_file(path, mimetype="image/png")
