from datetime import date

from flask import Blueprint, flash, redirect, render_template, request, session, url_for

from automation.application_assistant import assistance_state
from database import get_db, log_activity
from models.constants import APPLICATION_STATUSES, SPECIALIZATIONS
from services.cover_letters import create_draft
from services.job_discovery import SOURCE_NAMES
from services.matching import preference_alignment
from services.preferences import get_preferences


bp = Blueprint("main", __name__)
STATUSES = APPLICATION_STATUSES
CATEGORIES = SPECIALIZATIONS
EXPERIENCE_FILTERS = {"entry": (0, 2), "mid": (3, 5), "senior": (6, 40)}


@bp.get("/")
def home():
    if session.get("user_id"):
        return redirect(url_for("main.dashboard"))
    return redirect(url_for("auth.login"))


@bp.get("/dashboard")
def dashboard():
    user_id = session["user_id"]
    db = get_db()
    counts = {
        "discovered": db.execute("SELECT COUNT(*) AS count FROM jobs").fetchone()["count"],
        "shortlisted": db.execute(
            "SELECT COUNT(*) AS count FROM applications WHERE user_id = ? AND status IN ('Shortlisted', 'Saved')",
            (user_id,),
        ).fetchone()["count"],
        "applied": db.execute(
            "SELECT COUNT(*) AS count FROM applications WHERE user_id = ? AND status = 'Applied'",
            (user_id,),
        ).fetchone()["count"],
        "interviews": db.execute(
            "SELECT COUNT(*) AS count FROM applications WHERE user_id = ? AND status = 'Interview'",
            (user_id,),
        ).fetchone()["count"],
    }
    average = db.execute(
        "SELECT ROUND(AVG(score)) AS average FROM (SELECT job_id, MAX(score) AS score FROM job_matches WHERE user_id = ? GROUP BY job_id) AS user_scores",
        (user_id,),
    ).fetchone()["average"]
    best_jobs = db.execute(
        """SELECT j.*, MAX(m.score) AS score
           FROM jobs j JOIN job_matches m ON m.job_id = j.id
           WHERE m.user_id = ?
           GROUP BY j.id ORDER BY score DESC, j.posted_at DESC LIMIT 5""",
        (user_id,),
    ).fetchall()
    activity = db.execute(
        "SELECT * FROM activity_logs WHERE user_id = ? ORDER BY created_at DESC LIMIT 6",
        (user_id,),
    ).fetchall()
    status_rows = db.execute(
        "SELECT status, COUNT(*) AS count FROM applications WHERE user_id = ? GROUP BY status",
        (user_id,),
    ).fetchall()
    pipeline_total = sum(row["count"] for row in status_rows)
    return render_template(
        "dashboard.html", counts=counts, average=average or 0, best_jobs=best_jobs,
        activity=activity, status_rows=status_rows, pipeline_total=pipeline_total,
    )


@bp.route("/jobs")
def jobs():
    user_id = session["user_id"]
    filters = {
        name: request.args.get(name, "").strip()
        for name in ("q", "category", "location", "employment", "experience", "source")
    }
    clauses = []
    params = []
    preferences = get_preferences(user_id)
    if filters["q"]:
        clauses.append("(j.title LIKE ? OR j.company LIKE ? OR j.description LIKE ?)")
        search = "%" + filters["q"][:100] + "%"
        params.extend((search, search, search))
    if filters["category"] in CATEGORIES:
        clauses.append("j.category = ?")
        params.append(filters["category"])
    if filters["location"]:
        clauses.append("j.location LIKE ?")
        params.append("%" + filters["location"][:100] + "%")
    if filters["employment"]:
        clauses.append("j.employment_type LIKE ?")
        params.append("%" + filters["employment"][:60] + "%")
    if filters["source"] in SOURCE_NAMES:
        clauses.append("j.source_name = ?")
        params.append(filters["source"])
    if preferences["remote_only"]:
        clauses.append(
            "(j.source_name IN ('Remotive', 'Remote OK') "
            "OR LOWER(j.location || ' ' || j.employment_type) LIKE ?)"
        )
        params.append("%remote%")
    if filters["experience"] in EXPERIENCE_FILTERS:
        low, high = EXPERIENCE_FILTERS[filters["experience"]]
        clauses.append("j.experience_min IS NOT NULL AND j.experience_min BETWEEN ? AND ?")
        params.extend((low, high))
    where = "WHERE " + " AND ".join(clauses) if clauses else ""
    rows = get_db().execute(
        f"""SELECT j.*, MAX(m.score) AS score,
                   COUNT(DISTINCT m.resume_id) AS resume_count,
                   a.status AS application_status
            FROM jobs j
            LEFT JOIN job_matches m ON m.job_id = j.id AND m.user_id = ?
            LEFT JOIN applications a ON a.job_id = j.id AND a.user_id = ?
            {where}
            GROUP BY j.id ORDER BY COALESCE(MAX(m.score), -1) DESC, j.posted_at DESC
            LIMIT 150""",
        [user_id, user_id] + params,
    ).fetchall()
    ranked_rows = []
    for row in rows:
        item = dict(row)
        if item["score"] is None:
            preference_score, _, _ = preference_alignment(item, preferences)
            item["score"] = preference_score
            item["resume_count"] = 0
        ranked_rows.append(item)
    ranked_rows.sort(
        key=lambda item: (
            item["score"] is not None,
            item["score"] if item["score"] is not None else -1,
            item["posted_at"] or "",
        ),
        reverse=True,
    )
    return render_template(
        "jobs.html", jobs=ranked_rows, filters=filters, categories=CATEGORIES,
        sources=SOURCE_NAMES, preferences=preferences,
    )


@bp.post("/jobs/discover")
def discover():
    from services.job_discovery import discover_jobs

    result = discover_jobs()
    if result["new"]:
        log_activity(session["user_id"], "Discovered new jobs", str(result["new"]))
        flash(
            "{} new opportunities added from public job sources.{}".format(
                result["new"],
                " Rate-limited: " + ", ".join(result["skipped"]) + "."
                if result["skipped"] else "",
            ),
            "success",
        )
    elif result["errors"]:
        flash("No new jobs were added. " + " ".join(result["errors"]), "error")
    else:
        message = "Discovery completed. No new opportunities were found."
        if result["skipped"]:
            message += " Provider refresh cooldown: " + ", ".join(result["skipped"]) + "."
        flash(message, "success")
    for error in result["errors"]:
        flash(error, "error")
    return redirect(url_for("main.jobs"))


@bp.get("/jobs/<int:job_id>")
def job_detail(job_id):
    user_id = session["user_id"]
    db = get_db()
    job = db.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if not job:
        return render_template("not_found.html"), 404
    matches = db.execute(
        """SELECT m.*, r.original_name, r.category AS resume_category
           FROM job_matches m JOIN resumes r ON r.id = m.resume_id
           WHERE m.user_id = ? AND m.job_id = ?
           ORDER BY m.score DESC""",
        (user_id, job_id),
    ).fetchall()
    application = db.execute(
        "SELECT * FROM applications WHERE user_id = ? AND job_id = ?", (user_id, job_id)
    ).fetchone()
    letter = db.execute(
        "SELECT * FROM cover_letters WHERE user_id = ? AND job_id = ?", (user_id, job_id)
    ).fetchone()
    token = session.get("automation_token")
    browser_state = assistance_state(token, user_id, job_id) if token else None
    return render_template(
        "job_detail.html", job=job, matches=matches, application=application,
        letter=letter, statuses=STATUSES, browser_state=browser_state,
    )


@bp.post("/jobs/<int:job_id>/shortlist")
def shortlist(job_id):
    db = get_db()
    job = db.execute("SELECT id FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if not job:
        return render_template("not_found.html"), 404
    result = db.execute(
        """INSERT INTO applications (user_id, job_id, status) VALUES (?, ?, 'Shortlisted')
           ON CONFLICT(user_id, job_id) DO NOTHING""",
        (session["user_id"], job_id),
    )
    db.commit()
    if result.rowcount:
        log_activity(session["user_id"], "Shortlisted an opportunity", "Job #" + str(job_id))
        flash("Opportunity added to your shortlist.", "success")
    else:
        flash("This opportunity is already in your tracker.", "success")
    return redirect(url_for("main.job_detail", job_id=job_id))


@bp.post("/jobs/<int:job_id>/application")
def update_application(job_id):
    status = request.form.get("status", "")
    notes = request.form.get("notes", "").strip()[:5000]
    follow_up_at = request.form.get("follow_up_at", "").strip() or None
    applied_at = request.form.get("applied_at", "").strip() or None
    if status not in STATUSES:
        flash("Choose a valid application status.", "error")
        return redirect(url_for("main.job_detail", job_id=job_id))
    for submitted_date in (follow_up_at, applied_at):
        if submitted_date:
            try:
                date.fromisoformat(submitted_date)
            except ValueError:
                flash("Enter a valid application or follow-up date.", "error")
                return redirect(url_for("main.job_detail", job_id=job_id))
    db = get_db()
    if not db.execute("SELECT id FROM jobs WHERE id = ?", (job_id,)).fetchone():
        return render_template("not_found.html"), 404
    db.execute(
        """INSERT INTO applications (user_id, job_id, status, applied_at, notes, follow_up_at)
           VALUES (?, ?, ?, ?, ?, ?)
           ON CONFLICT(user_id, job_id) DO UPDATE SET
             status = excluded.status, applied_at = excluded.applied_at,
             notes = excluded.notes, follow_up_at = excluded.follow_up_at,
             updated_at = CURRENT_TIMESTAMP""",
        (session["user_id"], job_id, status, applied_at, notes, follow_up_at),
    )
    db.commit()
    log_activity(session["user_id"], "Updated application status", status)
    flash("Application tracker updated.", "success")
    return redirect(url_for("main.job_detail", job_id=job_id))


@bp.post("/jobs/<int:job_id>/cover-letter")
def save_cover_letter(job_id):
    user_id = session["user_id"]
    db = get_db()
    job = db.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if not job:
        return render_template("not_found.html"), 404
    user = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    match = db.execute(
        """SELECT * FROM job_matches WHERE user_id = ? AND job_id = ?
           ORDER BY score DESC LIMIT 1""", (user_id, job_id)
    ).fetchone()
    content = request.form.get("content", "").strip()
    if request.form.get("generate") == "1":
        content = create_draft(user, job, match)
    if not content or len(content) > 12000:
        flash("Cover letter must contain between 1 and 12,000 characters.", "error")
        return redirect(url_for("main.job_detail", job_id=job_id))
    db.execute(
        """INSERT INTO cover_letters (user_id, job_id, content) VALUES (?, ?, ?)
           ON CONFLICT(user_id, job_id) DO UPDATE SET content = excluded.content,
             updated_at = CURRENT_TIMESTAMP""",
        (user_id, job_id, content),
    )
    db.commit()
    log_activity(user_id, "Saved a cover letter draft", job["company"])
    flash("Draft saved. Review and personalize it before using.", "success")
    return redirect(url_for("main.job_detail", job_id=job_id) + "#cover-letter")


@bp.get("/applications")
def applications():
    rows = get_db().execute(
        """SELECT a.*, j.title, j.company, j.location, j.category, j.application_url
           FROM applications a JOIN jobs j ON j.id = a.job_id
           WHERE a.user_id = ? ORDER BY COALESCE(a.follow_up_at, a.updated_at) ASC""",
        (session["user_id"],),
    ).fetchall()
    return render_template("applications.html", applications=rows)
