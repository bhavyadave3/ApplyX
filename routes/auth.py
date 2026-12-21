import re
from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from automation.application_assistant import stop_assistance
from database import get_db, integrity_error_types, is_unique_violation, log_activity


bp = Blueprint("auth", __name__)


def _close_browser_assistance():
    user_id = session.get("user_id")
    token = session.get("automation_token")
    if user_id and token:
        stop_assistance(token, user_id)


@bp.route("/register", methods=("GET", "POST"))
def register():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        name = request.form.get("full_name", "").strip()[:120]
        password = request.form.get("password", "")
        error = None
        if not name:
            error = "Enter your name."
        elif not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            error = "Enter a valid email address."
        elif len(password) < 10 or len(password) > 1024:
            error = "Use a password between 10 and 1024 characters."
        else:
            db = get_db()
            try:
                cursor = db.execute(
                    """INSERT INTO users (email, password_hash, full_name)
                       VALUES (?, ?, ?) RETURNING id""",
                    (email, generate_password_hash(password), name),
                )
                user_id = cursor.fetchone()["id"]
                db.commit()
                _close_browser_assistance()
                session.clear()
                session["user_id"] = user_id
                session.permanent = True
                log_activity(user_id, "Account created")
                return redirect(url_for("main.dashboard"))
            except integrity_error_types() as exc:
                db.rollback()
                if is_unique_violation(exc):
                    error = "An account with that email already exists."
                else:
                    raise
        flash(error, "error")
    return render_template("auth.html", mode="register")


@bp.route("/login", methods=("GET", "POST"))
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        user = get_db().execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        if user is None or not check_password_hash(user["password_hash"], password):
            flash("Email or password is incorrect.", "error")
        else:
            _close_browser_assistance()
            session.clear()
            session["user_id"] = user["id"]
            session.permanent = True
            log_activity(user["id"], "Signed in")
            return redirect(url_for("main.dashboard"))
    return render_template("auth.html", mode="login")


@bp.post("/logout")
def logout():
    user_id = session.get("user_id")
    if user_id:
        _close_browser_assistance()
        log_activity(user_id, "Signed out")
    session.clear()
    return redirect(url_for("auth.login"))
