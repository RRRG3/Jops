"""Combine automatic and public manual source checks into a dated coverage log."""
from __future__ import annotations

import csv
import json
import os
import sqlite3
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from jobapplier.cli import load_cfg
from jobapplier.discover import resolve_companies
from jobapplier.work_authorization import opt_fit

OUT = ROOT / "outputs" / "01a062f0-4464-75f0-9a5e-de60e492a9a1"
LOCAL_TZ = ZoneInfo("America/Los_Angeles")


def local_day(value: str) -> str:
    try:
        timestamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=timezone.utc)
        return timestamp.astimezone(LOCAL_TZ).date().isoformat()
    except (TypeError, ValueError):
        return ""


def main():
    day = os.getenv("JOBAPPLIER_RUN_DATE") or datetime.now(LOCAL_TZ).date().isoformat()
    cfg = load_cfg(str(ROOT / "config.yaml"))
    names = {c.name for c in resolve_companies(cfg)} | {
        s["name"] for s in cfg.get("external_job_sites", {}).get("sources", [])
    }
    manual_path = OUT / f"manual_source_checks_{day}.json"
    automatic_path = ROOT / "data" / f"automatic_source_checks_{day}.json"
    manual = json.loads(manual_path.read_text()) if manual_path.exists() else {}
    automatic = {r["company"]: r for r in json.loads(automatic_path.read_text())} if automatic_path.exists() else {}
    # Older runs did not save the automatic report. Matching jobs give only
    # partial evidence of source access, never proof that all jobs were read.
    discovered = json.loads((ROOT / "data/jobs.json").read_text())
    matches = Counter(j["company"] for j in discovered)
    ats_matches = Counter(j["ats"] for j in discovered)
    sources = {}
    for name in sorted(names):
        if name in manual:
            detail = manual[name]
            loaded = sum(note == "page loaded" for _, note in detail["searches"])
            sources[name] = {
                "method": "public manual search",
                "status": "partial public check" if loaded else "unverified: inaccessible",
                "search_pages_loaded": loaded,
                "search_failures": [[url, note] for url, note in detail["searches"] if note != "page loaded"],
                "detail_checks": detail["details"],
                "US_candidates": len(detail["candidates"]),
                "OPT_confirmed_candidates": sum(
                    opt_fit(f"{j['title']} {j.get('description', '')}")[0] == "confirmed"
                    for j in detail["candidates"]
                ),
            }
            if name in automatic:
                sources[name]["automatic_raw_postings"] = int(automatic[name].get("raw", 0))
                sources[name]["automatic_note"] = automatic[name].get("note", "")
        elif name in automatic:
            detail = automatic[name]
            raw = int(detail.get("raw", 0))
            note = detail.get("note", "")
            sources[name] = {
                "method": "automatic connector", "raw_postings": raw, "note": note,
                "status": "postings returned; coverage partial" if raw else "unverified: no postings returned",
            }
        elif name in {"Dice", "OPTnation"} and ats_matches["dice" if name == "Dice" else "optnation"]:
            sources[name] = {"method": "automatic connector",
                             "matching_posts_observed": ats_matches["dice" if name == "Dice" else "optnation"],
                             "status": "matching postings returned; coverage partial"}
        elif name == "MigrateMate":
            sources[name] = {"method": "automatic connector and browser fallback",
                             "status": "unverified: no postings imported from six configured role pages"}
        elif matches[name]:
            sources[name] = {"method": "automatic connector", "matching_posts_observed": matches[name],
                             "status": "matching postings returned; coverage partial"}
        else:
            sources[name] = {"method": "automatic connector", "status": "unverified: source result not recorded"}

    with (ROOT / "data/all_tracked_jobs.csv").open() as fh:
        rows = list(csv.DictReader(fh))
    db = sqlite3.connect(ROOT / cfg["storage"]["db"])
    db.row_factory = sqlite3.Row
    closed = [dict(r) for r in db.execute(
        "SELECT company,title,url,status_note,updated_at FROM jobs WHERE status='stale' "
        "AND status_note IN ('Posting unavailable (HTTP 404).','Posting unavailable (HTTP 410).',"
        "'Career page reports that this posting is closed.')"
    ) if local_day(r["updated_at"]) == day]
    new = [r for r in rows if local_day(r["discovered_at"]) == day]
    report = {
        "date": day,
        "summary": {
            "new": len(new), "confirmed_closed": len(closed),
            "current": sum(r["status"] == "queued" for r in rows), "tracked": len(rows),
            "configured_sources": len(names), "automatic_sources_logged": len(automatic),
            "manual_sources_checked": len(manual),
            "manual_sources_with_public_pages": sum(
                any(note == "page loaded" for _, note in d["searches"]) for d in manual.values()
            ),
        },
        "sources": sources,
        "new_matches": [{"company": r["company"], "title": r["title"], "url": r["url"],
                         "opt_fit": r["opt_fit"], "opt_evidence": r["opt_evidence"],
                         "visa_sponsorship": r["visa_sponsorship"]} for r in new],
        "confirmed_closed": closed,
        "coverage_note": "A reachable search page or connector result does not establish complete source coverage. "
                         "Inaccessible and zero-result sources remain unverified; no job is retired for those reasons.",
    }
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / f"source_coverage_{day}.json"
    path.write_text(json.dumps(report, indent=2))
    print(f"Source coverage: {len(names)} configured, {len(manual)} manual checked, "
          f"{len(new)} new, {len(closed)} closed; report → {path}")


if __name__ == "__main__":
    main()
