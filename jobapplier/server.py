"""Local web UI.

Start it with `./web.sh`, open http://127.0.0.1:8765, press Start. The run
proceeds one company at a time and parks on each filled application until you
approve or skip it.

Binds to loopback only - this drives a browser holding your real logins and
fills forms with your personal data, so it must not be reachable from the
network.
"""
from __future__ import annotations

import json
import re
import shutil
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .cli import load_cfg, load_profile
from .connectors import job_sites
from .db import Tracker
from .runner import Runner
from .work_authorization import opt_fit
from .insights import rank_resumes
from .insights import apply_discovery_fallback, compare_resume, check_posting, eligibility_notes

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
OUT = ROOT / "outputs" / "01a062f0-4464-75f0-9a5e-de60e492a9a1"
WORKBOOKS = [
    ("Current matches", "current_matches_clickable.xlsx"),
    ("All tracked jobs", "all_tracked_jobs_clickable.xlsx"),
    ("Manual portals", "manual_portals_clickable.xlsx"),
    ("Atlanta OPT/H-1B companies", "atlanta_opt_h1b_companies_clickable.xlsx"),
]
SECTORS = [
    "Big Tech, Media, and Anchor Employers",
    "IT Services, Consulting, and Staffing",
    "Fintech, Finance, and Banking",
    "Healthcare, Biotech, and Life Sciences",
    "Supply Chain, Logistics, and Operations Tech",
    "Media, Telecom, Energy, and Fast-Growing Startups",
]
SECTOR_TERMS = [
    (SECTORS[3], ("health", "biotech", "bioinformatics", "life science", "clinical", "medical", "patient", "hospital", "pharma")),
    (SECTORS[2], ("fintech", "finance", "financial", "bank", "banking", "payments", "credit", "risk", "trading", "fraud", "wealth")),
    (SECTORS[4], ("supply chain", "logistics", "warehouse", "transport", "delivery", "fleet", "operations")),
    (SECTORS[5], ("media", "telecom", "communications", "energy", "utilities", "startup", "wireless", "network", "power")),
    (SECTORS[1], ("consulting", "staffing", "services", "solutions", "consultant", "systems integrator")),
    (SECTORS[0], ("software", "cloud", "platform", "database", "infrastructure", "machine learning", "ai", "anchor")),
]

cfg = load_cfg(str(ROOT / "config.yaml"))
profile = load_profile(cfg)
runner = Runner(cfg, profile)
PROFILE_PATH = Path(cfg["sources"]["profile"])
if not PROFILE_PATH.is_absolute():
    PROFILE_PATH = ROOT / PROFILE_PATH
RESUME_DIR = PROFILE_PATH.parent / "resumes"

app = FastAPI(title="Jobapplier", docs_url=None, redoc_url=None)


def _sector_from_label(raw: str) -> str:
    text = raw.lower()
    for sector, terms in SECTOR_TERMS:
        if any(term in text for term in terms):
            return sector
    return SECTORS[5]


@lru_cache(maxsize=1)
def _company_sectors() -> dict[str, str]:
    sectors: dict[str, str] = {}
    companies = ROOT / "data" / "companies.json"
    if companies.exists():
        try:
            for row in json.loads(companies.read_text()):
                name = (row.get("name") or "").strip().lower()
                if name:
                    sectors[name] = _sector_from_label(row.get("sector", ""))
        except (OSError, json.JSONDecodeError):
            pass
    atlanta = ROOT / "data" / "atlanta_opt_h1b_companies.csv"
    if atlanta.exists():
        import csv
        try:
            with atlanta.open(newline="", encoding="utf-8-sig") as fh:
                for row in csv.DictReader(fh):
                    name = (row.get("company") or "").strip().lower()
                    if name:
                        sectors[name] = _sector_from_label(row.get("sector", ""))
        except OSError:
            pass
    return sectors


def _job_sector(row) -> str:
    company = (row["company"] or "").lower()
    text = " ".join(
        str(row[k] or "")
        for k in ("company", "title", "location", "ats", "visa_notes", "reasons")
    ).lower()
    for needle, sector in _company_sectors().items():
        if needle and needle in company:
            return sector
    for sector, terms in SECTOR_TERMS:
        if any(term in text for term in terms):
            return sector
    return SECTORS[5]


def _job_family(row) -> str:
    try:
        reasons = json.loads(row["reasons"] or "[]")
    except json.JSONDecodeError:
        return ""
    for reason in reasons:
        if isinstance(reason, str) and reason.startswith("family="):
            return reason.split("=", 1)[1]
    return ""


def _label_from_key(key: str, cfg: dict) -> str:
    labels = profile.get("documents", {}).get("resume_labels", {})
    if key in labels:
        return labels[key]
    families = cfg.get("role_families", {})
    if key in families:
        return families[key].get("label") or key.replace("_", " ").title()
    return key.replace("_", " ").title()


def _role_families() -> list[dict[str, str]]:
    return [
        {"key": key, "label": value.get("label") or key.replace("_", " ").title()}
        for key, value in cfg.get("role_families", {}).items()
    ]


def _safe_key(value: str) -> str:
    key = re.sub(r"[^a-z0-9_]+", "_", value.lower()).strip("_")
    return key[:48] or "custom_resume"


def _save_profile() -> None:
    PROFILE_PATH.write_text(json.dumps(profile, indent=2) + "\n")


def _reload_runner_profile() -> None:
    runner.profile = profile


def _todo_paths(node, path: str = "") -> list[str]:
    out: list[str] = []
    if isinstance(node, dict):
        for k, v in node.items():
            if k.startswith("_"):
                continue
            out.extend(_todo_paths(v, f"{path}.{k}" if path else k))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            out.extend(_todo_paths(v, f"{path}[{i}]"))
    elif isinstance(node, str) and node.strip().upper().startswith("TODO_CONFIRM"):
        out.append(path)
    return out


def _profile_summary() -> dict:
    identity = profile.get("identity", {})
    address = profile.get("address", {})
    prefs = profile.get("preferences", {})
    skills = profile.get("skills", {})
    education = profile.get("education", [{}])
    docs = profile.get("documents", {})
    links = profile.get("links", {})
    missing = _todo_paths(profile)
    missing.extend(f"address.{field}" for field in ("street", "postal_code") if not address.get(field))
    if profile.get("work_authorization", {}).get("ead_approved") is False:
        missing = [
            p for p in missing
            if p not in {"work_authorization.ead_start", "work_authorization.ead_end"}
        ]
    resume_paths = {docs.get("resume", "")}
    resume_paths.update((docs.get("resumes", {}) or {}).values())
    resume_paths = {p for p in resume_paths if p}
    resumes = [
        {
            "key": "auto",
            "label": "Auto by job type",
            "path": "",
            "filename": "",
            "exists": True,
            "note": "Uses the role family match to choose software, data, or AI resume.",
        }
    ]
    default_resume = docs.get("resume", "")
    if default_resume:
        p = Path(default_resume).expanduser()
        resumes.append({
            "key": "default",
            "label": "Default resume",
            "path": default_resume,
            "filename": p.name,
            "exists": p.exists(),
            "note": "Fallback resume when no role-specific resume matches.",
            "removable": False,
        })
    for key, value in (docs.get("resumes", {}) or {}).items():
        p = Path(value).expanduser()
        resumes.append({
            "key": key,
            "label": _label_from_key(key, cfg),
            "path": value,
            "filename": p.name,
            "exists": p.exists(),
            "note": "",
            "removable": True,
        })
    return {
        "name": identity.get("full_name", ""),
        "email": identity.get("email", ""),
        "phone": identity.get("phone", ""),
        "location": ", ".join(x for x in [address.get("city"), address.get("state")] if x),
        "headline": "MS Software Engineering candidate targeting SWE, SDE-1, data, analytics, and AI roles",
        "education": ", ".join(
            x for x in [
                (education[0] or {}).get("degree"),
                (education[0] or {}).get("field"),
                (education[0] or {}).get("school"),
            ] if x
        ),
        "graduation": (education[0] or {}).get("end", ""),
        "roles": prefs.get("desired_titles", [])[:12],
        "role_families": _role_families(),
        "links": {k: v for k, v in links.items() if v},
        "locations": prefs.get("locations_preferred", [])[:8],
        "skills": [s for group in skills.values() for s in group][:18],
        "resume_count": len(resume_paths),
        "resumes": resumes,
        "missing": missing,
        "missing_count": len(missing),
        "ready_for_real_submit": len(missing) == 0,
        "external_sources": _external_source_summary(),
    }


def _visa_counts(tracker: Tracker) -> dict[str, int]:
    rows = tracker.conn.execute(
        "SELECT COALESCE(visa_sponsorship, 'unknown') visa, COUNT(*) c "
        "FROM jobs WHERE status = 'queued' GROUP BY visa"
    ).fetchall()
    return {r["visa"]: r["c"] for r in rows}


def _external_source_summary() -> dict[str, int]:
    sources = cfg.get("external_job_sites", {}).get("sources", [])
    scraped = sum(1 for s in sources if s.get("mode") == "scrape")
    manual = len(sources) - scraped
    return {"total": len(sources), "scraped": scraped, "manual": manual}


class StartRequest(BaseModel):
    company: str = ""
    max_jobs_per_company: int = 3
    min_score: float = 0.0
    dry_run: bool = False
    resume_key: str = "auto"
    role_family: str = ""


class DecisionRequest(BaseModel):
    key: str
    action: str          # "submit" | "skip"


class RemoveResumeRequest(BaseModel):
    key: str


@app.get("/", response_class=HTMLResponse)
def index():
    return FileResponse(WEB / "index.html")


@app.get("/api/state")
def state():
    snap = runner.snapshot()
    with Tracker(cfg["storage"]["db"]) as t:
        snap["counts"] = t.counts()
        snap["visa_counts"] = _visa_counts(t)
    snap["profile"] = _profile_summary()
    return JSONResponse(snap)


@app.post("/api/start")
def start(req: StartRequest):
    ok = runner.start(
        companies_filter=req.company,
        max_jobs_per_company=max(1, min(req.max_jobs_per_company, 10)),
        min_score=req.min_score,
        dry_run=req.dry_run,
        resume_key=req.resume_key or "auto",
        role_family=req.role_family or "",
    )
    if not ok:
        raise HTTPException(status_code=409, detail="A run is already in progress.")
    return {"ok": True}


@app.post("/api/resumes")
async def add_resume(
    file: UploadFile = File(...),
    label: str = Form(""),
    role_key: str = Form("custom"),
):
    if runner.snapshot().get("running"):
        raise HTTPException(status_code=409, detail="Stop the current run before changing resumes.")
    filename = Path(file.filename or "").name
    if not filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Upload a PDF resume.")
    docs = profile.setdefault("documents", {})
    resumes = docs.setdefault("resumes", {})
    labels = docs.setdefault("resume_labels", {})
    role = (role_key or "custom").strip()
    if role == "default":
        key = "default"
    elif role in cfg.get("role_families", {}):
        key = role
    else:
        key = _safe_key(label or Path(filename).stem)

    RESUME_DIR.mkdir(parents=True, exist_ok=True)
    target_name = f"{key}_{_safe_key(Path(filename).stem)}.pdf"
    target = RESUME_DIR / target_name
    with target.open("wb") as fh:
        shutil.copyfileobj(file.file, fh)

    if key == "default":
        docs["resume"] = str(target)
        labels.pop("default", None)
    else:
        resumes[key] = str(target)
        labels[key] = label.strip() or _label_from_key(key, cfg)
    _save_profile()
    _reload_runner_profile()
    return {"ok": True, "profile": _profile_summary()}


@app.delete("/api/resumes")
def remove_resume(req: RemoveResumeRequest):
    if runner.snapshot().get("running"):
        raise HTTPException(status_code=409, detail="Stop the current run before changing resumes.")
    if req.key in ("auto", "default"):
        raise HTTPException(status_code=400, detail="Default and auto resume entries cannot be removed.")
    docs = profile.setdefault("documents", {})
    resumes = docs.setdefault("resumes", {})
    if req.key not in resumes:
        raise HTTPException(status_code=404, detail="Resume not found.")
    del resumes[req.key]
    docs.setdefault("resume_labels", {}).pop(req.key, None)
    _save_profile()
    _reload_runner_profile()
    return {"ok": True, "profile": _profile_summary()}


@app.post("/api/stop")
def stop():
    runner.stop()
    return {"ok": True}


@app.post("/api/decision")
def decision(req: DecisionRequest):
    if req.action not in ("submit", "skip"):
        raise HTTPException(status_code=400, detail="action must be 'submit' or 'skip'")
    if not runner.decide(req.key, req.action):
        raise HTTPException(status_code=409, detail="No application is waiting on that key.")
    return {"ok": True}


@app.get("/api/screenshot")
def screenshot(path: str):
    """Serve a screenshot, but only from inside the configured directory."""
    shots = Path(cfg["storage"]["screenshots"]).resolve()
    target = Path(path).resolve()
    if not str(target).startswith(str(shots)) or not target.is_file():
        raise HTTPException(status_code=404, detail="not found")
    return FileResponse(target)


@app.get("/api/applications")
def applications(limit: int = 1000, status: str = "all", q: str = "", sector: str = "all"):
    limit = max(1, min(limit, 2000))
    status = (status or "all").lower()
    search = (q or "").strip().lower()
    sector_filter = (sector or "all").strip()
    with Tracker(cfg["storage"]["db"]) as t:
        rows = t.all_jobs()
        items = [
            {
                "key": r["key"], "company": r["company"], "title": r["title"],
                "location": r["location"], "score": r["score"], "status": r["status"],
                "visa_sponsorship": r["visa_sponsorship"], "visa_notes": r["visa_notes"],
                "note": r["status_note"], "url": r["url"], "updated_at": r["updated_at"],
                "sector": _job_sector(r), "role_family": _job_family(r),
                "posted_at": r["posted_at"], "discovered_at": r["discovered_at"],
                "last_seen_at": r["last_seen_at"], "last_checked_at": r["last_checked_at"],
                "availability": r["availability"], "availability_note": r["availability_note"],
                "application_stage": r["application_stage"] or ("applied" if r["status"] == "submitted" else "saved"),
                "application_notes": r["application_notes"], "applied_at": r["applied_at"], "followup_at": r["followup_at"],
                # Eligibility is enforced before a job is queued. Re-scanning
                # every full description here makes dashboard loads needlessly slow.
                "eligibility_notes": [],
            }
            for r in rows
        ]
        if status != "all":
            items = [x for x in items if (x["status"] or "").lower() == status]
        if status == "queued":
            items = [x for x in items if x["application_stage"] == "saved"]
        if sector_filter != "all":
            items = [x for x in items if x["sector"] == sector_filter]
        if search:
            items = [
                x for x in items
                if search in " ".join(str(x.get(k) or "") for k in ("company", "title", "location", "sector", "visa_sponsorship")).lower()
            ]
        return items[:limit]


@app.get("/api/desk")
def desk():
    with Tracker(cfg["storage"]["db"]) as tracker:
        return prioritize(tracker.all_jobs(), date.today())


def found_today(value, today):
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone().date() == today
    except (AttributeError, ValueError):
        return False


def prioritize(rows, today):
    result = {"opt": [], "due": [], "recent": []}
    for row in rows:
        stage = row["application_stage"] or ("applied" if row["status"] == "submitted" else "saved")
        due = (row["followup_at"] or "")[:10]
        pending = due and due <= today.isoformat() and stage not in ("offer", "rejected")
        saved = (stage == "saved" and row["status"] == "queued" and row["availability"] != "closed")
        if not (pending or saved):
            continue
        status, evidence = opt_fit(row["title"] + " " + (row["description"] or ""))
        item = {k: row[k] for k in ("key", "company", "title", "url", "location", "score",
                "status", "availability", "availability_note", "followup_at", "application_notes",
                "posted_at", "discovered_at", "last_seen_at", "last_checked_at", "applied_at",
                "visa_sponsorship", "visa_notes")}
        item.update(application_stage=stage, opt_fit=status, opt_evidence=evidence,
                    sector=_job_sector(row), role_family=_job_family(row))
        if pending:
            result["due"].append(item)
        if saved and status == "confirmed":
            result["opt"].append(item)
        if saved and status != "excluded" and found_today(row["discovered_at"], today):
            result["recent"].append(item)
    result["due"].sort(key=lambda item: item["followup_at"])
    return result


@app.get("/api/jobs/{key}/insights")
def job_insights(key: str, resume_key: str = "auto"):
    with Tracker(cfg["storage"]["db"]) as tracker:
        job = tracker.get(key)
        if job is None:
            raise HTTPException(404, "Job not found")
        family = _job_family(job)
        docs = profile.get("documents", {})
        resumes = docs.get("resumes", {})
        recommended = resumes.get(family) or docs.get("resume", "")
        selected = recommended if resume_key == "auto" else docs.get("resume", "") if resume_key == "default" else resumes.get(resume_key)
        ranking = rank_resumes(job["description"] or "", [recommended, docs.get("resume"), *resumes.values()])
        if ranking and ranking[0]["matched"]:
            recommended = ranking[0]["path"]
            if resume_key == "auto":
                selected = recommended
        if not selected:
            raise HTTPException(400, "Resume not available")
        comparison = compare_resume(job["description"] or "", selected)
        return {**comparison, "ranking": [{k: v for k, v in entry.items() if k != "path"} for entry in ranking],
                "recommended_resume": Path(recommended).name,
                "compared_resume": Path(selected).name, "reasons": json.loads(job["reasons"] or "[]"),
                "visa_sponsorship": job["visa_sponsorship"], "visa_notes": job["visa_notes"],
                "analyst_note": "Check that your résumé demonstrates reporting or BI work." if family == "data_analyst" else ""}


class ProgressRequest(BaseModel):
    stage: str
    notes: str = ""
    followup: date | None = None


@app.post("/api/jobs/{key}/progress")
def job_progress(key: str, req: ProgressRequest):
    if req.stage not in {"saved", "applied", "interview", "offer", "rejected"} or len(req.notes) > 10000:
        raise HTTPException(400, "Invalid application stage or notes too long")
    with Tracker(cfg["storage"]["db"]) as tracker:
        if tracker.get(key) is None:
            raise HTTPException(404, "Job not found")
        tracker.save_progress(key, req.stage, req.notes, req.followup.isoformat() if req.followup else "")
    return {"ok": True}


@app.post("/api/jobs/{key}/check")
def job_check(key: str):
    with Tracker(cfg["storage"]["db"]) as tracker:
        job = tracker.get(key)
        if job is None:
            raise HTTPException(404, "Job not found")
        availability, note = check_posting(job["url"])
        availability, note = apply_discovery_fallback(
            availability, note, job["last_seen_at"]
        )
        tracker.record_check(key, availability, note)
        return {"availability": availability, "note": note}


@app.get("/api/workbooks")
def workbooks():
    return [
        {
            "label": label,
            "filename": filename,
            "available": (OUT / filename).is_file(),
            "url": f"/api/workbook/{filename}",
        }
        for label, filename in WORKBOOKS
    ]


@app.get("/api/workbook/{filename}")
def workbook(filename: str):
    allowed = {name for _, name in WORKBOOKS}
    if filename not in allowed:
        raise HTTPException(status_code=404, detail="workbook not found")
    target = OUT / filename
    if not target.is_file():
        raise HTTPException(status_code=404, detail="workbook not found")
    return FileResponse(
        target,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename=filename,
    )


@app.get("/api/workbook/{filename}/rows")
def workbook_rows(filename: str):
    from openpyxl import load_workbook

    labels = {name: label for label, name in WORKBOOKS}
    if filename not in labels or not (OUT / filename).is_file():
        raise HTTPException(status_code=404, detail="List not available yet")
    book = load_workbook(OUT / filename, data_only=True)
    try:
        sheet = book["All"]
        records = iter(sheet.iter_rows())
        headers = [str(cell.value or "") for cell in next(records, ())]
        rows = []
        for cells in records:
            if not any(cell.value is not None for cell in cells):
                continue
            record = {key: str(cell.value) if cell.value is not None else ""
                      for key, cell in zip(headers, cells) if key}
            link = next((cell.hyperlink.target for cell in cells if cell.hyperlink and cell.hyperlink.target), "")
            rows.append({"values": record, "url": link})
        return {"label": labels[filename], "columns": headers, "rows": rows}
    finally:
        book.close()


@app.get("/api/sources")
def sources():
    configured = []
    by_key = {s.get("key", ""): s for s in cfg.get("external_job_sites", {}).get("sources", [])}
    for src in cfg.get("external_job_sites", {}).get("sources", []):
        configured.append({
            "key": src.get("key", ""),
            "name": src.get("name", src.get("key", "")),
            "mode": src.get("mode", "manual"),
            "note": src.get("note", ""),
            "profile_url": src.get("profile_url", ""),
        })

    links = job_sites.source_links(cfg)
    for link in links:
        source = by_key.get(link["key"], {})
        link["note"] = link.get("note") or source.get("note", "")

    return {
        "sources": configured,
        "links": links,
        "verification": [
            {
                "key": src.get("key", ""),
                "name": src.get("name", src.get("key", "")),
                "url": src.get("search_url", ""),
            }
            for src in cfg.get("sponsorship_verification", {}).get("sources", [])
        ],
    }


def main():
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8765, log_level="warning")


if __name__ == "__main__":
    main()
