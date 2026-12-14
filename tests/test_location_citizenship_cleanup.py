import json
import unittest

from jobapplier.cli import load_cfg
from jobapplier.connectors.job_sites import _migratemate
from jobapplier.eligibility import explicit_us_citizenship_required, requires_us_citizenship
from jobapplier.match import rank
from jobapplier.models import Job
from scripts.prune_location_citizenship_jobs import exclusion_reason


class LocationCitizenshipCleanupTests(unittest.TestCase):
    def setUp(self):
        self.cfg = load_cfg("config.yaml")

    def test_real_citizenship_requirements(self):
        for text in (
            "Federal requirements mandate that all personnel be United States citizens.",
            "Contract mandates that all Workday personnel working on the contracts be United States citizens (naturalized or native).",
            "You must be a citizen of the United States.",
            "US Citizenship: Yes",
            "Must be a <strong>U.S. citizen</strong>.",
        ):
            with self.subTest(text=text):
                self.assertTrue(explicit_us_citizenship_required(text))
                self.assertTrue(requires_us_citizenship(text))

    def test_alternatives_and_negations_survive(self):
        for text in (
            "Open to U.S. citizens or permanent residents.",
            "Candidates must be a U.S. citizen or national, permanent resident, refugee, or asylee.",
            "US citizenship or permanent residency is not required.",
            "US citizenship is not required.",
            "We consider all applicants regardless of citizenship status.",
            "Secret clearance required.",
        ):
            with self.subTest(text=text):
                self.assertFalse(explicit_us_citizenship_required(text))

    def test_bad_state_abbreviations_do_not_pass_discovery(self):
        for location in ("Montreal, QC", "Ottawa, ON", "Paris, France", "London, UK", "Remote"):
            with self.subTest(location=location):
                job = Job("Example", "Software Engineer I", "https://example.com/jobs/1", location=location)
                self.assertEqual(rank([job], self.cfg, {}), [])

    def test_valid_us_locations_survive(self):
        for location in ("Denver, CO", "San Jose, CA", "US-CA-Menlo Park", "Remote, United States"):
            with self.subTest(location=location):
                job = Job("Example", "Software Engineer I", "https://example.com/jobs/1", location=location)
                self.assertEqual(len(rank([job], self.cfg, {})), 1)

    def test_cleanup_does_not_delete_unknown_or_non_citizen_alternatives(self):
        row = dict(company="Example", title="Software Engineer", url="https://example.com/job", location="")
        self.assertEqual(exclusion_reason(row, self.cfg), "")
        row.update(location="Seattle, WA", description="Open to US citizens or permanent residents.")
        self.assertEqual(exclusion_reason(row, self.cfg), "")
        row.update(location="Toronto, Canada")
        self.assertIn("non-US location", exclusion_reason(row, self.cfg))
        row.update(location="Seattle, WA", description="Mandates that all personnel be United States citizens.")
        self.assertIn("citizenship", exclusion_reason(row, self.cfg))

    def test_explicit_canadian_heading_overrides_generic_us_label(self):
        title = "Associate, Software Engineer, New Grad Card Expansion"
        description = title + " 161 Bay Street (93021), Canada, Toronto,Toronto, Ontario," + title
        job = Job("Capital One - CA", title, "https://example.com/job", location="United States", description=description)
        self.assertEqual(rank([job], self.cfg, {}), [])
        row = dict(company=job.company, title=title, url=job.url, location=job.location, description=description)
        self.assertIn("non-US location", exclusion_reason(row, self.cfg))

    def test_foreign_office_mentions_do_not_override_a_us_job(self):
        for description in ("Our company has offices in Toronto, Ontario and Seattle.", "Join a US team that works with our Canada office."):
            job = Job("Example", "Software Engineer I", "https://example.com/job", location="United States", description=description)
            self.assertEqual(len(rank([job], self.cfg, {})), 1)

    def test_migratemate_ignores_only_the_known_test_company(self):
        hits = [dict(objectID=str(i), company=company, title="Software Engineer", location="San Francisco, California")
                for i, company in enumerate(("Smart Apply Test Company", "Testlio"))]
        page = '<script>self.__next_f.push(' + json.dumps([1, json.dumps({"initialHits": hits})]) + ')</script>'
        jobs = _migratemate(page, {"search_url": "https://migratemate.co/software-engineer-jobs", "key": "migratemate"})
        self.assertEqual([job.company for job in jobs], ["Testlio"])


if __name__ == "__main__":
    unittest.main()
