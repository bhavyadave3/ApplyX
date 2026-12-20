import re
import sqlite3

from flask import Blueprint, flash, redirect, render_template, request, session, url_for

from database import get_db, log_activity


bp = Blueprint("profile", __name__, url_prefix="/profile")


@bp.route("/", methods=("GET", "POST"))
def index():
    db = get_db()
    user_id = session["user_id"]
    if request.method == "POST":
        name = request.form.get("full_name", "").strip()[:120]
        email = request.form.get("email", "").strip().lower()[:254]
        location = request.form.get("location", "").strip()[:160]
        headline = request.form.get("headline", "").strip()[:200]
        if not name or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            flash("Enter a name and a valid email address.", "error")
        else:
            try:
                db.execute(
                    "UPDATE users SET full_name = ?, email = ?, location = ?, headline = ? WHERE id = ?",
                    (name, email, location, headline, user_id),
                )
                db.commit()
            except sqlite3.IntegrityError as error:
                db.rollback()
                if "UNIQUE constraint failed" in str(error):
                    flash("That email address is already associated with another account.", "error")
                else:
                    raise
            else:
                log_activity(user_id, "Updated profile")
                flash("Profile saved.", "success")
                return redirect(url_for("profile.index"))
    user = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    return render_template("profile.html", user=user)
