import os
import secrets
from pathlib import Path


class Config:
    SECRET_KEY = os.environ.get("APPLYX_SECRET_KEY")
    MAX_CONTENT_LENGTH = 8 * 1024 * 1024
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.environ.get("APPLYX_HTTPS", "").lower() == "true"
    PERMANENT_SESSION_LIFETIME = 60 * 60 * 24 * 14
    DATABASE = None
    RESUME_UPLOAD_FOLDER = None
    DOCUMENT_UPLOAD_FOLDER = None


def configure_instance(app):
    instance = Path(app.instance_path)
    instance.mkdir(parents=True, exist_ok=True)
    app.config["DATABASE"] = str(instance / "applyx.sqlite3")
    app.config["RESUME_UPLOAD_FOLDER"] = str(instance / "uploads" / "resumes")
    app.config["DOCUMENT_UPLOAD_FOLDER"] = str(instance / "uploads" / "documents")
    Path(app.config["RESUME_UPLOAD_FOLDER"]).mkdir(parents=True, exist_ok=True)
    Path(app.config["DOCUMENT_UPLOAD_FOLDER"]).mkdir(parents=True, exist_ok=True)

    if not app.config.get("SECRET_KEY"):
        key_path = instance / "secret_key"
        try:
            with key_path.open("x", encoding="utf-8") as key_file:
                key_file.write(secrets.token_hex(32))
        except FileExistsError:
            pass
        app.config["SECRET_KEY"] = key_path.read_text(encoding="utf-8").strip()
        if len(app.config["SECRET_KEY"]) < 64:
            raise RuntimeError("The ApplyX secret key file is invalid.")
