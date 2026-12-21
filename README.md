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

1. Create a Render PostgreSQL database and set the web service's `DATABASE_URL` to its **internal connection string**. ApplyX uses PostgreSQL when this variable is present; otherwise it uses local SQLite.
2. Set `APPLYX_SECRET_KEY` to a stable, private secret and `APPLYX_HTTPS=true`.
3. If storing uploaded resume files on Render, attach a persistent disk mounted at `/var/data` and set `APPLYX_DATA_DIR=/var/data`. Without this disk, database rows remain durable in PostgreSQL, but uploaded original files will not survive instance replacement. Extracted resume text is stored in the database.
4. Deploy the service with the build and start commands above.

Render's default application filesystem is ephemeral. PostgreSQL persists account/login records, preferences, jobs, matches, applications, and cover letters independently of application restarts. ApplyX does not automatically migrate accounts out of a previous ephemeral SQLite database; users will need to register again unless that database is explicitly migrated. The optional Playwright assistant opens a local desktop browser and is not supported on a headless Render service.

## Job sources and matching preferences

On-demand discovery currently uses public API feeds from **Arbeitnow**, **Remotive**, and **Remote OK**. ApplyX links each listing to its original source and labels the provider. Provider cooldowns are stored in the database; Remotive is refreshed at most once every six hours, staying within its published recommendation of no more than four API requests per day. Providers may be unavailable, change their feeds, or remove listings.

Set specializations, role keywords, preferred location, employment type, and remote-only mode in **Profile → Job preferences**. Preferences are stored with the account and contribute to each user's match ranking; remote-only is also enforced as a jobs-list filter. Matching uses the resume's extracted text and user-selected preferences locally; ApplyX does not send resume contents to external AI providers or job boards. Scores are heuristic guidance, not a hiring prediction. Add another provider only through its permitted API/feed and keep its terms, attribution, and rate limits in place.

## Email verification

New accounts must verify ownership of their email before signing in. ApplyX also rejects addresses whose domains appear in the maintained `disposable-email-domains` blocklist. Verification links are one-time, expire after one hour, and can be resent once per minute. Changing the account email revokes the old verification and requires verifying the new address. Accounts created before this feature must verify via **Resend email verification** on the sign-in page.

**Forgot password** sends a one-time link only to an existing verified account. The link expires after one hour; users choose and confirm a new password on the site. Responses do not reveal whether an email address has an account. Password reset and verification use the same SMTP configuration.

Configure these environment variables for outgoing mail:

- `APPLYX_PUBLIC_URL`: canonical public origin, including `https://` (for example, `https://applyx.example.com`). This is used to build verification links. On Render, ApplyX automatically uses Render's `RENDER_EXTERNAL_URL` when this is unset; set `APPLYX_PUBLIC_URL` to override it or when running elsewhere.
- `SMTP_HOST`, `SMTP_PORT`, `SMTP_FROM`: mail server, port (587 by default), and sender address.
- `SMTP_USERNAME`, `SMTP_PASSWORD`: set both when the mail server requires authentication.
- `SMTP_USE_TLS=true`: use STARTTLS (the default). For implicit TLS, set `SMTP_USE_TLS=false` and `SMTP_USE_SSL=true`.

On Render, add these values to the web service environment and use credentials from your SMTP provider. Keep the password private. Registration remains unverified if email delivery fails; configure mail and use the resend link to retry. The domain blocklist is updated when the `disposable-email-domains` dependency is upgraded; as with any blocklist, newly created or unlisted temporary domains may not be recognized immediately.

### Gmail SMTP

For Gmail or Google Workspace, ApplyX defaults to `SMTP_HOST=smtp.gmail.com`, `SMTP_PORT=587`, and `SMTP_USE_TLS=true`. In Render, set `SMTP_USERNAME` to your Gmail address and `SMTP_PASSWORD` to a Google **App Password** (not your normal account password). `SMTP_FROM` defaults to `SMTP_USERNAME`; set it separately only if using a verified Gmail alias. App Passwords require 2-Step Verification on the Google account; create one in [Google Account security settings](https://myaccount.google.com/apppasswords) and save it directly as a Render secret.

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
