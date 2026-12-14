import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import httpx

from jobapplier.db import Tracker
from jobapplier.insights import (
    apply_discovery_fallback, check_posting, compare_resume, eligibility_notes, mentions,
)
from jobapplier.models import Job


class JobInsightsTests(unittest.TestCase):
    def test_citizenship_warning_requires_restrictive_wording(self):
        self.assertTrue(eligibility_notes("Engineer (US Citizenship Required)"))
        self.assertTrue(eligibility_notes("Engineer (US Citizen)"))
        self.assertFalse(eligibility_notes("Equal opportunity regardless of citizenship status"))
        self.assertFalse(eligibility_notes(
            "Candidates must be a U.S. citizen or national, permanent resident, refugee, or asylee."
        ))

    def test_progress_does_not_mark_applications_submitted(self):
        with tempfile.TemporaryDirectory() as folder, Tracker(Path(folder) / "jobs.db") as tracker:
            job = Job(company="Example", title="Engineer", url="https://example.com/job",
                      description="We welcome F-1 OPT applicants for this role.")
            tracker.upsert_jobs([job])
            tracker.save_progress(job.key, "applied", "Referral sent", "2026-09-20")
            row = tracker.get(job.key)
            self.assertEqual(row["status"], "queued")
            self.assertEqual(row["application_stage"], "applied")
            self.assertEqual(row["followup_at"], "2026-09-20")
            self.assertTrue(row["applied_at"])
            self.assertEqual(tracker.queue(), [])
            tracker.upsert_jobs([job])
            self.assertEqual(tracker.get(job.key)["application_notes"], "Referral sent")

    def test_skills_do_not_match_substrings(self):
        self.assertFalse(mentions("JavaScript", "Java"))
        self.assertFalse(mentions("Django", "Go"))
        self.assertTrue(mentions("C++ and Python", "C++"))

    def test_comparison_uses_resume_not_combined_profile(self):
        with tempfile.NamedTemporaryFile() as file, patch("jobapplier.insights.resume_text", return_value="Python SQL"):
            result = compare_resume("Python and Spark. 2+ years of experience.", file.name)
        self.assertEqual(result["matched"], ["Python"])
        self.assertEqual(result["gaps"], ["Spark"])
        self.assertEqual(result["experience"], ["2+ years of experience"])

    def test_missing_description_is_explicit(self):
        self.assertIn("Description not saved", compare_resume("", "missing.pdf")["note"])

    def test_private_urls_are_not_requested(self):
        with patch("jobapplier.insights.socket.getaddrinfo", return_value=[(0, 0, 0, "", ("127.0.0.1", 443))]), patch("jobapplier.insights.httpx.Client") as client:
            self.assertEqual(check_posting("https://localhost/job")[0], "unknown")
            client.assert_not_called()

    def test_status_is_conservative(self):
        for code, body, expected in [(404, "", "closed"), (403, "", "unknown"),
                                     (302, "", "unknown"), (200, "Apply here", "reachable"),
                                     (200, "This job has expired", "closed"),
                                     (200, '<script>"This job has expired"</script>Apply', "reachable")]:
            transport = httpx.MockTransport(lambda request: httpx.Response(code, text=body))
            client = httpx.Client(transport=transport)
            with patch("jobapplier.insights.socket.getaddrinfo", return_value=[(0, 0, 0, "", ("8.8.8.8", 443))]), patch("jobapplier.insights.httpx.Client", return_value=client):
                self.assertEqual(check_posting("https://example.com/job")[0], expected)

    def test_recent_discovery_handles_protected_listing(self):
        now = datetime(2026, 9, 24, 16, tzinfo=timezone.utc)
        availability, note = apply_discovery_fallback(
            "unknown",
            "Could not verify this posting (HTTP 403).",
            (now - timedelta(hours=2)).isoformat(),
            now=now,
        )

        self.assertEqual(availability, "seen")
        self.assertIn("latest dashboard discovery", note)

    def test_old_discovery_does_not_override_protected_listing(self):
        now = datetime(2026, 9, 24, 16, tzinfo=timezone.utc)
        availability, note = apply_discovery_fallback(
            "unknown",
            "Could not verify this posting (HTTP 403).",
            (now - timedelta(days=4)).isoformat(),
            now=now,
        )

        self.assertEqual(availability, "unknown")
        self.assertIn("HTTP 403", note)

    def test_discovery_and_checks_preserve_application_status(self):
        with tempfile.TemporaryDirectory() as folder, Tracker(Path(folder) / "jobs.db") as tracker:
            job = Job(company="Example", title="Software Engineer", url="https://example.com/job",
                      description="We welcome F-1 OPT applicants. Python",
                      reasons=["family=swe_newgrad"])
            tracker.upsert_jobs([job])
            tracker.set_status(job.key, "submitted")
            tracker.record_check(job.key, "closed", "HTTP 404")
            first = dict(tracker.get(job.key))
            job.description = ""
            tracker.upsert_jobs([job])
            row = tracker.get(job.key)
            self.assertEqual(row["status"], "submitted")
            self.assertEqual(row["description"], "We welcome F-1 OPT applicants. Python")
            self.assertEqual(row["discovered_at"], first["discovered_at"])
            self.assertEqual(row["last_checked_at"], first["last_checked_at"])
            self.assertTrue(row["last_seen_at"])
