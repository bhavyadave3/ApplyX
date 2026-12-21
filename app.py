import click
import json
from flask import Flask, flash, g, redirect, render_template, request, session, url_for
from flask_wtf.csrf import CSRFProtect

from config import Config, configure_instance
from database import close_db, get_db, init_db


csrf = CSRFProtect()


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)
    configure_instance(app)
    csrf.init_app(app)

    from routes.auth import bp as auth_bp
    from routes.automation import bp as automation_bp
    from routes.main import bp as main_bp
    from routes.profile import bp as profile_bp
    from routes.resumes import bp as resumes_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(main_bp)
    app.register_blueprint(profile_bp)
    app.register_blueprint(resumes_bp)
    app.register_blueprint(automation_bp)
    app.teardown_appcontext(close_db)

    @app.before_request
    def require_login():
        public_endpoints = {
            "auth.login",
            "auth.register",
            "auth.resend_verification",
            "auth.verify_email",
            "auth.forgot_password",
            "auth.reset_password",
            "static",
        }
        if request.endpoint not in public_endpoints and not session.get("user_id"):
            return redirect(url_for("auth.login"))
        if session.get("user_id"):
            user = get_db().execute(
                """SELECT u.id, u.email, u.full_name, v.verified_at,
                          COALESCE(av.version, 0) AS auth_version
                   FROM users u
                   LEFT JOIN email_verifications v ON v.user_id = u.id
                   LEFT JOIN user_auth_versions av ON av.user_id = u.id
                   WHERE u.id = ?""",
                (session["user_id"],),
            ).fetchone()
            if user is None:
                session.clear()
                return redirect(url_for("auth.login"))
            if session.get("auth_version", 0) != user["auth_version"]:
                session.clear()
                if request.endpoint not in public_endpoints:
                    flash("Your session has expired. Sign in again.", "error")
                    return redirect(url_for("auth.login"))
            if not user["verified_at"]:
                session.clear()
                if request.endpoint not in public_endpoints:
                    flash("Verify your email address before continuing.", "error")
                    return redirect(url_for("auth.login"))
            else:
                g.current_user = user

    @app.after_request
    def protect_token_pages(response):
        if request.endpoint in {"auth.verify_email", "auth.reset_password"}:
            response.headers["Cache-Control"] = "no-store"
            response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.context_processor
    def inject_user():
        return {"current_user": getattr(g, "current_user", None)}

    @app.template_filter("from_json")
    def from_json(value):
        return json.loads(value or "[]")

    @app.errorhandler(413)
    def file_too_large(_error):
        flash("That file exceeds the 8 MB upload limit.", "error")
        return redirect(url_for("resumes.index"))

    @app.errorhandler(404)
    def not_found(_error):
        return render_template("not_found.html"), 404

    with app.app_context():
        init_db()

    @app.cli.command("discover-jobs")
    def discover_jobs_command():
        """Fetch new jobs from configured public job-board APIs."""
        from services.job_discovery import discover_jobs

        result = discover_jobs()
        click.echo(
            "Sources reached: {sources}; new jobs: {new}".format(
                sources=result["sources"], new=result["new"]
            )
        )
        for error in result["errors"]:
            click.echo("Source warning: " + error, err=True)

    @app.cli.command("init-db")
    def init_db_command():
        """Create the local SQLite schema."""
        with app.app_context():
            init_db()
        click.echo("ApplyX database initialized.")

    return app


app = create_app()


if __name__ == "__main__":
    app.run(debug=False)
