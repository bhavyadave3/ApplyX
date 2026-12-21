import re
import smtplib
from flask import abort, Blueprint, current_app, flash, redirect, render_template, request, session, url_for

from database import (
    get_db,
    integrity_error_types,
    is_unique_violation,
    log_activity,
)
from models.constants import SPECIALIZATIONS
from services.matching import refresh_user_matches
from services.email_verification import (
    email_delivery_configuration_error,
    is_disposable_email,
    issue_verification_token,
    release_verification_cooldown,
    send_verification_email,
)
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
        existing_email = db.execute(
            "SELECT email FROM users WHERE id = ?", (user_id,)
        ).fetchone()["email"]
        email_changed = email != existing_email
        if not name or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            flash("Enter a name and a valid email address.", "error")
        elif email_changed and is_disposable_email(email):
            flash(
                "Temporary email addresses are not accepted. Use a permanent email address.",
                "error",
            )
        else:
            try:
                db.execute(
                    "UPDATE users SET full_name = ?, email = ?, location = ?, headline = ? WHERE id = ?",
                    (name, email, location, headline, user_id),
                )
                if email_changed:
                    db.execute(
                        """UPDATE email_verifications
                           SET token_hash = '', expires_at = '', last_sent_at = '',
                               verified_at = NULL
                           WHERE user_id = ?""",
                        (user_id,),
                    )
                    db.execute(
                        "DELETE FROM password_reset_tokens WHERE user_id = ?",
                        (user_id,),
                    )
                    db.execute(
                        """INSERT INTO user_auth_versions (user_id, version)
                           VALUES (?, 1)
                           ON CONFLICT(user_id) DO UPDATE SET
                             version = user_auth_versions.version + 1""",
                        (user_id,),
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
                if email_changed:
                    token = issue_verification_token(user_id, reset=True)
                    configuration_error = email_delivery_configuration_error()
                    if configuration_error:
                        release_verification_cooldown(user_id, token)
                        current_app.logger.warning(
                            "Email verification is not configured: %s", configuration_error
                        )
                        message = (
                            "Email updated, but verification cannot be sent: "
                            + configuration_error
                        )
                        category = "error"
                    else:
                        try:
                            send_verification_email(email, name, token)
                        except (OSError, RuntimeError, smtplib.SMTPException):
                            release_verification_cooldown(user_id, token)
                            current_app.logger.exception(
                                "Could not send verification email after address change for account %s",
                                user_id,
                            )
                            message = (
                                "Email updated, but verification could not be sent. Request a "
                                "new link from the sign-in page after email delivery is configured."
                            )
                            category = "error"
                        else:
                            message = "Email updated. Verify the new address before signing in."
                            category = "success"
                    session.clear()
                    flash(message, category)
                    return redirect(url_for("auth.login"))
                flash("Profile saved.", "success")
                return redirect(url_for("profile.index"))
    user = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    preferences = get_preferences(user_id)
    return render_template(
        "profile.html", user=user, preferences=preferences, categories=SPECIALIZATIONS
    )
