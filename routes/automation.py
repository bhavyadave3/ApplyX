from flask import Blueprint, flash, jsonify, redirect, render_template, session, url_for

from automation.application_assistant import (
    assistance_state,
    start_assistance,
    stop_assistance,
)
from database import get_db, log_activity


bp = Blueprint("automation", __name__, url_prefix="/jobs")


@bp.post("/<int:job_id>/assist")
def start(job_id):
    if session.get("automation_token"):
        stop_assistance(session["automation_token"], session["user_id"])
        session.pop("automation_token", None)
    db = get_db()
    job = db.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    user = db.execute(
        "SELECT full_name, email, location FROM users WHERE id = ?",
        (session["user_id"],),
    ).fetchone()
    if not job:
        return render_template("not_found.html"), 404
    try:
        token = start_assistance(
            session["user_id"], job_id, job["application_url"], dict(user)
        )
    except ValueError as error:
        flash(str(error), "error")
        return redirect(url_for("main.job_detail", job_id=job_id))
    session["automation_token"] = token
    log_activity(session["user_id"], "Opened browser application assistant", job["company"])
    flash(
        "Browser assistance started. Only your profile name, email, and location may be prefilled. "
        "Review every field and submit the application yourself.",
        "success",
    )
    return redirect(url_for("main.job_detail", job_id=job_id))


@bp.post("/<int:job_id>/assist/stop")
def stop(job_id):
    token = session.get("automation_token")
    if token and stop_assistance(token, session["user_id"], job_id):
        session.pop("automation_token", None)
    flash("Browser assistance stopped.", "success")
    return redirect(url_for("main.job_detail", job_id=job_id))


@bp.get("/<int:job_id>/assist/status")
def status(job_id):
    token = session.get("automation_token")
    state = assistance_state(token, session["user_id"], job_id) if token else None
    if not state:
        return jsonify({"state": "closed"}), 200
    return jsonify(state)
