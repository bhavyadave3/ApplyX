import os
import uuid

from flask import Blueprint, current_app, flash, redirect, render_template, request, send_file, session, url_for
from werkzeug.utils import secure_filename

from database import get_db, log_activity
from services.matching import refresh_user_matches
from services.resumes import CATEGORIES, extract_text, suggest_category


bp = Blueprint("resumes", __name__, url_prefix="/resumes")
ALLOWED_EXTENSIONS = {"pdf", "docx"}


@bp.get("/")
def index():
    rows = get_db().execute(
        "SELECT * FROM resumes WHERE user_id = ? ORDER BY category, is_default DESC, created_at DESC",
        (session["user_id"],),
    ).fetchall()
    return render_template("resumes.html", resumes=rows, categories=CATEGORIES)


@bp.post("/upload")
def upload():
    uploaded = request.files.get("resume")
    if not uploaded or not uploaded.filename:
        flash("Choose a PDF or DOCX resume to upload.", "error")
        return redirect(url_for("resumes.index"))
    safe_name = secure_filename(uploaded.filename)
    extension = safe_name.rsplit(".", 1)[-1].lower() if "." in safe_name else ""
    if extension not in ALLOWED_EXTENSIONS:
        flash("Only PDF and DOCX files are supported.", "error")
        return redirect(url_for("resumes.index"))
    stored_name = uuid.uuid4().hex + "." + extension
    path = os.path.join(current_app.config["RESUME_UPLOAD_FOLDER"], stored_name)
    uploaded.save(path)
    try:
        text = extract_text(path, extension)
        if not text:
            raise ValueError("No readable text was found. Try a text-based PDF or DOCX.")
    except Exception as error:
        if os.path.exists(path):
            os.remove(path)
        if isinstance(error, (ValueError, RuntimeError)):
            flash(str(error), "error")
            return redirect(url_for("resumes.index"))
        raise

    category = request.form.get("category", "")
    if category not in CATEGORIES:
        category = suggest_category(text)
    db = get_db()
    db.execute(
        """INSERT INTO resumes (user_id, original_name, stored_name, category, extracted_text)
           VALUES (?, ?, ?, ?, ?)""",
        (session["user_id"], safe_name[:250], stored_name, category, text),
    )
    db.commit()
    refresh_user_matches(session["user_id"])
    log_activity(session["user_id"], "Uploaded a resume", category)
    flash("Resume uploaded and analyzed.", "success")
    return redirect(url_for("resumes.index"))


@bp.get("/<int:resume_id>/download")
def download(resume_id):
    resume = get_db().execute(
        "SELECT * FROM resumes WHERE id = ? AND user_id = ?",
        (resume_id, session["user_id"]),
    ).fetchone()
    if not resume:
        return render_template("not_found.html"), 404
    return send_file(
        os.path.join(current_app.config["RESUME_UPLOAD_FOLDER"], resume["stored_name"]),
        as_attachment=True, download_name=resume["original_name"],
    )


@bp.post("/<int:resume_id>/rename")
def rename(resume_id):
    name = secure_filename(request.form.get("name", "").strip())[:250]
    if not name:
        flash("Enter a valid file name.", "error")
    else:
        result = get_db().execute(
            "UPDATE resumes SET original_name = ? WHERE id = ? AND user_id = ?",
            (name, resume_id, session["user_id"]),
        )
        get_db().commit()
        if result.rowcount:
            flash("Resume renamed.", "success")
        else:
            return render_template("not_found.html"), 404
    return redirect(url_for("resumes.index"))


@bp.post("/<int:resume_id>/default")
def set_default(resume_id):
    db = get_db()
    resume = db.execute(
        "SELECT * FROM resumes WHERE id = ? AND user_id = ?",
        (resume_id, session["user_id"]),
    ).fetchone()
    if not resume:
        return render_template("not_found.html"), 404
    db.execute(
        "UPDATE resumes SET is_default = 0 WHERE user_id = ? AND category = ?",
        (session["user_id"], resume["category"]),
    )
    db.execute("UPDATE resumes SET is_default = 1 WHERE id = ?", (resume_id,))
    db.commit()
    flash("Default resume updated for " + resume["category"] + ".", "success")
    return redirect(url_for("resumes.index"))


@bp.post("/<int:resume_id>/delete")
def delete(resume_id):
    db = get_db()
    resume = db.execute(
        "SELECT * FROM resumes WHERE id = ? AND user_id = ?",
        (resume_id, session["user_id"]),
    ).fetchone()
    if not resume:
        return render_template("not_found.html"), 404
    db.execute("DELETE FROM resumes WHERE id = ?", (resume_id,))
    db.commit()
    path = os.path.join(current_app.config["RESUME_UPLOAD_FOLDER"], resume["stored_name"])
    if os.path.exists(path):
        os.remove(path)
    refresh_user_matches(session["user_id"])
    log_activity(session["user_id"], "Deleted a resume", resume["original_name"])
    flash("Resume and its match recommendations removed.", "success")
    return redirect(url_for("resumes.index"))
