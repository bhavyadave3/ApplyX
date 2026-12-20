import json


def create_draft(user, job, match):
    name = user["full_name"].strip() or "Applicant"
    matched = json.loads(match["matched_skills_json"] or "[]") if match else []
    skill_sentence = (
        "My resume highlights " + ", ".join(matched[:5]) + ", which align with the role."
        if matched
        else "I would welcome the opportunity to discuss how my background aligns with the role."
    )
    return (
        "Dear " + job["company"] + " hiring team,\n\n"
        "I am writing to express my interest in the " + job["title"] + " position. "
        + skill_sentence + "\n\n"
        "I have tailored this draft using only information present in my profile and resume. "
        "Please review and personalize it before using it; it does not add unverified "
        "experience, qualifications, or achievements.\n\n"
        "Thank you for your consideration.\n\n"
        "Sincerely,\n" + name
    )
