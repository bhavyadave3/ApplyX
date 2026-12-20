import re

import pymupdf
from docx import Document

from models.constants import SPECIALIZATIONS

CATEGORIES = SPECIALIZATIONS


def extract_text(file_path, extension):
    if extension == "pdf":
        with pymupdf.open(file_path) as document:
            return "\n".join(page.get_text() for page in document)[:500_000].strip()
    if extension == "docx":
        document = Document(file_path)
        paragraphs = [paragraph.text for paragraph in document.paragraphs]
        for table in document.tables:
            paragraphs.extend(cell.text for row in table.rows for cell in row.cells)
        return "\n".join(paragraphs)[:500_000].strip()
    raise ValueError("Only PDF and DOCX resumes are supported.")


def suggest_category(text):
    content = text.lower()
    signals = {
        "Cybersecurity": ("cybersecurity", "penetration testing", "siem", "incident response"),
        "AI / ML": ("machine learning", "deep learning", "pytorch", "tensorflow"),
        "Cloud Computing": ("aws", "azure", "gcp", "cloud architecture"),
        "DevOps": ("devops", "kubernetes", "terraform", "ci/cd"),
        "Software Development": ("software engineer", "software developer", "programming"),
    }
    counts = {
        category: sum(len(re.findall(re.escape(signal), content)) for signal in terms)
        for category, terms in signals.items()
    }
    best = max(counts, key=counts.get)
    return best if counts[best] else "Other"
