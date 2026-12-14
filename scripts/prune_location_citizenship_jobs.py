"""Remove confirmed non-US and citizen-only listings, with a recoverable backup."""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from jobapplier.cli import load_cfg
from jobapplier.eligibility import requires_us_citizenship
from jobapplier.match import _location_score
from jobapplier.models import Job


def exclusion_reason(row, cfg):
    text = " ".join(row.get(k) or "" for k in ("title", "department", "description"))
    if requires_us_citizenship(text):
        return "U.S. citizenship or mandatory classified clearance requirement"
    job = Job(company=row["company"], title=row["title"], url=row["url"],
              location=row.get("location") or "", description=row.get("description") or "")
    score, reasons = _location_score(job, cfg)
    # Missing location evidence is not proof that a job is abroad.
    if score == 0 and any(reason.startswith("non-US location:") for reason in reasons):
        return reasons[0]
    return ""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    cfg = load_cfg(str(ROOT / "config.yaml"))
    db_path = ROOT / cfg["storage"]["db"]
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    rows = [dict(row) for row in conn.execute("SELECT * FROM jobs")]
    rejected = [(row, exclusion_reason(row, cfg)) for row in rows]
    rejected = [(row, reason) for row, reason in rejected if reason]
    print(f"Confirmed exclusions: {len(rejected)}")
    for row, reason in rejected:
        print(f"{row['key']} | {row['company']} | {row['title']} | {reason}")
    if not args.apply or not rejected:
        conn.close()
        return

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    backup_dir = ROOT / "data" / "eligibility_backups" / stamp
    backup_dir.mkdir(parents=True)
    with sqlite3.connect(backup_dir / "applications.db") as backup:
        conn.backup(backup)
    jobs_path = ROOT / cfg["storage"]["jobs_json"]
    saved = json.loads(jobs_path.read_text()) if jobs_path.exists() else []
    (backup_dir / "jobs.json").write_text(json.dumps(saved, indent=2))
    (backup_dir / "removed.json").write_text(json.dumps(
        [{"job": row, "reason": reason} for row, reason in rejected], indent=2))
    with conn:
        keys = [(row["key"],) for row, _ in rejected]
        conn.executemany("DELETE FROM events WHERE job_key=?", keys)
        conn.executemany("DELETE FROM jobs WHERE key=?", keys)
    conn.close()
    rejected_keys = {row["key"] for row, _ in rejected}
    if jobs_path.exists():
        filtered = [row for row in saved
                    if row.get("key") not in rejected_keys and not exclusion_reason(row, cfg)]
        jobs_path.write_text(json.dumps(filtered, indent=2))
    print(f"Removed {len(rejected)} listings. Recovery backup: {backup_dir}")


if __name__ == "__main__":
    main()
