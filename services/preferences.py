import json

from database import get_db


def get_preferences(user_id):
    row = get_db().execute(
        "SELECT * FROM job_preferences WHERE user_id = ?", (user_id,)
    ).fetchone()
    if not row:
        return {
            "categories": [],
            "keywords": [],
            "preferred_location": "",
            "employment_type": "",
            "remote_only": False,
        }
    return {
        "categories": json.loads(row["categories_json"] or "[]"),
        "keywords": json.loads(row["keywords_json"] or "[]"),
        "preferred_location": row["preferred_location"],
        "employment_type": row["employment_type"],
        "remote_only": bool(row["remote_only"]),
    }


def save_preferences(
    user_id,
    categories,
    keywords,
    preferred_location,
    employment_type,
    remote_only,
):
    db = get_db()
    db.execute(
        """INSERT INTO job_preferences
           (user_id, categories_json, keywords_json, preferred_location,
            employment_type, remote_only)
           VALUES (?, ?, ?, ?, ?, ?)
           ON CONFLICT(user_id) DO UPDATE SET
             categories_json = excluded.categories_json,
             keywords_json = excluded.keywords_json,
             preferred_location = excluded.preferred_location,
             employment_type = excluded.employment_type,
             remote_only = excluded.remote_only,
             updated_at = CURRENT_TIMESTAMP""",
        (
            user_id,
            json.dumps(categories),
            json.dumps(keywords),
            preferred_location,
            employment_type,
            int(remote_only),
        ),
    )
    db.commit()
