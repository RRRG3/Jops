import tempfile
import unittest
from pathlib import Path

from jobapplier.db import Tracker
from jobapplier.models import Job
from jobapplier.work_authorization import opt_fit


class WorkAuthorizationTests(unittest.TestCase):
    def test_opt_acceptance_requires_affirmative_posting_language(self):
        self.assertEqual(opt_fit("We welcome F-1 OPT applicants for this role.")[0], "confirmed")
        self.assertEqual(opt_fit("STEM OPT candidates are eligible to apply.")[0], "confirmed")
        self.assertEqual(opt_fit("Software Engineer-OPT / CPT / STEM OPT Candidates")[0], "confirmed")
        self.assertEqual(opt_fit("Are you currently on F-1 OPT?")[0], "unverified")
        self.assertEqual(opt_fit("Must be authorized to work in the US.")[0], "unverified")

    def test_exclusion_overrides_opt_mention(self):
        self.assertEqual(opt_fit("We cannot hire F-1 OPT candidates for this role.")[0], "excluded")
        self.assertEqual(opt_fit("Applicants must have permanent work authorization.")[0], "excluded")
        self.assertEqual(opt_fit(
            "We will not offer sponsorship for employment status (including H-1B, F1, CPT, OPT, STEM OPT) for this position."
        )[0], "excluded")

    def test_new_job_needs_opt_evidence_even_without_h1b(self):
        with tempfile.TemporaryDirectory() as folder, Tracker(Path(folder) / "jobs.db") as tracker:
            eligible = Job("Example", "Software Engineer", "https://example.com/one",
                           description="We welcome STEM OPT applicants.", visa_sponsorship="not_offered")
            h1b_only = Job("Example", "Software Engineer", "https://example.com/two",
                           description="H-1B sponsorship is available.", visa_sponsorship="offered")
            new, _ = tracker.upsert_jobs([eligible, h1b_only])
            self.assertEqual(new, 1)
            self.assertIsNotNone(tracker.get(eligible.key))
            self.assertIsNone(tracker.get(h1b_only.key))


if __name__ == "__main__":
    unittest.main()
