import io
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
import pymupdf

from automation.application_assistant import _field_value, _is_public_https
from app import create_app
from database import DatabaseConnection, POSTGRES_SCHEMA, SCHEMA, get_db
from services import job_discovery
from services.email_verification import email_delivery_configuration_error
from services.job_discovery import _records
from services.matching import evaluate, find_skills


@pytest.fixture
def app(tmp_path):
    application = create_app(
        {
            "TESTING": True,
            "WTF_CSRF_ENABLED": False,
            "SECRET_KEY": "test-key-not-for-production",
            "PUBLIC_URL": "https://applyx.example.test",
            "MAIL_SUPPRESS_SEND": True,
            "DATABASE": str(tmp_path / "test.sqlite3"),
            "RESUME_UPLOAD_FOLDER": str(tmp_path / "resumes"),
            "DOCUMENT_UPLOAD_FOLDER": str(tmp_path / "documents"),
        }
    )
    Path(application.config["RESUME_UPLOAD_FOLDER"]).mkdir(parents=True, exist_ok=True)
    Path(application.config["DOCUMENT_UPLOAD_FOLDER"]).mkdir(parents=True, exist_ok=True)
    return application


@pytest.fixture
def client(app):
    return app.test_client()


def create_user(client, email="person@example.com"):
    response = client.post(
        "/register",
        data={"full_name": "Taylor Example", "email": email, "password": "a-strong-password"},
        follow_redirects=True,
    )
    outbox = client.application.extensions.get("email_outbox", [])
    if not outbox:
        return response
    verify_url = outbox.pop()["url"]
    parsed_url = urlsplit(verify_url)
    token = parse_qs(parsed_url.query)["token"][0]
    return client.post(
        parsed_url.path,
        data={"token": token},
        follow_redirects=True,
    )


def add_job(app, source_key="source:one", experience_min=2):
    with app.app_context():
        db = get_db()
        cursor = db.execute(
            """INSERT INTO jobs
               (source_key, source_name, title, company, location, experience_min,
                employment_type, category, description, skills_json, application_url)
               VALUES (?, 'Test source', 'Python Engineer', 'Example Co', 'Remote', ?,
                       'Full-time', 'Software Development',
                       'Build APIs using Python, SQL, and Docker. 2 years experience.',
                       ?, 'https://jobs.example.com/role')""",
            (source_key, experience_min, json.dumps(["python", "sql", "docker"])),
        )
        db.commit()
        return cursor.lastrowid


def test_registration_hashes_password_and_protects_dashboard(client, app):
    response = create_user(client)
    assert response.status_code == 200
    assert b"Find your next move" in response.data or b"A clearer path forward" in response.data
    with app.app_context():
        user = get_db().execute(
            "SELECT password_hash FROM users WHERE email = ?", ("person@example.com",)
        ).fetchone()
        assert user["password_hash"] != "a-strong-password"
        assert user["password_hash"].startswith("scrypt:")


def test_registration_blocks_disposable_domains(client, app):
    response = client.post(
        "/register",
        data={
            "full_name": "Taylor Example",
            "email": "taylor@mailinator.com",
            "password": "a-strong-password",
        },
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert b"Temporary email addresses are not accepted" in response.data
    with app.app_context():
        assert get_db().execute("SELECT COUNT(*) AS count FROM users").fetchone()["count"] == 0
    assert not client.application.extensions.get("email_outbox")


def test_email_must_be_confirmed_before_sign_in(client, app):
    response = client.post(
        "/register",
        data={
            "full_name": "Taylor Example",
            "email": "verify@example.com",
            "password": "a-strong-password",
        },
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert b"verify your email before signing in" in response.data
    with client.session_transaction() as browser_session:
        assert "user_id" not in browser_session

    verify_url = client.application.extensions["email_outbox"][0]["url"]
    parsed_url = urlsplit(verify_url)
    token = parse_qs(parsed_url.query)["token"][0]
    with app.app_context():
        verification = get_db().execute(
            """SELECT ev.token_hash, ev.verified_at
               FROM email_verifications ev JOIN users u ON u.id = ev.user_id
               WHERE u.email = ?""",
            ("verify@example.com",),
        ).fetchone()
        assert verification["token_hash"] != token
        assert verification["verified_at"] is None

    confirmation_page = client.get(verify_url)
    assert b"Confirm your address" in confirmation_page.data
    with app.app_context():
        assert get_db().execute(
            "SELECT verified_at FROM email_verifications"
        ).fetchone()["verified_at"] is None

    confirmed = client.post(
        parsed_url.path,
        data={"token": token},
        follow_redirects=True,
    )
    assert confirmed.status_code == 200
    assert b"Email verified" in confirmed.data
    with app.app_context():
        verification = get_db().execute(
            "SELECT token_hash, verified_at FROM email_verifications"
        ).fetchone()
        assert verification["verified_at"]
        assert verification["token_hash"] == ""

    replay = client.post(parsed_url.path, data={"token": token})
    assert replay.status_code == 302
    assert replay.headers["Location"].endswith("/resend-verification")


def test_resending_verification_does_not_disclose_account_existence(client):
    existing = client.post(
        "/resend-verification",
        data={"email": "nobody@example.com"},
        follow_redirects=True,
    )
    assert existing.status_code == 200
    assert b"If this address belongs to an unverified account" in existing.data


def test_gmail_requires_app_password_for_smtp_delivery(app):
    app.config.update(
        MAIL_SUPPRESS_SEND=False,
        PUBLIC_URL="https://applyx.example.com",
        SMTP_HOST="smtp.gmail.com",
        SMTP_PORT=587,
        SMTP_FROM="sender@example.com",
        SMTP_USERNAME="sender@example.com",
        SMTP_PASSWORD="",
    )
    with app.app_context():
        assert "Google App Password" in email_delivery_configuration_error()
        app.config["SMTP_PASSWORD"] = "test-app-password"
        assert email_delivery_configuration_error() is None


def test_password_reset_uses_one_time_email_link_and_confirmation(client, app):
    create_user(client)
    other_session = app.test_client()
    signed_in_elsewhere = other_session.post(
        "/login",
        data={"email": "person@example.com", "password": "a-strong-password"},
        follow_redirects=True,
    )
    assert b"A clearer path forward" in signed_in_elsewhere.data

    requested = client.post(
        "/forgot-password",
        data={"email": "person@example.com"},
        follow_redirects=True,
    )
    assert requested.status_code == 200
    assert b"If a verified account uses that address" in requested.data
    reset_email = client.application.extensions["email_outbox"][-1]
    assert reset_email["subject"] == "Reset your ApplyX password"
    parsed_url = urlsplit(reset_email["url"])
    token = parse_qs(parsed_url.query)["token"][0]

    with app.app_context():
        reset_row = get_db().execute(
            """SELECT t.token_hash, t.expires_at
               FROM password_reset_tokens t JOIN users u ON u.id = t.user_id
               WHERE u.email = ?""",
            ("person@example.com",),
        ).fetchone()
        assert reset_row["token_hash"] != token
        assert reset_row["expires_at"]

    reset_page = client.get(reset_email["url"])
    assert reset_page.status_code == 200
    assert b"Confirm new password" in reset_page.data
    assert reset_page.headers["Cache-Control"] == "no-store"
    assert reset_page.headers["Referrer-Policy"] == "no-referrer"

    short_password = client.post(
        parsed_url.path,
        data={
            "token": token,
            "password": "short",
            "confirm_password": "short",
        },
        follow_redirects=True,
    )
    assert b"Use a password between 10 and 1024 characters" in short_password.data

    mismatch = client.post(
        parsed_url.path,
        data={
            "token": token,
            "password": "a-new-strong-password",
            "confirm_password": "a-different-password",
        },
        follow_redirects=True,
    )
    assert b"The passwords do not match" in mismatch.data

    changed = client.post(
        parsed_url.path,
        data={
            "token": token,
            "password": "a-new-strong-password",
            "confirm_password": "a-new-strong-password",
        },
        follow_redirects=True,
    )
    assert changed.status_code == 200
    assert b"Your password has been updated" in changed.data
    with app.app_context():
        assert get_db().execute(
            "SELECT token_hash FROM password_reset_tokens"
        ).fetchone()["token_hash"] == ""
    stale_session = other_session.get("/dashboard")
    assert stale_session.status_code == 302
    assert stale_session.headers["Location"].endswith("/login")

    old_password = client.post(
        "/login",
        data={"email": "person@example.com", "password": "a-strong-password"},
    )
    assert b"Email or password is incorrect" in old_password.data
    new_password = client.post(
        "/login",
        data={"email": "person@example.com", "password": "a-new-strong-password"},
        follow_redirects=True,
    )
    assert new_password.status_code == 200
    assert b"A clearer path forward" in new_password.data

    replay = client.post(
        parsed_url.path,
        data={
            "token": token,
            "password": "another-new-password",
            "confirm_password": "another-new-password",
        },
    )
    assert replay.status_code == 302
    assert replay.headers["Location"].endswith("/forgot-password")


def test_password_reset_response_does_not_disclose_unknown_addresses(client, app):
    create_user(client)
    known = client.post(
        "/forgot-password",
        data={"email": "person@example.com"},
        follow_redirects=True,
    )
    outbox_count = len(client.application.extensions["email_outbox"])
    unknown = client.post(
        "/forgot-password",
        data={"email": "nobody@example.com"},
        follow_redirects=True,
    )
    generic_message = b"If a verified account uses that address"
    assert generic_message in known.data
    assert generic_message in unknown.data
    assert len(client.application.extensions["email_outbox"]) == outbox_count


def test_missing_smtp_is_reported_and_retry_does_not_wait(client, app):
    app.config["MAIL_SUPPRESS_SEND"] = False
    app.config["SMTP_HOST"] = ""
    response = client.post(
        "/register",
        data={
            "full_name": "Taylor Example",
            "email": "retry@example.com",
            "password": "a-strong-password",
        },
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert b"Set SMTP_HOST in the service environment" in response.data
    assert not client.application.extensions.get("email_outbox")

    retry = client.post(
        "/resend-verification",
        data={"email": "retry@example.com"},
        follow_redirects=True,
    )
    assert b"Set SMTP_HOST in the service environment" in retry.data

    with app.app_context():
        last_sent_at = get_db().execute(
            """SELECT ev.last_sent_at
               FROM email_verifications ev JOIN users u ON u.id = ev.user_id
               WHERE u.email = ?""",
            ("retry@example.com",),
        ).fetchone()["last_sent_at"]
        assert last_sent_at == ""

    app.config["MAIL_SUPPRESS_SEND"] = True
    delivered = client.post(
        "/resend-verification",
        data={"email": "retry@example.com"},
        follow_redirects=True,
    )
    assert delivered.status_code == 200
    assert client.application.extensions["email_outbox"]


def test_email_change_rejects_disposable_and_requires_new_verification(client, app):
    create_user(client)
    with client.session_transaction() as browser_session:
        user_id = browser_session["user_id"]

    rejected = client.post(
        "/profile/",
        data={
            "form_type": "profile",
            "full_name": "Taylor Example",
            "email": "temporary@mailinator.com",
            "location": "",
            "headline": "",
        },
        follow_redirects=True,
    )
    assert b"Temporary email addresses are not accepted" in rejected.data
    with app.app_context():
        user = get_db().execute(
            "SELECT email FROM users WHERE id = ?", (user_id,)
        ).fetchone()
        assert user["email"] == "person@example.com"
        assert get_db().execute(
            "SELECT verified_at FROM email_verifications WHERE user_id = ?",
            (user_id,),
        ).fetchone()["verified_at"]

    changed = client.post(
        "/profile/",
        data={
            "form_type": "profile",
            "full_name": "Taylor Example",
            "email": "new-address@example.com",
            "location": "",
            "headline": "",
        },
        follow_redirects=True,
    )
    assert changed.status_code == 200
    assert b"Verify the new address before signing in" in changed.data
    with client.session_transaction() as browser_session:
        assert "user_id" not in browser_session
    with app.app_context():
        verification = get_db().execute(
            "SELECT verified_at FROM email_verifications WHERE user_id = ?",
            (user_id,),
        ).fetchone()
        assert verification["verified_at"] is None
    assert client.application.extensions["email_outbox"]


def test_resume_matches_are_user_scoped_and_explainable(client, app):
    create_user(client)
    job_id = add_job(app)
    with client.session_transaction() as browser_session:
        user_id = browser_session["user_id"]
    with app.app_context():
        db = get_db()
        db.execute(
            """INSERT INTO resumes
               (user_id, original_name, stored_name, category, extracted_text)
               VALUES (?, 'backend.pdf', 'private.pdf', 'Software Development',
                       'Python and SQL developer with 3 years experience and a degree.')""",
            (user_id,),
        )
        resume_id = db.execute("SELECT id FROM resumes").fetchone()["id"]
        db.commit()
        from services.matching import refresh_matches
        refresh_matches(user_id, job_id)

    detail = client.get("/jobs/" + str(job_id))
    assert detail.status_code == 200
    assert b"python" in detail.data
    assert b"docker" in detail.data
    assert b"Recommended" in detail.data

    other_client = app.test_client()
    create_user(other_client, "other@example.com")
    unauthorized_download = other_client.get("/resumes/" + str(resume_id) + "/download")
    assert unauthorized_download.status_code == 404


def test_tracker_updates_only_selected_application(client, app):
    create_user(client)
    job_id = add_job(app)
    response = client.post(
        "/jobs/" + str(job_id) + "/application",
        data={
            "status": "Interview",
            "applied_at": "2026-12-01",
            "follow_up_at": "2026-12-22",
            "notes": "Technical conversation scheduled.",
        },
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert b"Application tracker updated" in response.data
    with app.app_context():
        application = get_db().execute(
            "SELECT * FROM applications WHERE job_id = ?", (job_id,)
        ).fetchone()
        assert application["status"] == "Interview"
        assert application["follow_up_at"] == "2026-12-22"


def test_matching_separates_present_and_unverified_skills():
    job = {
        "skills_json": json.dumps(["python", "docker"]),
        "description": "Require 3 years experience and a degree.",
        "experience_min": 3,
    }
    score, matched, missing, experience, education, explanation = evaluate(
        "Python developer with 4 years experience and a bachelor's degree.", job
    )
    assert matched == ["python"]
    assert missing == ["docker"]
    assert experience is True
    assert education is True
    assert 0 < score < 100
    assert "docker" not in explanation
    assert find_skills("Python, Docker, and SQL") == ["docker", "python", "sql"]


def test_job_source_normalization_strips_html_and_rejects_non_https():
    records = list(
        _records(
            "Arbeitnow",
            {
                "data": [
                    {
                        "slug": "one",
                        "title": "Python Engineer",
                        "company_name": "Example",
                        "url": "https://jobs.example.com/one",
                        "description": "<p>Use Python &amp; SQL.</p>",
                        "tags": ["python"],
                    },
                    {
                        "slug": "two",
                        "title": "Unsafe link",
                        "company_name": "Example",
                        "url": "http://jobs.example.com/two",
                        "description": "Description",
                    },
                ]
            },
        )
    )
    assert len(records) == 1
    assert records[0]["description"] == "Use Python & SQL."
    assert records[0]["skills_json"] == '["python", "sql"]'


def test_unauthenticated_user_is_redirected(client):
    response = client.get("/applications")
    assert response.status_code == 302
    assert "/login" in response.headers["Location"]


def test_resume_upload_extracts_text_and_keeps_file_download_private(client, app):
    create_user(client)
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), "Python developer with SQL and Docker experience.")
    content = document.tobytes()
    document.close()

    response = client.post(
        "/resumes/upload",
        data={"category": "Software Development", "resume": (io.BytesIO(content), "engineer.pdf")},
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert b"Resume uploaded and analyzed" in response.data
    with app.app_context():
        resume = get_db().execute("SELECT * FROM resumes").fetchone()
        assert "Python developer" in resume["extracted_text"]
        resume_id = resume["id"]
    assert client.get("/resumes/" + str(resume_id) + "/download").status_code == 200


def test_experience_filter_does_not_treat_unknown_as_entry_level(client, app):
    create_user(client)
    add_job(app, "source:known", experience_min=2)
    add_job(app, "source:unknown", experience_min=None)

    response = client.get("/jobs?experience=entry")
    assert response.status_code == 200
    assert b"Python Engineer" in response.data
    with app.app_context():
        ids = get_db().execute(
            "SELECT id, experience_min FROM jobs ORDER BY id"
        ).fetchall()
        assert ids[0]["experience_min"] == 2
        assert ids[1]["experience_min"] is None
    assert ('href="/jobs/' + str(ids[0]["id"]) + '"').encode() in response.data
    assert ('href="/jobs/' + str(ids[1]["id"]) + '"').encode() not in response.data


def test_cover_letter_draft_can_be_reviewed_and_edited(client, app):
    create_user(client)
    job_id = add_job(app)
    response = client.post(
        "/jobs/" + str(job_id) + "/cover-letter",
        data={"generate": "1"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert b"Taylor Example" in response.data
    with app.app_context():
        letter = get_db().execute(
            "SELECT content FROM cover_letters WHERE job_id = ?", (job_id,)
        ).fetchone()
        assert "does not add unverified" in letter["content"]

    edited = "I have reviewed this draft and confirm my qualifications."
    client.post(
        "/jobs/" + str(job_id) + "/cover-letter",
        data={"content": edited},
        follow_redirects=True,
    )
    with app.app_context():
        letter = get_db().execute(
            "SELECT content FROM cover_letters WHERE job_id = ?", (job_id,)
        ).fetchone()
        assert letter["content"] == edited


def test_shortlisting_does_not_reset_an_existing_application(client, app):
    create_user(client)
    job_id = add_job(app)
    client.post(
        "/jobs/" + str(job_id) + "/application",
        data={"status": "Interview", "notes": "Already in progress"},
    )
    response = client.post(
        "/jobs/" + str(job_id) + "/shortlist",
        follow_redirects=True,
    )
    assert b"already in your tracker" in response.data
    with app.app_context():
        application = get_db().execute(
            "SELECT status, notes FROM applications WHERE job_id = ?", (job_id,)
        ).fetchone()
        assert application["status"] == "Interview"
        assert application["notes"] == "Already in progress"


def test_csrf_is_required_for_state_changes(tmp_path):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-key-not-for-production",
            "DATABASE": str(tmp_path / "csrf.sqlite3"),
        }
    )
    client = app.test_client()
    response = client.post(
        "/register",
        data={"full_name": "Taylor", "email": "taylor@example.com", "password": "a-strong-password"},
    )
    assert response.status_code == 400


def test_browser_assistance_rejects_non_https_and_local_targets():
    assert not _is_public_https("http://jobs.example.com/apply")
    assert not _is_public_https("https://127.0.0.1:5000/apply")
    assert not _is_public_https("https://localhost/apply")


def test_browser_assistant_only_maps_approved_contact_fields():
    class Field:
        def __init__(self, kind, name, label):
            self.attributes = {"type": kind, "name": name}
            self.label = label

        def get_attribute(self, name):
            return self.attributes.get(name)

        def is_visible(self):
            return True

        def is_enabled(self):
            return True

        def evaluate(self, _expression):
            return self.label

    profile = {
        "email": "taylor@example.com",
        "full_name": "Taylor Example",
        "location": "Toronto",
    }
    assert _field_value(Field("email", "email", "Email address"), profile) == "taylor@example.com"
    assert _field_value(Field("text", "full_name", "Full name"), profile) == "Taylor Example"
    assert _field_value(Field("text", "first_name", "First name"), profile) is None
    assert _field_value(Field("text", "answer", "Why are you interested?"), profile) is None
    assert _field_value(Field("password", "password", "Password"), profile) is None


def test_postgres_schema_and_parameter_conversion_are_portable():
    assert "AUTOINCREMENT" not in POSTGRES_SCHEMA
    assert "PRAGMA foreign_keys" not in POSTGRES_SCHEMA
    assert "COLLATE NOCASE" not in POSTGRES_SCHEMA
    assert "user_id BIGINT NOT NULL REFERENCES users(id)" in POSTGRES_SCHEMA
    assert "user_id BIGINT PRIMARY KEY REFERENCES users(id)" in POSTGRES_SCHEMA
    assert "CREATE TABLE IF NOT EXISTS password_reset_tokens" in POSTGRES_SCHEMA
    assert "CREATE TABLE IF NOT EXISTS user_auth_versions" in POSTGRES_SCHEMA
    query = "SELECT '?' AS literal FROM jobs WHERE title = ? AND company = ?"
    assert DatabaseConnection._postgres_placeholders(query) == (
        "SELECT '?' AS literal FROM jobs WHERE title = %s AND company = %s"
    )
    assert DatabaseConnection._postgres_placeholders(
        "UPDATE applications SET updated_at = CURRENT_TIMESTAMP"
    ) == "UPDATE applications SET updated_at = CURRENT_TIMESTAMP::text"
    assert "CREATE TABLE IF NOT EXISTS job_preferences" in SCHEMA


def test_login_survives_app_restart_with_the_same_database(tmp_path):
    database_path = str(tmp_path / "persistent.sqlite3")
    config = {
        "TESTING": True,
        "WTF_CSRF_ENABLED": False,
        "SECRET_KEY": "stable-test-secret",
        "PUBLIC_URL": "https://applyx.example.test",
        "MAIL_SUPPRESS_SEND": True,
        "DATABASE": database_path,
    }
    first_client = create_app(config).test_client()
    create_user(first_client, "persistent@example.com")

    restarted_client = create_app(config).test_client()
    response = restarted_client.post(
        "/login",
        data={"email": "persistent@example.com", "password": "a-strong-password"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert b"A clearer path forward" in response.data


def test_configured_data_directory_keeps_sqlite_and_uploads_together(tmp_path):
    data_directory = tmp_path / "persistent-data"
    application = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "stable-test-secret",
            "DATA_DIR": str(data_directory),
        }
    )
    assert application.config["DATABASE"] == str(data_directory / "applyx.sqlite3")
    assert application.config["RESUME_UPLOAD_FOLDER"] == str(
        data_directory / "uploads" / "resumes"
    )
    assert Path(application.config["RESUME_UPLOAD_FOLDER"]).is_dir()


def test_render_public_url_is_used_when_no_override_is_configured(tmp_path, monkeypatch):
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://applyx.onrender.com")
    application = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "stable-test-secret",
            "PUBLIC_URL": "",
            "DATA_DIR": str(tmp_path / "render-data"),
        }
    )
    assert application.config["PUBLIC_URL"] == "https://applyx.onrender.com"


def test_saved_preferences_change_personalized_rankings(client, app):
    create_user(client)
    job_id = add_job(app, experience_min=2)
    with client.session_transaction() as browser_session:
        user_id = browser_session["user_id"]
    with app.app_context():
        db = get_db()
        db.execute(
            """INSERT INTO resumes
               (user_id, original_name, stored_name, category, extracted_text)
               VALUES (?, 'developer.pdf', 'developer.pdf', 'Software Development',
                       'Python and SQL developer with 2 years experience.')""",
            (user_id,),
        )
        db.commit()
        from services.matching import refresh_matches
        refresh_matches(user_id, job_id)
        original = db.execute(
            "SELECT score FROM job_matches WHERE user_id = ? AND job_id = ?",
            (user_id, job_id),
        ).fetchone()["score"]

    response = client.post(
        "/profile/",
        data={
            "form_type": "preferences",
            "categories": ["Software Development"],
            "keywords": "Python, backend",
            "preferred_location": "Remote",
            "employment_type": "Full-time",
            "remote_only": "1",
        },
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert b"Job preferences saved" in response.data
    with app.app_context():
        row = get_db().execute(
            """SELECT p.categories_json, p.keywords_json, p.preferred_location,
                      p.employment_type, p.remote_only, m.score, m.explanation
               FROM job_preferences p JOIN job_matches m ON m.user_id = p.user_id
               WHERE p.user_id = ? AND m.job_id = ?""",
            (user_id, job_id),
        ).fetchone()
        assert json.loads(row["categories_json"]) == ["Software Development"]
        assert json.loads(row["keywords_json"]) == ["Python", "backend"]
        assert row["remote_only"] == 1
        assert row["score"] > original
        assert "preference alignment" in row["explanation"]
        user = get_db().execute(
            "SELECT full_name, email FROM users WHERE id = ?", (user_id,)
        ).fetchone()
        assert user["full_name"] == "Taylor Example"
        assert user["email"] == "person@example.com"

    profile_response = client.post(
        "/profile/",
        data={
            "form_type": "profile",
            "full_name": "Taylor Updated",
            "email": "person@example.com",
            "location": "Toronto",
            "headline": "Software developer",
        },
        follow_redirects=True,
    )
    assert profile_response.status_code == 200
    with app.app_context():
        saved = get_db().execute(
            """SELECT u.full_name, p.categories_json
               FROM users u JOIN job_preferences p ON p.user_id = u.id
               WHERE u.id = ?""",
            (user_id,),
        ).fetchone()
        assert saved["full_name"] == "Taylor Updated"
        assert json.loads(saved["categories_json"]) == ["Software Development"]

    listings = client.get("/jobs")
    assert b"Python Engineer" in listings.data


def test_preferences_rank_jobs_without_a_resume(client, app):
    create_user(client)
    with client.session_transaction() as browser_session:
        user_id = browser_session["user_id"]
    preferred = add_job(app, "source:preferred", experience_min=2)
    with app.app_context():
        db = get_db()
        db.execute(
            """INSERT INTO jobs
               (source_key, source_name, title, company, location, employment_type,
                category, description, skills_json, application_url)
               VALUES ('source:other', 'Test source', 'Designer', 'Other Co',
                       'Office', 'Contract', 'Other', 'Design work', '[]',
                       'https://jobs.example.com/other')"""
        )
        db.execute(
            """INSERT INTO jobs
               (source_key, source_name, title, company, location, employment_type,
                category, description, skills_json, application_url)
               VALUES ('remotive:remote', 'Remotive', 'Python Engineer', 'Remote Co',
                       'Canada', 'Remote full-time', 'Software Development',
                       'Python backend role', '["python"]',
                       'https://remotive.com/remote-jobs/python-engineer')"""
        )
        db.commit()
        other = db.execute(
            "SELECT id FROM jobs WHERE source_key = 'source:other'"
        ).fetchone()["id"]

    client.post(
        "/profile/",
        data={
            "form_type": "preferences",
            "categories": ["Software Development"],
            "keywords": "Python",
            "preferred_location": "Remote",
            "remote_only": "1",
        },
    )
    response = client.get("/jobs")
    assert response.status_code == 200
    assert ('href="/jobs/' + str(preferred) + '"').encode() in response.data
    assert ('href="/jobs/' + str(other) + '"').encode() not in response.data
    assert b"preference fit" in response.data
    with app.app_context():
        user = get_db().execute(
            "SELECT full_name FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
        assert user["full_name"] == "Taylor Example"
    with app.app_context():
        remotive = get_db().execute(
            "SELECT id FROM jobs WHERE source_key = 'remotive:remote'"
        ).fetchone()["id"]
    assert ('href="/jobs/' + str(remotive) + '"').encode() in response.data


def test_remote_ok_records_normalize_and_keep_source_link():
    records = list(
        _records(
            "Remote OK",
            [
                {"legal": "Link to Remote OK as the source."},
                {
                    "id": "12345",
                    "position": "Remote Python Engineer",
                    "company": "Example Remote",
                    "url": "https://remoteok.com/remote-jobs/12345-python-engineer",
                    "tags": ["python", "backend"],
                    "description": "<p>Use Python and PostgreSQL.</p>",
                    "date": "2026-12-20T08:00:00+00:00",
                },
            ],
        )
    )
    assert len(records) == 1
    assert records[0]["source_key"] == "Remote OK:12345"
    assert records[0]["application_url"] == (
        "https://remoteok.com/remote-jobs/12345-python-engineer"
    )
    assert records[0]["employment_type"] == "Remote"
    assert records[0]["category"] == "Software Development"


def test_discovery_uses_three_sources_and_persists_provider_cooldowns(app, monkeypatch):
    responses = {
        "https://www.arbeitnow.com/api/job-board-api": {
            "data": [{
                "slug": "arbeit-one", "title": "Python Engineer",
                "company_name": "Arbeit Co", "url": "https://arbeit.example/jobs/1",
                "description": "Python backend role", "tags": ["python"],
            }]
        },
        "https://remotive.com/api/remote-jobs": {
            "jobs": [{
                "id": "remotive-one", "title": "Python Developer",
                "company_name": "Remotive Co",
                "url": "https://remotive.com/remote-jobs/python-developer",
                "description": "Python backend role", "tags": ["python"],
                "job_type": "full_time",
            }]
        },
        "https://remoteok.com/api": [{
            "id": "remote-one", "position": "Python Engineer",
            "company": "Remote Co", "tags": ["python"],
            "description": "Python backend role", "date": "2026-12-20",
        }],
    }
    calls = []

    def fake_fetch(url):
        calls.append(url)
        return responses[url]

    monkeypatch.setattr(job_discovery, "_fetch_json", fake_fetch)
    with app.app_context():
        result = job_discovery.discover_jobs()
        assert result["sources"] == 3
        assert result["new"] == 3
        assert not result["errors"]
        assert len(get_db().execute("SELECT id FROM jobs").fetchall()) == 3
        sync_rows = get_db().execute(
            "SELECT source_name FROM source_syncs ORDER BY source_name"
        ).fetchall()
        assert [row["source_name"] for row in sync_rows] == [
            "Arbeitnow", "Remote OK", "Remotive"
        ]

        calls.clear()
        second_result = job_discovery.discover_jobs()
        assert second_result["sources"] == 0
        assert second_result["skipped"] == ["Arbeitnow", "Remotive", "Remote OK"]
        assert calls == []
