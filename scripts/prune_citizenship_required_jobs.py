#!/usr/bin/env python3
"""Remove saved jobs whose full posting explicitly requires U.S. citizenship."""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import html
import json
import re
import sqlite3
import sys
import threading
from collections import Counter
from pathlib import Path

import httpx
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from jobapplier.connectors import boards, job_sites
from jobapplier.discover import _client
from jobapplier.eligibility import requires_us_citizenship
from jobapplier.models import Company, Job


def _evidence(text: str) -> str:
    compact = re.sub(r"\s+", " ", text or "").strip()
    for match in re.finditer(r"citizen", compact, re.I):
        start = max(0, match.start() - 260)
        end = min(len(compact), match.end() + 260)
        snippet = compact[start:end]
        if requires_us_citizenship(snippet):
            return snippet
    return "Explicit requirement detected in the retrieved posting text."


def _job(row: sqlite3.Row) -> Job:
    return Job(
        company=row["company"], title=row["title"], url=row["url"],
        location=row["location"] or "", ats=row["ats"] or "unknown",
        job_id=row["job_id"] or "", department=row["department"] or "",
        posted_at=row["posted_at"] or "", description=row["description"] or "",
        remote=bool(row["remote"]), visa_sponsorship=row["visa_sponsorship"] or "unknown",
        visa_notes=row["visa_notes"] or "", score=float(row["score"] or 0),
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="delete confirmed matches")
    parser.add_argument(
        "--full-audit", action="store_true",
        help="retrieve every saved posting page instead of only missing Workday descriptions",
    )
    parser.add_argument(
        "--status", choices=("all", "queued"), default="all",
        help="audit every saved row or only active dashboard matches",
    )
    parser.add_argument("--workers", type=int, default=32, help="parallel page checks")
    parser.add_argument(
        "--hide-unverified", action="store_true",
        help="move active rows with no retrievable or substantial saved description to stale",
    )
    args = parser.parse_args()

    cfg = yaml.safe_load((ROOT / "config.yaml").read_text())
    companies = {
        item["name"]: Company(**item)
        for item in json.loads((ROOT / cfg["storage"]["companies_json"]).read_text())
    }
    db_path = ROOT / cfg["storage"]["db"]
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    where = " WHERE status='queued'" if args.status == "queued" else ""
    rows = conn.execute(f"SELECT * FROM jobs{where} ORDER BY company, title").fetchall()
    jobs = [_job(row) for row in rows]
    row_keys = {id(job): row["key"] for job, row in zip(jobs, rows)}
    statuses = {id(job): row["status"] for job, row in zip(jobs, rows)}
    original_description_lengths = {id(job): len(job.description.strip()) for job in jobs}

    timeout = min(float(cfg["discovery"]["timeout_seconds"]), 12.0)
    audit_client = _client(timeout)
    progress = {"done": 0, "retrieved": 0, "unavailable": 0}
    unavailable_by_source: Counter[tuple[str, str]] = Counter()
    unavailable_by_reason: Counter[tuple[str, str]] = Counter()
    unavailable: list[tuple[Job, str]] = []
    retrieved_jobs: list[Job] = []
    progress_lock = threading.Lock()

    def inspect(job: Job) -> Job:
        company = companies.get(job.company)
        retrieved = False
        failure = "unavailable"
        try:
            if job.ats == "workday" and company:
                boards.workday_detail(company, job, audit_client)
                retrieved = bool(job.description)
            elif job.ats == "smartrecruiters" and company:
                boards.smartrecruiters_detail(company, job, audit_client)
                retrieved = bool(job.description)
            elif args.full_audit:
                response = audit_client.get(
                    job.url,
                    headers={"Accept": "text/html,application/xhtml+xml,application/json"},
                    timeout=timeout,
                )
                response.raise_for_status()
                if job_sites._is_blocked(response.text):
                    raise RuntimeError("listing page returned a browser challenge")
                if job.ats == "dice":
                    page_text = job_sites._dice_detail_text(response.text)
                else:
                    page_text = boards._text(html.unescape(response.text), limit=100000)
                if page_text:
                    job.description = f"{job.description}\n{page_text}".strip()
                    retrieved = True
        except httpx.HTTPStatusError as exc:
            failure = f"HTTP {exc.response.status_code}"
        except Exception as exc:
            failure = type(exc).__name__
        finally:
            with progress_lock:
                progress["done"] += 1
                progress["retrieved" if retrieved else "unavailable"] += 1
                if retrieved:
                    retrieved_jobs.append(job)
                else:
                    unavailable_by_source[(job.ats, statuses[id(job)])] += 1
                    unavailable_by_reason[(job.ats, failure)] += 1
                    unavailable.append((job, failure))
                if args.full_audit and progress["done"] % 100 == 0:
                    print(f"Checked {progress['done']}/{len(jobs)} postings...", flush=True)
        return job

    workers = max(1, min(32, args.workers))
    try:
        with cf.ThreadPoolExecutor(max_workers=workers) as pool:
            inspected = list(pool.map(inspect, jobs))
    finally:
        audit_client.close()

    if args.full_audit:
        print(
            f"Current posting text retrieved: {progress['retrieved']}; "
            f"unavailable or blocked: {progress['unavailable']}"
        )
        if unavailable_by_source:
            summary = ", ".join(
                f"{ats}/{status}: {count}"
                for (ats, status), count in sorted(unavailable_by_source.items())
            )
            print(f"Unavailable by source/status: {summary}")
            reasons = ", ".join(
                f"{ats}/{reason}: {count}"
                for (ats, reason), count in sorted(unavailable_by_reason.items())
            )
            print(f"Unavailable by source/reason: {reasons}")
            unverified = [
                job for job, _reason in unavailable
                if original_description_lengths[id(job)] < 500
            ]
            print(f"Unavailable without a substantial saved description: {len(unverified)}")
            reasons_by_id = {id(job): reason for job, reason in unavailable}
            for job in unverified[:25]:
                print(
                    f"- {job.company}: {job.title} "
                    f"[{job.ats}; {reasons_by_id[id(job)]}] {job.url}"
                )

    rejected = [job for job in inspected if requires_us_citizenship(job.description)]
    closed = [
        job for job, reason in unavailable
        if reason in {"HTTP 404", "HTTP 410"} and statuses[id(job)] == "queued"
    ]
    unverified = [
        job for job, _reason in unavailable
        if original_description_lengths[id(job)] < 500
        and statuses[id(job)] == "queued"
        and job not in closed
    ]
    print(f"Confirmed citizenship-required jobs: {len(rejected)}")
    for job in rejected:
        print(f"- {job.company}: {job.title} ({job.url})")
        print(f"  Evidence: {_evidence(job.description)}")

    if not args.apply:
        conn.close()
        return 0

    for job in retrieved_jobs:
        conn.execute(
            "UPDATE jobs SET description=? WHERE key=?",
            (job.description, row_keys[id(job)]),
        )
    conn.commit()
    print(f"Saved full posting text for {len(retrieved_jobs)} checked jobs.")

    if closed:
        closed_keys = [row_keys[id(job)] for job in closed]
        placeholders = ",".join("?" for _ in closed_keys)
        conn.execute(
            f"UPDATE jobs SET status='stale', availability='closed', "
            f"availability_note='Posting unavailable (HTTP 404/410).' "
            f"WHERE key IN ({placeholders})",
            closed_keys,
        )
        conn.commit()
        print(f"Moved {len(closed)} closed postings out of the active dashboard.")

    if args.hide_unverified and unverified:
        unverified_keys = [row_keys[id(job)] for job in unverified]
        placeholders = ",".join("?" for _ in unverified_keys)
        conn.execute(
            f"UPDATE jobs SET status='stale', availability='unknown', "
            f"availability_note='Requirements could not be verified; hidden from active matches.' "
            f"WHERE key IN ({placeholders})",
            unverified_keys,
        )
        conn.commit()
        print(f"Moved {len(unverified)} unverified postings out of the active dashboard.")

    if not rejected:
        conn.close()
        return 0

    rejected_keys = [row_keys[id(job)] for job in rejected]
    placeholders = ",".join("?" for _ in rejected_keys)
    conn.execute(f"DELETE FROM events WHERE job_key IN ({placeholders})", rejected_keys)
    conn.execute(f"DELETE FROM jobs WHERE key IN ({placeholders})", rejected_keys)
    conn.commit()
    conn.close()

    jobs_json = ROOT / cfg["storage"]["jobs_json"]
    saved = json.loads(jobs_json.read_text()) if jobs_json.exists() else []
    rejected_urls = {job.url for job in rejected}
    jobs_json.write_text(json.dumps([row for row in saved if row.get("url") not in rejected_urls], indent=2))
    print(f"Removed {len(rejected)} jobs from the dashboard and saved discovery data.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
