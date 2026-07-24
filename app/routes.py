"""Flask routes - API endpoints and page rendering."""

import os
import json
import shutil
import threading
import time
import uuid

from flask import Blueprint, render_template, request, jsonify, send_file

from app.config import STORAGE_PATH, DOCUMENTS_DIR
from app.chat_engine import ChatEngine
from app.document_loader import build_index, ensure_storage_dirs

bp = Blueprint("main", __name__)

engine = ChatEngine()
app_state = {"ready": False, "status": "Initializing..."}

CHATS_DIR = os.path.join(STORAGE_PATH, "chat_history")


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
    os.makedirs(CHATS_DIR, exist_ok=True)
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


@bp.route("/api/reindex", methods=["POST"])
def reindex():
    """Force a full index rebuild (e.g. after changing embedding logic)."""
    app_state["ready"] = False
    app_state["status"] = "Rebuilding index..."
    threading.Thread(target=init_index, args=(True,), daemon=True).start()
    return jsonify({"success": True, "message": "Full reindex started"})


@bp.route("/api/chat", methods=["POST"])
def chat():
    data = request.json
    question = data.get("question", "").strip()
    mode = data.get("mode", "Enterprise")
    target_file = data.get("file")
    chat_id = data.get("chat_id")

    if not question:
        return jsonify({"error": "No question provided"}), 400

    if not app_state["ready"] and mode == "Enterprise":
        return jsonify({"error": "Still indexing documents. Please wait."}), 503

    try:
        result = engine.ask(question, mode=mode, target_file=target_file)

        if chat_id:
            _save_message(chat_id, "user", question)
            _save_message(chat_id, "assistant", result.get("text", ""), result.get("image"), result.get("sources"), result.get("images"))

        return jsonify(result)
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# --- Chat History API ---

@bp.route("/api/chats")
def list_chats():
    """List all saved chats, newest first."""
    chats = []
    if os.path.exists(CHATS_DIR):
        for filename in os.listdir(CHATS_DIR):
            if filename.endswith(".json"):
                filepath = os.path.join(CHATS_DIR, filename)
                try:
                    with open(filepath, "r") as f:
                        data = json.load(f)
                    chats.append({
                        "id": data["id"],
                        "title": data.get("title", "New Chat"),
                        "created_at": data.get("created_at", 0),
                        "updated_at": data.get("updated_at", 0),
                    })
                except (json.JSONDecodeError, KeyError):
                    continue
    chats.sort(key=lambda c: c["updated_at"], reverse=True)
    return jsonify({"chats": chats})


@bp.route("/api/chats", methods=["POST"])
def create_chat():
    """Create a new chat session."""
    chat_id = str(uuid.uuid4())[:8]
    now = int(time.time() * 1000)
    chat_data = {
        "id": chat_id,
        "title": "New Chat",
        "created_at": now,
        "updated_at": now,
        "messages": [],
    }
    filepath = os.path.join(CHATS_DIR, f"{chat_id}.json")
    with open(filepath, "w") as f:
        json.dump(chat_data, f)
    return jsonify(chat_data)


@bp.route("/api/chats/<chat_id>")
def get_chat(chat_id):
    """Get full chat with messages."""
    filepath = os.path.join(CHATS_DIR, f"{chat_id}.json")
    if not os.path.exists(filepath):
        return jsonify({"error": "Chat not found"}), 404
    with open(filepath, "r") as f:
        data = json.load(f)
    return jsonify(data)


@bp.route("/api/chats/<chat_id>", methods=["DELETE"])
def delete_chat(chat_id):
    """Delete a chat."""
    filepath = os.path.join(CHATS_DIR, f"{chat_id}.json")
    if os.path.exists(filepath):
        os.remove(filepath)
        return jsonify({"success": True})
    return jsonify({"error": "Chat not found"}), 404


@bp.route("/api/chats/<chat_id>/title", methods=["PUT"])
def rename_chat(chat_id):
    """Rename a chat."""
    filepath = os.path.join(CHATS_DIR, f"{chat_id}.json")
    if not os.path.exists(filepath):
        return jsonify({"error": "Chat not found"}), 404
    data = request.json
    title = data.get("title", "").strip()
    if not title:
        return jsonify({"error": "Title required"}), 400
    with open(filepath, "r") as f:
        chat_data = json.load(f)
    chat_data["title"] = title
    with open(filepath, "w") as f:
        json.dump(chat_data, f)
    return jsonify({"success": True})


def _save_message(chat_id, role, text, image=None, sources=None, images=None):
    """Append a message to a chat file."""
    filepath = os.path.join(CHATS_DIR, f"{chat_id}.json")
    if not os.path.exists(filepath):
        return
    with open(filepath, "r") as f:
        chat_data = json.load(f)

    msg = {"role": role, "text": text, "timestamp": int(time.time() * 1000)}
    if image:
        msg["image"] = image
    if images:
        msg["images"] = images
    if sources:
        msg["sources"] = sources
    chat_data["messages"].append(msg)
    chat_data["updated_at"] = msg["timestamp"]

    if chat_data["title"] == "New Chat" and role == "user":
        chat_data["title"] = text[:50] + ("..." if len(text) > 50 else "")

    with open(filepath, "w") as f:
        json.dump(chat_data, f)


# --- File Management (flat - no departments) ---

@bp.route("/api/files")
def list_files():
    """List all uploaded documents."""
    files = engine.get_all_files()
    return jsonify({"files": files, "count": len(files)})


@bp.route("/api/upload", methods=["POST"])
def upload_file():
    """Upload a file to the documents store."""
    if "file" not in request.files:
        return jsonify({"error": "No file provided"}), 400

    file = request.files["file"]
    filename = file.filename

    # Save to flat documents directory
    target_path = os.path.join(STORAGE_PATH, DOCUMENTS_DIR, filename)
    file.save(target_path)

    app_state["ready"] = False
    app_state["status"] = "Re-indexing..."
    threading.Thread(target=init_index, daemon=True).start()

    return jsonify({"success": True, "filename": filename})


@bp.route("/api/delete", methods=["POST"])
def delete_file():
    """Delete a document."""
    data = request.json
    filename = data.get("filename")

    if not filename:
        return jsonify({"error": "Missing filename"}), 400

    # Check in Documents dir first, then legacy dept dirs
    filepath = os.path.join(STORAGE_PATH, DOCUMENTS_DIR, filename)
    if not os.path.exists(filepath):
        from app.config import DEPARTMENTS
        for dept in DEPARTMENTS:
            alt_path = os.path.join(STORAGE_PATH, dept, filename)
            if os.path.exists(alt_path):
                filepath = alt_path
                break

    if os.path.exists(filepath):
        os.remove(filepath)
        app_state["ready"] = False
        app_state["status"] = "Re-indexing..."
        threading.Thread(target=init_index, args=(True,), daemon=True).start()
        return jsonify({"success": True})

    return jsonify({"error": "File not found"}), 404


# --- Attachment API (for in-chat file checking) ---

@bp.route("/api/attach", methods=["POST"])
def attach_file():
    """Attach a file for in-chat analysis (e.g., standards checking)."""
    if "file" not in request.files:
        return jsonify({"error": "No file provided"}), 400

    file = request.files["file"]
    filename = file.filename

    # Save to attachments dir (temporary)
    attach_dir = os.path.join(STORAGE_PATH, "Attachments")
    os.makedirs(attach_dir, exist_ok=True)
    target_path = os.path.join(attach_dir, filename)
    file.save(target_path)

    success = engine.set_attachment(target_path)
    if success:
        return jsonify({"success": True, "filename": filename})
    return jsonify({"error": "Could not parse the attached file"}), 400


@bp.route("/api/attach", methods=["DELETE"])
def remove_attachment():
    """Remove the current attachment."""
    engine.clear_attachment()
    return jsonify({"success": True})


@bp.route("/api/attachment")
def get_attachment_info():
    """Get info about the current attachment."""
    if engine.attachment_context:
        return jsonify({
            "attached": True,
            "filename": engine.attachment_context["filename"],
        })
    return jsonify({"attached": False})


# --- Quick File API (temporary, not indexed) ---

@bp.route("/api/quickfile", methods=["POST"])
def quick_file_upload():
    """Upload a file for one-time Q&A. Not stored permanently, not indexed."""
    if "file" not in request.files:
        return jsonify({"error": "No file provided"}), 400

    file = request.files["file"]
    filename = file.filename

    # Save to temp dir
    temp_dir = os.path.join(STORAGE_PATH, "Temp_QuickFile")
    os.makedirs(temp_dir, exist_ok=True)
    target_path = os.path.join(temp_dir, filename)
    file.save(target_path)

    success = engine.set_quick_file(target_path)
    if success:
        return jsonify({"success": True, "filename": filename})
    return jsonify({"error": "Could not parse this file"}), 400


@bp.route("/api/quickfile", methods=["DELETE"])
def quick_file_remove():
    """Clear the temporary quick file."""
    engine.clear_quick_file()
    return jsonify({"success": True})


# --- Image Routes ---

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


@bp.route("/api/image/download")
def download_image():
    """Download an image file."""
    path = request.args.get("path", "")
    if not path or not os.path.exists(path):
        return "Not found", 404
    if not path.startswith(STORAGE_PATH):
        return "Forbidden", 403
    return send_file(path, mimetype="image/png", as_attachment=True,
                     download_name=os.path.basename(path))
