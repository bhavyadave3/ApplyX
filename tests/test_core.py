import io
import json
from pathlib import Path

import pytest
import pymupdf

from automation.application_assistant import _field_value, _is_public_https
from app import create_app
from database import get_db
from services.job_discovery import _records
from services.matching import evaluate, find_skills


@pytest.fixture
def app(tmp_path):
    application = create_app(
        {
            "TESTING": True,
            "WTF_CSRF_ENABLED": False,
            "SECRET_KEY": "test-key-not-for-production",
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
    return client.post(
        "/register",
        data={"full_name": "Taylor Example", "email": email, "password": "a-strong-password"},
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
