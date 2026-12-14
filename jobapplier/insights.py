"""Evidence-based resume comparison and conservative posting availability checks."""
import ipaddress
import re
import socket
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from pypdf import PdfReader

from .eligibility import requires_us_citizenship


SKILLS = (
    "Python", "SQL", "Java", "JavaScript", "TypeScript", "React", "Node.js",
    "FastAPI", "GraphQL", "PostgreSQL", "MySQL", "MongoDB", "AWS", "Azure",
    "Docker", "Kubernetes", "Spark", "Airflow", "dbt", "Snowflake", "Tableau",
    "Power BI", "Excel", "PyTorch", "TensorFlow", "ETL", "Git", "RAG",
    "C++", "C#", "Go", "Scala", "Kafka", "Databricks", "Terraform",
)


def mentions(text, skill):
    return bool(re.search(r"(?<![\w+#])" + re.escape(skill) + r"(?![\w+#])", text, re.I))


def eligibility_notes(text):
    notes = []
    if requires_us_citizenship(text):
        notes.append("US citizenship requirement detected; conflicts with your stated non-citizen status. Verify before applying.")
    if re.search(r"(?:active|current)\s+(?:security\s+)?clearance\s+(?:is\s+)?required", text, re.I):
        notes.append("Active clearance requirement detected. Verify eligibility before applying.")
    return notes


@lru_cache(maxsize=32)
def resume_text(path, modified):
    return "\n".join(page.extract_text() or "" for page in PdfReader(path).pages)


def compare_resume(description, path):
    result = {"matched": [], "gaps": [], "note": "", "experience": []}
    if not description:
        result["note"] = "Description not saved yet. Skills and requirements cannot be compared until discovery retrieves it."
        return result
    try:
        file = Path(path).expanduser()
        text = resume_text(str(file), file.stat().st_mtime_ns)
    except Exception:
        result["note"] = "Resume could not be read. Choose an available resume."
        return result
    mentioned = [skill for skill in SKILLS if mentions(description, skill)]
    result["matched"] = [skill for skill in mentioned if mentions(text, skill)]
    result["gaps"] = [skill for skill in mentioned if not mentions(text, skill)]
    result["experience"] = list(dict.fromkeys(re.findall(
        r"\b\d{1,2}\s*(?:\+|[-–]\s*\d{1,2})?\s*years?(?:\s+of)?\s+(?:relevant\s+|professional\s+|related\s+)?experience\b",
        description, re.I,
    )))[:4]
    result["note"] = "Keyword evidence only; mentioned skills may be optional. This is not a hiring probability."
    return result


def check_posting(url):
    parsed = urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
        return "unknown", "Unsupported job URL."
    try:
        if parsed.port not in (None, 80, 443):
            return "unknown", "Unsupported job URL port."
        addresses = socket.getaddrinfo(parsed.hostname, parsed.port or 443, type=socket.SOCK_STREAM)
        if not addresses or any(not ipaddress.ip_address(item[4][0]).is_global for item in addresses):
            return "unknown", "Only public career pages can be checked."
        # Redirects may point to login pages or unrelated hosts; do not infer status from them.
        with httpx.Client(timeout=12, follow_redirects=False) as client:
            with client.stream("GET", url, headers={"User-Agent": "Jobapplier/1.0"}) as response:
                if response.status_code in (404, 410):
                    return "closed", f"Posting unavailable (HTTP {response.status_code})."
                if response.status_code != 200:
                    return "unknown", f"Could not verify this posting (HTTP {response.status_code})."
                content = bytearray()
                for chunk in response.iter_bytes():
                    content.extend(chunk)
                    if len(content) > 1_000_000:
                        break
                html = content.decode(response.encoding or "utf-8", errors="replace")
        visible = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", " ", html, flags=re.I | re.S)
        visible = re.sub(r"<[^>]+>", " ", visible)
        visible = re.sub(r"\s+", " ", visible).lower()
        if any(marker in visible for marker in (
            "this job is no longer available", "this position has been filled",
            "this job is no longer accepting applications", "this job has expired",
        )):
            return "closed", "Career page reports that this posting is closed."
        return "reachable", "Page reachable; open status is not confirmed. Check the application page."
    except (httpx.HTTPError, OSError, ValueError):
        return "unknown", "Check unsuccessful. The listing has not been marked closed."


def apply_discovery_fallback(availability, note, last_seen_at, now=None):
    """Use recent discovery evidence when a career site blocks direct checks."""
    if availability != "unknown" or not re.search(r"HTTP (?:401|403|429)", note or ""):
        return availability, note
    try:
        seen = datetime.fromisoformat((last_seen_at or "").replace("Z", "+00:00"))
        if seen.tzinfo is None:
            seen = seen.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return availability, note
    current = now or datetime.now(timezone.utc)
    if current - seen > timedelta(hours=48):
        return availability, note
    return (
        "seen",
        f"Still present in the latest dashboard discovery ({seen.astimezone().strftime('%-m/%-d/%Y')}). "
        "The career site blocks direct automated checks.",
    )


def rank_resumes(description, paths):
    """Break ties by original preference, with the family resume first."""
    ranked = []
    for path in dict.fromkeys(str(p) for p in paths if p):
        result = compare_resume(description, path)
        ranked.append(dict(result, path=path, name=Path(path).name))
    return sorted(ranked, key=lambda r: -len(r["matched"]))
