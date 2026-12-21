import re
import smtplib
from flask import Blueprint, current_app, flash, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from automation.application_assistant import stop_assistance
from database import get_db, integrity_error_types, is_unique_violation, log_activity
from services.email_verification import (
    confirm_password_reset,
    confirm_verification_token,
    email_delivery_configuration_error,
    issue_password_reset_token,
    is_disposable_email,
    is_email_verified,
    issue_verification_token,
    password_reset_token_is_valid,
    release_password_reset_cooldown,
    release_verification_cooldown,
    send_password_reset_email,
    send_verification_email,
    token_is_valid,
)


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
        elif is_disposable_email(email):
            error = "Temporary email addresses are not accepted. Use a permanent email address."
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
            except integrity_error_types() as exc:
                db.rollback()
                if is_unique_violation(exc):
                    error = "An account with that email already exists."
                else:
                    raise
            else:
                _close_browser_assistance()
                session.clear()
                log_activity(user_id, "Account created")
                token = issue_verification_token(user_id)
                configuration_error = email_delivery_configuration_error()
                if configuration_error:
                    release_verification_cooldown(user_id, token)
                    current_app.logger.warning(
                        "Email verification is not configured: %s", configuration_error
                    )
                    flash(
                        "Your account was created, but email verification cannot be sent: "
                        + configuration_error,
                        "error",
                    )
                else:
                    try:
                        send_verification_email(email, name, token)
                    except (OSError, RuntimeError, smtplib.SMTPException):
                        release_verification_cooldown(user_id, token)
                        current_app.logger.exception(
                            "Could not send verification email for new account %s", user_id
                        )
                        flash(
                            "Your account was created, but the verification email could "
                            "not be sent. Check the email server settings and retry.",
                            "error",
                        )
                    else:
                        flash(
                            "Account created. Check your inbox and verify your email "
                            "before signing in. The link expires in one hour.",
                            "success",
                        )
                return redirect(url_for("auth.login"))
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
        elif not is_email_verified(user["id"]):
            flash(
                "Verify your email address before signing in. You can request a new "
                "verification link below.",
                "error",
            )
        else:
            _close_browser_assistance()
            session.clear()
            session["user_id"] = user["id"]
            auth_version = get_db().execute(
                "SELECT version FROM user_auth_versions WHERE user_id = ?",
                (user["id"],),
            ).fetchone()
            session["auth_version"] = auth_version["version"] if auth_version else 0
            session.permanent = True
            log_activity(user["id"], "Signed in")
            return redirect(url_for("main.dashboard"))
    return render_template("auth.html", mode="login")


@bp.route("/resend-verification", methods=("GET", "POST"))
def resend_verification():
    if request.method == "POST":
        configuration_error = email_delivery_configuration_error()
        if configuration_error:
            current_app.logger.warning(
                "Email verification is not configured: %s", configuration_error
            )
            flash("Email verification is unavailable: " + configuration_error, "error")
            return redirect(url_for("auth.login"))

        email = request.form.get("email", "").strip().lower()
        if re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) and not is_disposable_email(email):
            user = get_db().execute(
                "SELECT id, email, full_name FROM users WHERE email = ?", (email,)
            ).fetchone()
            if user:
                token = issue_verification_token(user["id"])
                if token:
                    try:
                        send_verification_email(user["email"], user["full_name"], token)
                    except (OSError, RuntimeError, smtplib.SMTPException):
                        release_verification_cooldown(user["id"], token)
                        current_app.logger.exception(
                            "Could not resend verification email for account %s",
                            user["id"],
                        )
        flash(
            "If this address belongs to an unverified account and email delivery is "
            "working, a message will be sent. Check your spam folder if it does not arrive.",
            "success",
        )
        return redirect(url_for("auth.login"))
    return render_template("resend_verification.html")


@bp.route("/verify-email", methods=("GET", "POST"))
def verify_email():
    token = request.values.get("token", "").strip()
    if request.method == "POST":
        user_id = confirm_verification_token(token)
        if user_id is None:
            flash("That verification link is invalid or expired. Request a new one.", "error")
            return redirect(url_for("auth.resend_verification"))
        _close_browser_assistance()
        session.clear()
        session["user_id"] = user_id
        auth_version = get_db().execute(
            "SELECT version FROM user_auth_versions WHERE user_id = ?",
            (user_id,),
        ).fetchone()
        session["auth_version"] = auth_version["version"] if auth_version else 0
        session.permanent = True
        log_activity(user_id, "Verified email address")
        flash("Email verified. You can now use ApplyX.", "success")
        return redirect(url_for("main.dashboard"))
    return render_template("verify_email.html", token=token, valid=token_is_valid(token))


@bp.route("/forgot-password", methods=("GET", "POST"))
def forgot_password():
    if request.method == "POST":
        configuration_error = email_delivery_configuration_error()
        if configuration_error:
            current_app.logger.warning(
                "Password reset email is not configured: %s", configuration_error
            )
            flash("Password reset is unavailable: " + configuration_error, "error")
            return render_template("forgot_password.html"), 503

        email = request.form.get("email", "").strip().lower()
        if re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) and not is_disposable_email(email):
            user = get_db().execute(
                """SELECT u.id, u.email, u.full_name
                   FROM users u
                   JOIN email_verifications v ON v.user_id = u.id
                   WHERE u.email = ? AND v.verified_at IS NOT NULL""",
                (email,),
            ).fetchone()
            if user:
                token = issue_password_reset_token(user["id"])
                if token:
                    try:
                        send_password_reset_email(user["email"], user["full_name"], token)
                    except (OSError, RuntimeError, smtplib.SMTPException):
                        release_password_reset_cooldown(user["id"], token)
                        current_app.logger.exception(
                            "Could not send password reset email for account %s",
                            user["id"],
                        )
        flash(
            "If a verified account uses that address, a password reset link will be sent. "
            "Check your inbox and spam folder.",
            "success",
        )
        return redirect(url_for("auth.login"))
    return render_template("forgot_password.html")


@bp.route("/reset-password", methods=("GET", "POST"))
def reset_password():
    token = (
        request.form.get("token", "").strip()
        if request.method == "POST"
        else request.args.get("token", "").strip()
    )
    if request.method == "POST":
        password = request.form.get("password", "")
        confirmation = request.form.get("confirm_password", "")
        if len(password) < 10 or len(password) > 1024:
            flash("Use a password between 10 and 1024 characters.", "error")
        elif password != confirmation:
            flash("The passwords do not match.", "error")
        else:
            user_id = confirm_password_reset(token, password)
            if user_id is None:
                flash("That reset link is invalid or expired. Request a new one.", "error")
                return redirect(url_for("auth.forgot_password"))
            session.clear()
            log_activity(user_id, "Changed password using reset link")
            flash("Your password has been updated. Sign in with your new password.", "success")
            return redirect(url_for("auth.login"))
    return render_template(
        "reset_password.html",
        token=token,
        valid=password_reset_token_is_valid(token),
    )


@bp.post("/logout")
def logout():
    user_id = session.get("user_id")
    if user_id:
        _close_browser_assistance()
        log_activity(user_id, "Signed out")
    session.clear()
    return redirect(url_for("auth.login"))
