# ApplyX

ApplyX is a local-first job discovery and application preparation workspace built with Flask, SQLite, server-rendered HTML, CSS, and vanilla JavaScript. It discovers real jobs from public APIs on request, compares job criteria with text extracted from your resumes, and helps you keep an application pipeline. It does not submit applications.

## What works

- Session-based registration, login, password hashing, CSRF protection, and profile editing.
- Private PDF/DOCX upload, text extraction, categorization, download, rename, delete, and per-category defaults.
- On-demand job discovery from the Arbeitnow and Remotive public job APIs, duplicate protection, and search/category/location/experience/employment filters.
- Deterministic resume matching with visible matched and missing skills and qualified experience/education checks.
- Editable cover-letter drafts based only on extracted resume skills and the selected job details.
- Application statuses, notes, application dates, and follow-up reminders.
- Optional Playwright-assisted browser opening. It may prefill only profile name, email, and location. It never uploads a resume, answers application questions, or submits. The user must review and submit manually.
- Locally stored activity, match, and pipeline statistics; no seeded or fabricated listings or metrics.

## Requirements

- Python 3.10 or later.
- Chromium for the optional browser assistant.
- Network access only when you explicitly refresh job discovery or open a public application page.

## Run locally

Open PowerShell in this folder:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m playwright install chromium
python -m flask --app app run
```

Open `http://127.0.0.1:5000` and create an account. ApplyX creates its SQLite database, signing key, and private uploads under `instance/` on first run. They are excluded from Git. Keep that folder private and backed up; do not serve it as static content.

To use a persistent, explicit secret instead of the local generated key, set `APPLYX_SECRET_KEY` in the process environment before launch. Set `APPLYX_HTTPS=true` only when serving behind correctly configured HTTPS. Do not expose the Flask development server directly to the internet.

## Job discovery and scheduling

Discovery is on-demand in the Jobs page or with:

```powershell
python -m flask --app app discover-jobs
```

To schedule it on Windows, create a Task Scheduler task that runs this project's `.venv\Scripts\python.exe` with arguments `-m flask --app app discover-jobs` and set **Start in** to this project folder. Use a modest interval (for example, once or twice daily), and comply with the providers' current API terms and rate limits. Discovery sends only requests for public listings; it does not send account, profile, or resume data to those sources. A source outage is reported; existing listings remain available.

The public sources and their terms can change. ApplyX only uses the listed public APIs; it does not scrape login-protected pages, bypass access controls, or evade CAPTCHAs.

## Deploying on Render

For a Render Web Service, use:

- **Build Command:** `pip install -r requirements.txt`
- **Start Command:** `gunicorn app:app --bind 0.0.0.0:$PORT --workers 1`

Set `APPLYX_SECRET_KEY` to a persistent secret in the Render environment. Gunicorn is installed on non-Windows platforms through `requirements.txt`; the Windows environment marker keeps local Windows installs working.

The current SQLite database and uploaded files are stored on the local filesystem. Render's default filesystem is ephemeral, so data may be lost on redeploy or instance replacement. Configure persistent storage or move the database and uploads to durable managed services before relying on a hosted deployment. The optional Playwright assistant opens a local desktop browser and is not supported on a headless Render service.

## Data and matching notes

- SQLite uses foreign keys, parameterized SQL, and indexes. All user-specific resume, match, application, and cover-letter reads are scoped to the authenticated user.
- Uploaded files are restricted to PDF/DOCX and 8 MB, stored under random names outside the static directory, and served only after an ownership check.
- Resume extraction and match scoring run locally. The score is a transparent skills/experience/education heuristic—not a hiring prediction. Missing text is not proof that a qualification is absent.
- Skill identification uses a bounded technology vocabulary, so matches can miss synonyms or domain-specific requirements. Review the original listing and every recommendation.
- Cover-letter text is a starting point, not verified prose from an employer or an AI claim about qualifications. Edit it and confirm every detail before use.

## Browser assistance limitations

Use the assistant only when you choose to open a public job application link. It requires a local desktop session and Chromium. It accepts HTTPS URLs that resolve to public addresses and blocks requests to private/local addresses. It fills recognizable visible email, full-name, and location fields only; custom forms may not be recognized. If the browser cannot be opened, use the direct source link and complete the form manually. This module is intended for a local single-instance app, not a remote hosted service.

## Tests

```powershell
python -m pytest
```

Tests use a temporary SQLite database and do not call the external job APIs.

## Project layout

```text
app.py                       Flask app factory and CLI
config.py                    Local instance paths and secure signing key
database.py                  SQLite schema, connection, and activity helper
models/                      Data-model package
routes/                      Authentication, jobs, resumes, profile, browser routes
services/                    Resume parsing, job discovery, matching, cover letters
automation/                  Explicit Playwright application assistance
templates/                   Server-rendered HTML pages
static/css/                  Responsive ApplyX visual system
static/js/                   Navigation and interaction enhancements
tests/                       Focused application tests
instance/                    Private database, key, and uploaded files (generated)
```

## Before production deployment

This project is designed to run locally. A public deployment needs an HTTPS-capable production WSGI server, request rate limiting, operational monitoring/backups, dependency and file-parser security review, a supported browser lifecycle architecture, and deployment-specific privacy/legal review. The development server and in-memory browser-assist sessions are not a production hosting configuration.
