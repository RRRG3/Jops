from pathlib import Path
import json
import unittest

import yaml

from jobapplier.match import rank, score_job
from jobapplier.models import Company, Job
from jobapplier.sponsorship import annotate_job


ROOT = Path(__file__).resolve().parents[1]


def load_cfg_profile():
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text())
    profile = json.loads((ROOT / "profile/profile.example.json").read_text())
    return cfg, profile


class MatchAndSponsorshipTest(unittest.TestCase):
    def test_new_grad_sde_role_is_kept(self):
        cfg, profile = load_cfg_profile()
        job = Job(
            company="Example",
            title="Software Development Engineer I, New Grad",
            url="https://example.com/jobs/1",
            location="Atlanta, GA, United States",
            description="Build backend APIs with Java, Python, SQL, AWS, and Docker.",
        )

        ranked = rank([job], cfg, profile)

        self.assertEqual(len(ranked), 1)
        self.assertIn("family=swe_newgrad", ranked[0].reasons)

    def test_more_than_four_years_is_excluded(self):
        cfg, profile = load_cfg_profile()
        four_year = Job(
            company="Example",
            title="Backend Software Engineer I",
            url="https://example.com/jobs/2",
            location="Remote, United States",
            description="Requires 4 years of experience with Python and SQL.",
        )
        five_year = Job(
            company="Example",
            title="Backend Software Engineer II",
            url="https://example.com/jobs/3",
            location="Remote, United States",
            description="Requires 5 years of experience with Python and SQL.",
        )

        ranked = rank([four_year, five_year], cfg, profile)

        self.assertEqual([job.url for job in ranked], [four_year.url])
        self.assertIn("maximum 4", five_year.reasons[0])

    def test_senior_abbreviated_title_is_dropped(self):
        cfg, profile = load_cfg_profile()
        job = Job(
            company="Example",
            title="Sr Software Engineer, Infrastructure",
            url="https://example.com/jobs/6",
            location="San Francisco, CA",
            description="Build distributed systems with Python and SQL.",
        )

        ranked = rank([job], cfg, profile)

        self.assertEqual(ranked, [])

    def test_remote_only_without_us_signal_is_dropped(self):
        cfg, profile = load_cfg_profile()
        vague_remote = Job(
            company="Example",
            title="Software Engineer I",
            url="https://example.com/jobs/7",
            location="Remote",
            description="Build Python APIs.",
        )
        us_remote = Job(
            company="Example",
            title="Software Engineer I",
            url="https://example.com/jobs/8",
            location="Remote, United States",
            description="Build Python APIs.",
        )

        ranked = rank([vague_remote, us_remote], cfg, profile)

        self.assertEqual([j.url for j in ranked], [us_remote.url])

    def test_explicit_us_citizenship_requirement_is_dropped(self):
        cfg, profile = load_cfg_profile()
        job = Job(
            company="Example",
            title="Software Engineer I",
            url="https://example.com/jobs/citizen-only",
            location="Arlington, VA",
            description="The candidate selected must be a U.S. citizen.",
        )

        self.assertEqual(rank([job], cfg, profile), [])
        self.assertIn("requires U.S. citizenship", job.reasons[0])

    def test_export_control_alternatives_are_not_citizenship_only(self):
        cfg, profile = load_cfg_profile()
        job = Job(
            company="Example",
            title="Software Engineer I",
            url="https://example.com/jobs/export-control",
            location="Seattle, WA",
            description=(
                "Candidates must be a U.S. citizen or national, U.S. permanent resident, "
                "refugee, or asylee. Build Python services."
            ),
        )

        self.assertEqual(len(rank([job], cfg, profile)), 1)

    def test_clearance_citizenship_is_not_hidden_by_export_control_alternatives(self):
        cfg, profile = load_cfg_profile()
        job = Job(
            company="Example Defense",
            title="Associate Software Engineer",
            url="https://example.com/jobs/clearance",
            location="Berkeley, MO",
            description=(
                "This position requires the ability to obtain a US Security Clearance "
                "for which the US Government requires US Citizenship as a condition of employment. "
                "Separately, U.S. Person includes U.S. Citizen, U.S. National, lawful permanent "
                "resident, refugee, or asylee."
            ),
        )

        self.assertEqual(rank([job], cfg, profile), [])
        self.assertIn("requires U.S. citizenship", job.reasons[0])

    def test_explicit_not_required_wording_is_kept(self):
        cfg, profile = load_cfg_profile()
        job = Job(
            company="Example",
            title="Data Engineer",
            url="https://example.com/jobs/no-citizenship-rule",
            location="Remote, United States",
            description=(
                "Must reside in the United States and be authorized to work. "
                "U.S. citizenship or permanent residency is not required."
            ),
        )

        self.assertEqual(len(rank([job], cfg, profile)), 1)

    def test_job_specific_no_sponsorship_overrides_company_history(self):
        cfg, _ = load_cfg_profile()
        company = Company(
            name="Known Sponsor",
            sponsorship_evidence="Public H-1B sponsorship evidence",
        )
        job = Job(
            company=company.name,
            title="Software Engineer I",
            url="https://example.com/jobs/4",
            location="San Jose, CA",
            description="We are unable to provide visa sponsorship for this role.",
        )

        annotate_job(job, company, cfg)

        self.assertEqual(job.visa_sponsorship, "not_offered")

    def test_company_sponsor_history_labels_unknown_posting_as_likely(self):
        cfg, _ = load_cfg_profile()
        company = Company(
            name="Known Sponsor",
            sponsorship_evidence="Public H-1B sponsorship evidence",
        )
        job = Job(
            company=company.name,
            title="Data Engineer",
            url="https://example.com/jobs/5",
            location="Remote, United States",
            description="Build ETL pipelines with SQL and Python.",
        )

        annotate_job(job, company, cfg)

        self.assertEqual(job.visa_sponsorship, "likely")

    def test_clearance_sponsorship_is_not_visa_sponsorship(self):
        company = Company(name="Example")
        job = Job(
            company="Example", title="Software Engineer", url="https://example.com/job",
            location="Herndon, VA",
            description=("The selected candidate must obtain and maintain a security "
                         "clearance at the TS/SCI with polygraph level. The candidate "
                         "will be sponsored for a commensurate clearance."),
        )
        self.assertEqual(rank([job], *load_cfg_profile()), [])
        annotate_job(job, company)
        self.assertEqual(job.visa_sponsorship, "unknown")


if __name__ == "__main__":
    unittest.main()
