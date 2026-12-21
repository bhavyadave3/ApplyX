import html
import json
import re
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser

from database import get_db
from services.matching import extract_min_experience, find_skills, refresh_matches


SOURCES = (
    ("Arbeitnow", "https://www.arbeitnow.com/api/job-board-api", 30 * 60),
    ("Remotive", "https://remotive.com/api/remote-jobs", 6 * 60 * 60),
    ("Remote OK", "https://remoteok.com/api", 60 * 60),
)
SOURCE_NAMES = tuple(source[0] for source in SOURCES)
MAX_RESPONSE_BYTES = 5 * 1024 * 1024


class _TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def plain_text(markup):
    parser = _TextExtractor()
    parser.feed(markup or "")
    return re.sub(r"\s+", " ", html.unescape(" ".join(parser.parts))).strip()[:25_000]


def _category(text):
    text = text.lower()
    if any(term in text for term in (
        "security engineer", "cybersecurity", "cyber security",
        "penetration test", "soc analyst",
    )):
        return "Cybersecurity"
    if any(term in text for term in (
        "machine learning", "artificial intelligence", "data science",
        "data scientist", " llm", "ai/ml",
    )):
        return "AI / ML"
    if any(term in text for term in ("devops", "site reliability", "platform engineer")):
        return "DevOps"
    if any(term in text for term in ("cloud engineer", "cloud architect", "cloud computing")):
        return "Cloud Computing"
    if any(term in text for term in (
        "software development",
        "software engineer", "software developer", "python engineer",
        "backend engineer", "frontend engineer", "backend developer",
        "frontend developer", "full stack developer",
    )):
        return "Software Development"
    return "Other"


def _fetch_json(url):
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "ApplyX local job discovery/1.0", "Accept": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        if response.status != 200:
            raise RuntimeError("Job source returned HTTP " + str(response.status))
        raw = response.read(MAX_RESPONSE_BYTES + 1)
    if len(raw) > MAX_RESPONSE_BYTES:
        raise RuntimeError("Job source response exceeded the 5 MB safety limit.")
    return json.loads(raw.decode("utf-8"))


def _records(source_name, payload):
    if source_name == "Arbeitnow":
        entries = payload.get("data", [])
    elif source_name == "Remote OK":
        entries = payload if isinstance(payload, list) else []
    else:
        entries = payload.get("jobs", [])
    for item in entries:
        title = plain_text(item.get("position") or item.get("title", ""))
        company = plain_text(item.get("company_name") or item.get("company", ""))
        url = item.get("url") or item.get("apply_url")
        if source_name == "Remote OK" and not url:
            identifier = item.get("slug") or item.get("id")
            if identifier:
                url = "https://remoteok.com/remote-jobs/" + str(identifier)
        if not title or not company or not url or not str(url).startswith("https://"):
            continue
        description = plain_text(item.get("description", ""))
        tags = item.get("tags", []) or []
        if isinstance(tags, str):
            tags = [tags]
        skills = sorted(set(find_skills(" ".join(tags) + " " + title + " " + description)))
        location = item.get("location") or item.get("candidate_required_location") or "Not specified"
        if isinstance(location, list):
            location = ", ".join(str(part) for part in location)
        employment = item.get("job_types") or item.get("job_type") or item.get("employment_type") or "Not specified"
        if isinstance(employment, list):
            employment = ", ".join(str(part) for part in employment)
        employment = str(employment).replace("_", " ").title()
        salary = item.get("salary") or ""
        if isinstance(salary, dict):
            salary = " - ".join(str(value) for value in salary.values() if value)
        if not salary and (item.get("salary_min") or item.get("salary_max")):
            salary = " - ".join(
                str(item[key]) for key in ("salary_min", "salary_max") if item.get(key)
            )
        posted = item.get("created_at") or item.get("publication_date") or item.get("date")
        source_id = item.get("slug") or item.get("id") or url
        category_text = " ".join(
            str(value) for value in (item.get("category", ""), tags) if value
        )
        if source_name in {"Remote OK", "Remotive"} and "remote" not in employment.lower():
            employment = "Remote" if employment == "Not Specified" else "Remote · " + employment
        yield {
            "source_key": source_name + ":" + str(source_id),
            "source_name": source_name,
            "title": title[:250],
            "company": company[:250],
            "location": str(location)[:250],
            "salary": str(salary)[:250],
            "experience_min": extract_min_experience(description),
            "employment_type": str(employment)[:100],
            "category": _category(title + " " + category_text + " " + description),
            "description": description,
            "skills_json": json.dumps(skills),
            "application_url": url,
            "posted_at": str(posted)[:80] if posted else None,
        }


def discover_jobs():
    db = get_db()
    stats = {"sources": 0, "new": 0, "updated": 0, "errors": [], "skipped": []}
    for source_name, url, cooldown_seconds in SOURCES:
        sync = db.execute(
            "SELECT last_fetched_at FROM source_syncs WHERE source_name = ?",
            (source_name,),
        ).fetchone()
        if sync:
            last_fetched = datetime.fromisoformat(sync["last_fetched_at"])
            if datetime.now(timezone.utc) - last_fetched < timedelta(seconds=cooldown_seconds):
                stats["skipped"].append(source_name)
                continue
        try:
            payload = _fetch_json(url)
            stats["sources"] += 1
            for record in _records(source_name, payload):
                result = db.execute(
                    """INSERT INTO jobs
                       (source_key, source_name, title, company, location, salary,
                        experience_min, employment_type, category, description,
                        skills_json, application_url, posted_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(source_key) DO NOTHING
                       RETURNING id""",
                    tuple(record[key] for key in (
                        "source_key", "source_name", "title", "company", "location",
                        "salary", "experience_min", "employment_type", "category",
                        "description", "skills_json", "application_url", "posted_at",
                    )),
                )
                inserted_job = result.fetchone()
                if inserted_job:
                    job_id = inserted_job["id"]
                    stats["new"] += 1
                    users = db.execute("SELECT id FROM users").fetchall()
                    for user in users:
                        refresh_matches(user["id"], job_id)
            db.execute(
                """INSERT INTO source_syncs (source_name, last_fetched_at)
                   VALUES (?, ?)
                   ON CONFLICT(source_name) DO UPDATE SET
                     last_fetched_at = excluded.last_fetched_at""",
                (source_name, datetime.now(timezone.utc).isoformat()),
            )
            db.commit()
        except (urllib.error.URLError, TimeoutError, ValueError, RuntimeError) as error:
            db.rollback()
            stats["errors"].append(source_name + ": " + str(error))
    db.commit()
    stats["run_at"] = datetime.now(timezone.utc).isoformat()
    return stats
