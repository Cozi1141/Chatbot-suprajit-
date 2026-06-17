"""Entry point - start the SUPRABOT Flask server."""

from flask import Flask
from app.config import SECRET_KEY
from app.routes import bp, start_background_index


def create_app():
    app = Flask(__name__, template_folder="app/templates", static_folder="app/static")
    app.secret_key = SECRET_KEY
    app.register_blueprint(bp)
    return app


if __name__ == "__main__":
    app = create_app()
    start_background_index()
    print("\n✨ SUPRABOT starting at http://localhost:5000\n")
    app.run(host="0.0.0.0", port=5000, debug=False)
