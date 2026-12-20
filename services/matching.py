import json
import re

from database import get_db


SKILLS = (
    "python", "java", "javascript", "typescript", "go", "rust", "c++", "c#",
    "flask", "django", "fastapi", "react", "node.js", "sql", "postgresql",
    "sqlite", "mysql", "mongodb", "redis", "aws", "azure", "gcp", "docker",
    "kubernetes", "terraform", "linux", "git", "ci/cd", "jenkins", "github actions",
    "machine learning", "deep learning", "pytorch", "tensorflow", "scikit-learn",
    "data analysis", "pandas", "numpy", "nlp", "computer vision", "cybersecurity",
    "penetration testing", "siem", "splunk", "incident response", "network security",
    "devops", "apis", "rest", "graphql", "html", "css", "agile", "testing",
    "unit testing", "system design",
)

EDUCATION_TERMS = ("bachelor", "master", "phd", "doctorate", "degree", "diploma")


def find_skills(text):
    normalized = text.lower()
    found = []
    for skill in SKILLS:
        if re.search(r"(?<![a-z0-9])" + re.escape(skill) + r"(?![a-z0-9])", normalized):
            found.append(skill)
    return sorted(found)


def extract_min_experience(text):
    patterns = (
        r"(\d{1,2})\s*\+?\s*(?:to|-)\s*\d{1,2}\s+years?",
        r"(\d{1,2})\s*\+?\s+years?\s+(?:of\s+)?experience",
        r"minimum\s+of\s+(\d{1,2})\s+years?",
    )
    for pattern in patterns:
        match = re.search(pattern, text.lower())
        if match:
            return min(int(match.group(1)), 40)
    return None


def evaluate(resume_text, job):
    resume_skills = set(find_skills(resume_text))
    job_skills = set(json.loads(job["skills_json"] or "[]"))
    if not job_skills:
        job_skills = set(find_skills(job["description"] + " " + job["title"]))
    matched = sorted(resume_skills & job_skills)
    missing = sorted(job_skills - resume_skills)
    available_weight = 0
    earned_weight = 0
    if job_skills:
        available_weight += 75
        earned_weight += 75 * len(matched) / len(job_skills)

    required_years = job["experience_min"]
    resume_years = extract_min_experience(resume_text)
    experience_compatible = None
    if required_years is not None:
        experience_compatible = resume_years is not None and resume_years >= required_years
        available_weight += 15
        earned_weight += 15 if experience_compatible else (5 if resume_years is None else 0)

    job_education = any(term in job["description"].lower() for term in EDUCATION_TERMS)
    resume_education = any(term in resume_text.lower() for term in EDUCATION_TERMS)
    education_compatible = None if not job_education else resume_education
    if job_education:
        available_weight += 10
        earned_weight += 10 if resume_education else 0

    score = round(earned_weight * 100 / available_weight) if available_weight else 0
    reasons = []
    if matched:
        reasons.append("skills in common: " + ", ".join(matched[:8]))
    if required_years is not None:
        reasons.append(
            "experience requirement appears compatible"
            if experience_compatible
            else "the resume does not verify the stated experience requirement"
        )
    if job_education:
        reasons.append(
            "education terms appear in the resume"
            if resume_education
            else "the resume does not verify the education requirement"
        )
    if not reasons:
        reasons.append("limited explicit criteria were available for comparison")
    return score, matched, missing, experience_compatible, education_compatible, "; ".join(reasons)


def refresh_matches(user_id, job_id):
    db = get_db()
    job = db.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    resumes = db.execute("SELECT * FROM resumes WHERE user_id = ?", (user_id,)).fetchall()
    if not job:
        return
    db.execute("DELETE FROM job_matches WHERE user_id = ? AND job_id = ?", (user_id, job_id))
    for resume in resumes:
        score, matched, missing, experience, education, explanation = evaluate(
            resume["extracted_text"], job
        )
        db.execute(
            """INSERT INTO job_matches
               (user_id, job_id, resume_id, score, matched_skills_json,
                missing_skills_json, experience_compatible, education_compatible, explanation)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                user_id, job_id, resume["id"], score, json.dumps(matched),
                json.dumps(missing),
                None if experience is None else int(experience),
                None if education is None else int(education), explanation,
            ),
        )
    db.commit()


def refresh_user_matches(user_id):
    db = get_db()
    jobs = db.execute("SELECT id FROM jobs").fetchall()
    for job in jobs:
        refresh_matches(user_id, job["id"])
