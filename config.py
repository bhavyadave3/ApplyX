import os
import secrets
from pathlib import Path


class Config:
    SECRET_KEY = os.environ.get("APPLYX_SECRET_KEY")
    DATABASE_URL = os.environ.get("DATABASE_URL")
    DATA_DIR = os.environ.get("APPLYX_DATA_DIR")
    PUBLIC_URL = os.environ.get("APPLYX_PUBLIC_URL", "").rstrip("/")
    SMTP_HOST = os.environ.get("SMTP_HOST", "smtp.gmail.com")
    SMTP_PORT = int(os.environ.get("SMTP_PORT", "587"))
    SMTP_USERNAME = os.environ.get("SMTP_USERNAME", "")
    SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")
    SMTP_FROM = os.environ.get("SMTP_FROM", SMTP_USERNAME)
    SMTP_USE_TLS = os.environ.get("SMTP_USE_TLS", "true").lower() == "true"
    SMTP_USE_SSL = os.environ.get("SMTP_USE_SSL", "false").lower() == "true"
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
    app.config["PUBLIC_URL"] = (
        app.config.get("PUBLIC_URL")
        or os.environ.get("RENDER_EXTERNAL_URL", "")
    ).strip().rstrip("/")
    data_dir = Path(app.config["DATA_DIR"]) if app.config.get("DATA_DIR") else instance
    data_dir.mkdir(parents=True, exist_ok=True)
    app.config["DATA_DIR"] = str(data_dir)
    app.config["DATABASE"] = app.config.get("DATABASE") or str(data_dir / "applyx.sqlite3")
    app.config["RESUME_UPLOAD_FOLDER"] = (
        app.config.get("RESUME_UPLOAD_FOLDER")
        or str(data_dir / "uploads" / "resumes")
    )
    app.config["DOCUMENT_UPLOAD_FOLDER"] = (
        app.config.get("DOCUMENT_UPLOAD_FOLDER")
        or str(data_dir / "uploads" / "documents")
    )
    Path(app.config["RESUME_UPLOAD_FOLDER"]).mkdir(parents=True, exist_ok=True)
    Path(app.config["DOCUMENT_UPLOAD_FOLDER"]).mkdir(parents=True, exist_ok=True)

    if not app.config.get("SECRET_KEY"):
        key_path = data_dir / "secret_key"
        try:
            with key_path.open("x", encoding="utf-8") as key_file:
                key_file.write(secrets.token_hex(32))
        except FileExistsError:
            pass
        app.config["SECRET_KEY"] = key_path.read_text(encoding="utf-8").strip()
        if len(app.config["SECRET_KEY"]) < 64:
            raise RuntimeError("The ApplyX secret key file is invalid.")
