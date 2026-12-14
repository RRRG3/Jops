import json
import unittest
from unittest.mock import patch

import yaml

from jobapplier.connectors import boards
from jobapplier.connectors import job_sites
from jobapplier.eligibility import requires_us_citizenship
from jobapplier.models import Company, Job


class _Response:
    def raise_for_status(self):
        return None

    def json(self):
        return {"jobPostingInfo": {
            "jobDescription": "<p>US Government requires US Citizenship as a condition of employment.</p>",
            "location": "USA - Berkeley, MO",
            "postedOn": "Posted Today",
            "jobReqId": "JR123",
            "remoteType": "Onsite Job",
        }}


class _Client:
    def __init__(self):
        self.url = ""

    def get(self, url, **kwargs):
        self.url = url
        return _Response()


class _SmartRecruitersResponse:
    def raise_for_status(self):
        return None

    def json(self):
        return {"jobAd": {"sections": {
            "jobDescription": {"text": "<p>Build data services.</p>"},
            "qualifications": {"text": "<p>U.S. citizenship is required.</p>"},
        }}}


class _SmartRecruitersClient:
    def __init__(self):
        self.url = ""

    def get(self, url, **kwargs):
        self.url = url
        return _SmartRecruitersResponse()


class _BlockedResponse:
    text = "<html><title>Just a moment...</title></html>"

    def raise_for_status(self):
        return None


class _BlockedClient:
    def get(self, url, **kwargs):
        return _BlockedResponse()


class JobSitesTest(unittest.TestCase):
    def test_smartrecruiters_public_url_does_not_use_api_postings_path(self):
        class Response:
            def raise_for_status(self):
                pass

            def json(self):
                return {"totalFound": 1, "content": [{
                    "id": "123", "name": "Software Engineer",
                    "ref": "https://api.smartrecruiters.com/v1/companies/Acme/postings/123",
                }]}

        class Client:
            def get(self, *args, **kwargs):
                return Response()

        jobs = boards.smartrecruiters(Company(name="Acme", ats="smartrecruiters", ats_token="Acme"), Client())
        self.assertEqual(jobs[0].url, "https://jobs.smartrecruiters.com/Acme/123")

    def test_workday_detail_adds_full_description(self):
        company = Company(
            name="Boeing", ats="workday", ats_host="boeing.wd1.myworkdayjobs.com",
            ats_token="boeing", ats_site="EXTERNAL_CAREERS",
        )
        job = Job(
            company="Boeing", title="Associate Software Engineer",
            url="https://boeing.wd1.myworkdayjobs.com/EXTERNAL_CAREERS/job/Test_JR123",
            ats="workday",
        )
        client = _Client()

        boards.workday_detail(company, job, client)

        self.assertIn("requires US Citizenship", job.description)
        self.assertEqual(job.job_id, "JR123")
        self.assertTrue(client.url.endswith("/wday/cxs/boeing/EXTERNAL_CAREERS/job/Test_JR123"))

    def test_smartrecruiters_detail_adds_all_job_ad_sections(self):
        company = Company(name="Acme", ats="smartrecruiters", ats_token="Acme")
        job = Job(
            company="Acme", title="Software Engineer",
            url="https://jobs.smartrecruiters.com/Acme/123", ats="smartrecruiters",
            job_id="123",
        )
        client = _SmartRecruitersClient()

        boards.smartrecruiters_detail(company, job, client)

        self.assertIn("Build data services", job.description)
        self.assertIn("citizenship is required", job.description)
        self.assertTrue(client.url.endswith("/companies/Acme/postings/123"))

    def test_source_links_include_requested_boards(self):
        with open("config.yaml") as fh:
            cfg = yaml.safe_load(fh)

        links = job_sites.source_links(cfg)
        sites = {link["site"] for link in links}

        self.assertIn("Simplify", sites)
        self.assertIn("Handshake", sites)
        self.assertIn("OPTnation", sites)
        self.assertIn("Dice", sites)
        self.assertNotIn("MigrateMate", sites)
        self.assertIn("LinkedIn Jobs", sites)

        queries = {link["query"] for link in links}
        self.assertIn("atlanta software engineer", queries)
        self.assertIn("healthcare data analyst", queries)
        self.assertIn("fintech software engineer", queries)
        self.assertIn("data engineer", queries)

    def test_optnation_public_cards_are_parsed(self):
        html = """
        <div class="job_cent_box">
          <a href="/foo/view-jobid-12345"><h4><b>Entry Level Software Engineer</b></h4></a>
          <p>Company: Acme Tech</p>
          <p>Location: Fremont, CA Posted Aug 24, 2026</p>
          <p>Job Description Python SQL AWS</p>
        </div>
        <div class="job_page_cent_btn"></div>
        """

        jobs = job_sites._optnation(html, {"key": "optnation", "name": "OPTnation"})

        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].company, "Acme Tech")
        self.assertEqual(jobs[0].visa_sponsorship, "likely")
        self.assertIn("optnation.com", jobs[0].url)

    def test_optnation_detail_ignores_recommended_jobs(self):
        html = '''<script type="application/ld+json">{"@type":"JobPosting",
        "title":"Software Developer","description":"Build backend services with Python."}</script>
        <div>Recommended: We welcome F-1 OPT candidates for a different job.</div>'''
        detail = job_sites._optnation_detail_text(html, "Software Developer")
        self.assertEqual(detail, "Build backend services with Python.")
        self.assertNotIn("OPT", detail)

    def test_dice_cards_keep_actual_company(self):
        html = """
        <div data-id="abc" data-job-guid="29f6baab-cef0-486d-a719-8623a4af543f"
             data-testid="job-card" role="article">
          <p data-testid="job-card-company-name">General Matter, Inc.</p>
          <a data-testid="job-search-job-detail-link" href="/job-detail/29f6baab-cef0-486d-a719-8623a4af543f">
            Software Engineer, New Grad
          </a>
          <p class="text-sm font-normal text-foreground-light">Los Angeles, California</p>
          <p class="text-sm font-normal text-foreground-light">Full-time</p>
          <p class="line-clamp-2 h-10">Build Python and SQL systems.</p>
        </div>
        """

        jobs = job_sites._dice(html, {"key": "dice", "name": "Dice"})

        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].company, "General Matter, Inc")
        self.assertEqual(jobs[0].title, "Software Engineer, New Grad")
        self.assertEqual(jobs[0].location, "Los Angeles, California")

    def test_dice_detail_ignores_related_job_descriptions(self):
        html = """
        <div class="job-detail-description-module__hash__jobDescription">
          Current role does not require citizenship.
        </div>
        <div class="related-job">U.S. Citizenship required.</div>
        """

        self.assertEqual(
            job_sites._dice_detail_text(html),
            "Current role does not require citizenship.",
        )

    def test_external_job_is_rejected_when_full_posting_is_blocked(self):
        job = Job(company="Acme", title="Data Engineer", url="https://example.com/job/1")

        self.assertIsNone(job_sites._enrich_public_job(_BlockedClient(), job, "optnation"))

    def test_citizen_required_parenthetical_is_excluded(self):
        self.assertTrue(requires_us_citizenship(
            "U.S. Citizen (required for facility access and government contracts)"
        ))

    def test_open_to_us_citizens_is_excluded(self):
        self.assertTrue(requires_us_citizenship(
            "This remote role is open to US citizens residing in the United States."
        ))

    def test_mandatory_classified_clearance_is_excluded(self):
        self.assertTrue(requires_us_citizenship(
            "Required Qualifications: Active TS/SCI with Polygraph Clearance."
        ))
        self.assertTrue(requires_us_citizenship(
            "Candidates must be able to obtain and maintain a Secret security clearance."
        ))

    def test_preferred_clearance_alone_is_not_excluded(self):
        self.assertFalse(requires_us_citizenship(
            "Preferred Qualifications: Active Secret security clearance."
        ))

    def test_company_cleanup_removes_board_noise(self):
        cleaned = job_sites._clean_company(
            "Cyberix%20Core%20Services Job Summary Cyberix Core Services is seeking..."
        )

        self.assertEqual(cleaned, "Cyberix Core Services")

    def test_migratemate_detail_uses_exact_job_and_split_unicode_text(self):
        description = "<p>Build data pipelines — 2 years of experience.</p>"
        payloads = [
            '1:' + json.dumps({"job": {"id": "wanted", "description": "$23"}}) + "\n",
            f"23:T{len(description.encode('utf-8')):x},",
            description[:12], description[12:],
        ]
        html = "Complete Your Profile to Apply" + "".join(
            f"<script>self.__next_f.push({json.dumps([1, p])})</script>"
            for p in payloads
        )
        detail = job_sites._migratemate_detail_text(html, "wanted")
        self.assertIn("2 years of experience", detail)
        self.assertNotIn("Complete Your Profile", detail)
        self.assertEqual(job_sites._migratemate_detail_text(html, "other"), "")

    def test_migratemate_profile_form_without_description_is_not_a_posting(self):
        class Response:
            text = "<html>Complete Your Profile to Apply. Upload Resume.</html>"

            def raise_for_status(self):
                pass

        class Client:
            def get(self, *args, **kwargs):
                return Response()

        job = Job(company="Example", title="Data Engineer", url="https://example.com", job_id="1")
        self.assertIsNone(job_sites._enrich_public_job(Client(), job, "migratemate"))

    def test_migratemate_fetch_accepts_escaped_flight_without_browser(self):
        payload = "2e:" + json.dumps({"initialHits": [{
            "objectID": "job-escaped", "title": "Data Engineer I",
            "company": "Example Health", "location": "San Jose, California",
        }]})
        html = f"<script>self.__next_f.push({json.dumps([1, payload])})</script>"
        self.assertNotIn('"initialHits"', html)

        class Response:
            text = html

            def raise_for_status(self):
                pass

        class Client:
            def get(self, url):
                return Response()

        src = {"key": "migratemate", "browser_fallback": True,
               "pages": [{"url": "https://migratemate.co/data-engineer-jobs"}]}
        with patch.object(job_sites, "_migratemate_browser_pages") as browser:
            jobs, note = job_sites._fetch_migratemate(Client(), src, 5)
        browser.assert_not_called()
        self.assertEqual(len(jobs), 1)
        self.assertIn("r=data-engineer", jobs[0].url)
        self.assertEqual(note, "public HTML loaded")

    def test_migratemate_next_flight_jobs_are_parsed(self):
        hit = {
            "objectID": "job-123",
            "title": "Data Engineer I",
            "company": "Example Health",
            "location": "San Jose, California",
            "date_posted": "2026-09-17",
            "minimum_years_of_experience": 2,
            "work_location_type": "Hybrid",
            "job_function_tags": ["Data Engineering", "SQL", "Python"],
            "industry_tags": ["Healthcare & Medical Services"],
            "visa_types_sponsored": ["H-1B"],
            "short_description": "Build reliable healthcare data pipelines.",
        }
        payload = "2e:" + json.dumps({"initialHits": [hit], "totalCount": 1})
        html = f"<html><script>self.__next_f.push({json.dumps([1, payload])})</script></html>"

        jobs = job_sites._migratemate(html, {
            "key": "migratemate",
            "name": "MigrateMate",
            "_page_url": "https://migratemate.co/data-engineer-jobs",
        })

        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].company, "Example Health")
        self.assertEqual(jobs[0].location, "San Jose, California")
        self.assertEqual(jobs[0].visa_sponsorship, "likely")
        self.assertIn("/apply/job-123", jobs[0].url)
        self.assertIn("r=data-engineer", jobs[0].url)
        self.assertIn("2 years", jobs[0].description)


if __name__ == "__main__":
    unittest.main()
