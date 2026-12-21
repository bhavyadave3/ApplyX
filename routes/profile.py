import re
from flask import abort, Blueprint, flash, redirect, render_template, request, session, url_for

from database import (
    get_db,
    integrity_error_types,
    is_unique_violation,
    log_activity,
)
from models.constants import SPECIALIZATIONS
from services.matching import refresh_user_matches
from services.preferences import get_preferences, save_preferences


bp = Blueprint("profile", __name__, url_prefix="/profile")


@bp.route("/", methods=("GET", "POST"))
def index():
    db = get_db()
    user_id = session["user_id"]
    if request.method == "POST":
        form_type = request.form.get("form_type", "profile")
        if form_type == "preferences":
            preferred_categories = [
                item for item in request.form.getlist("categories")
                if item in SPECIALIZATIONS
            ]
            preferred_keywords = [
                item.strip()[:60]
                for item in request.form.get("keywords", "").split(",")
                if item.strip()
            ][:12]
            save_preferences(
                user_id,
                preferred_categories,
                preferred_keywords,
                request.form.get("preferred_location", "").strip()[:160],
                request.form.get("employment_type", "").strip()[:80],
                request.form.get("remote_only") == "1",
            )
            refresh_user_matches(user_id)
            log_activity(user_id, "Updated job preferences")
            flash("Job preferences saved. Match rankings were refreshed.", "success")
            return redirect(url_for("profile.index"))
        if form_type != "profile":
            abort(400)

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
            except integrity_error_types() as error:
                db.rollback()
                if is_unique_violation(error):
                    flash("That email address is already associated with another account.", "error")
                else:
                    raise
            else:
                log_activity(user_id, "Updated profile")
                flash("Profile saved.", "success")
                return redirect(url_for("profile.index"))
    user = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    preferences = get_preferences(user_id)
    return render_template(
        "profile.html", user=user, preferences=preferences, categories=SPECIALIZATIONS
    )
