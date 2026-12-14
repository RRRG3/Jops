"""Retire confirmed closed or explicitly ineligible queued jobs without deleting history."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from jobapplier.cli import load_cfg
from jobapplier.db import Tracker
from jobapplier.eligibility import requires_us_citizenship
from jobapplier.insights import check_posting
from jobapplier.match import _years_required
from jobapplier.models import Job
from jobapplier.work_authorization import opt_fit


def main():
    cfg = load_cfg("config.yaml")
    closed = excluded = unknown = 0
    with Tracker(cfg["storage"]["db"]) as tracker:
        rows = [dict(r) for r in tracker.all_jobs() if r["status"] == "queued"]
        candidates = []
        for row in rows:
            job = Job(company=row["company"], title=row["title"], url=row["url"],
                      description=row.get("description") or "")
            years = _years_required(job)
            reason = ""
            if requires_us_citizenship(job.title + " " + job.description):
                reason = "excluded: posting explicitly requires U.S. citizenship"
            elif years is not None and years >= 5:
                reason = "excluded: posting requires 5 or more years of experience"
            elif opt_fit(job.title + " " + job.description)[0] == "excluded":
                reason = "excluded: posting rules out F-1 OPT or STEM OPT employment"
            if reason:
                tracker.set_status(row["key"], "skipped", reason)
                excluded += 1
            else:
                candidates.append(row)
        with ThreadPoolExecutor(max_workers=8) as pool:
            for row, result in zip(candidates, pool.map(check_posting, [r["url"] for r in candidates])):
                availability, note = result
                tracker.record_check(row["key"], availability, note)
                if availability == "closed":
                    tracker.set_status(row["key"], "stale", note)
                    closed += 1
                elif availability == "unknown":
                    unknown += 1
    print(f"Active-job checks: {closed} closed, {excluded} ineligible retired; {unknown} unverified retained.", flush=True)


if __name__ == "__main__":
    main()
