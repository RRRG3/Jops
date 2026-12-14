import unittest
from unittest.mock import patch
from datetime import date
from collections import defaultdict

from jobapplier.insights import rank_resumes
from jobapplier.work_authorization import opt_fit


class DeskTests(unittest.TestCase):
    def test_noise_is_not_opt_acceptance(self):
        for text in (
            "Rates may apply. You may opt out of messages.",
            "View Job Business Analyst – OPT / CPT / STEM OPT Candidates",
            "Do you accept OPT candidates?",
            "We do not provide documentation required for STEM OPT extensions. For applicants in CA",
            "OPT candidates must provide details.",
        ):
            with self.subTest(text=text):
                self.assertEqual(opt_fit(text)[0], "unverified")
        self.assertEqual(opt_fit("Individuals on OPT or H1B should not apply.")[0], "excluded")
        self.assertEqual(opt_fit("We accept students eligible for CPT/OPT.")[0], "confirmed")

    def test_ranking_is_stable_and_deduplicated(self):
        with patch("jobapplier.insights.compare_resume", side_effect=lambda _, path:
                   {"matched": ["SQL"] if path != "other" else []}):
            ranking = rank_resumes("SQL", ["other", "family", "backup", "family"])
        self.assertEqual([r["name"] for r in ranking], ["family", "backup", "other"])

    def test_due_items_do_not_depend_on_queue_or_score(self):
        with patch("jobapplier.cli.load_profile", return_value={}):
            from jobapplier.server import prioritize
        def job(key, stage, due):
            return defaultdict(str, key=key, status="queued", application_stage=stage,
                               followup_at=due, title="Engineer", description="OPT welcome")
        rows = [job("a","interview","2026-01-02"), job("b","rejected","2026-01-01"),
                job("c","applied","2026-01-01"), job("d","saved","2026-01-03")]
        result = prioritize(rows, date(2026,1,2))
        self.assertEqual([r["key"] for r in result["due"]], ["c","a"])
        self.assertEqual([r["key"] for r in result["opt"]], ["d"])
