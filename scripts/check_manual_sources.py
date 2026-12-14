"""Check public manual job sources; import only verified H-1B-eligible postings.

Search pages that load without a parseable posting count as partial coverage.
Login challenges, denied requests, and network failures remain unverified.
"""
from __future__ import annotations

import html
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from urllib.parse import quote_plus, urljoin
from zoneinfo import ZoneInfo

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from jobapplier.cli import load_cfg, load_profile
from jobapplier.connectors import boards, custom, job_sites
from jobapplier.db import Tracker
from jobapplier.discover import resolve_companies
from jobapplier.eligibility import requires_us_citizenship
from jobapplier.match import _years_required, rank
from jobapplier.models import Company, Job
from jobapplier.sponsorship import annotate_job
from jobapplier.work_authorization import opt_fit

QUERIES = (
    "software engineer", "data engineer", "data analyst",
    "machine learning engineer", "cloud engineer", "new grad",
)
ROLE = re.compile(r"software|developer|data engineer|data analyst|analytics|machine learning|cloud|AI engineer", re.I)
DETAIL_URL = re.compile(r"/jobs?/|/position/|/results/\d|/details/\d|job-detail/", re.I)
H1B_OFFER = re.compile(
    r"\b(?:we|our company|the company)\s+(?:will\s+)?sponsor(?:s)?\s+(?:work\s+)?visas?.{0,100}h-?1b|"
    r"\b(?:we|our company|the company)\s+(?:will|can)\s+sponsor.{0,100}h-?1b|"
    r"\bh-?1b\s+sponsorship\s+(?:is|will be)\s+(?:available|provided|offered)|"
    r"\bvisa\s+sponsorship\s+(?:is|will be)\s+(?:available|provided|offered).{0,100}h-?1b",
    re.I,
)


def clean(value: object) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", str(value or "")))).strip()


def job_objects(value: object):
    if isinstance(value, list):
        for item in value:
            yield from job_objects(item)
    elif isinstance(value, dict):
        if "JobPosting" in str(value.get("@type", "")):
            yield value
        for item in value.values():
            if isinstance(item, (dict, list)):
                yield from job_objects(item)


def us_locations(posting: dict) -> list[str]:
    raw = posting.get("jobLocation") or posting.get("applicantLocationRequirements") or []
    places = raw if isinstance(raw, list) else [raw]
    locations = []
    for place in places:
        if not isinstance(place, dict):
            continue
        address = place.get("address") or place
        if not isinstance(address, dict):
            continue
        country = address.get("addressCountry") or address.get("name") or ""
        if isinstance(country, dict):
            country = country.get("name", "")
        if country in {"US", "USA", "United States", "United States of America"}:
            locations.append(", ".join(filter(None, (
                address.get("addressLocality"), address.get("addressRegion"), "United States"
            ))))
    return locations


def parse_postings(response: httpx.Response, companies: dict[str, Company], cfg: dict, today: str) -> list[Job]:
    found = []
    scripts = re.findall(r"<script[^>]*application/ld\+json[^>]*>(.*?)</script>", response.text, re.I | re.S)
    for script in scripts:
        try:
            data = json.loads(script.strip())
        except ValueError:
            continue
        for posting in job_objects(data):
            locations = us_locations(posting)
            organization = posting.get("hiringOrganization") or {}
            organization = organization.get("name", "") if isinstance(organization, dict) else str(organization)
            title = clean(posting.get("title"))
            valid = str(posting.get("validThrough") or "")[:10]
            if not (locations and organization and title and ROLE.search(title)) or (valid and valid < today):
                continue
            description = " ".join(clean(posting.get(key)) for key in (
                "description", "qualifications", "experienceRequirements", "responsibilities"
            ))
            if len(description) < 220 or requires_us_citizenship(title + " " + description):
                continue
            job = Job(clean(organization), title, urljoin(str(response.url), posting.get("url") or str(response.url)),
                      "; ".join(locations), "public", description=description)
            years = _years_required(job)
            if years is not None and years >= 5:
                continue
            annotate_job(job, companies.get(job.company, Company(job.company)), cfg)
            if job.visa_sponsorship != "not_offered" and H1B_OFFER.search(description):
                job.visa_sponsorship = "offered"
                job.visa_notes = "Public job posting expressly offers H-1B sponsorship."
            found.append(job)
    return found


def fetch(client: httpx.Client, url: str):
    try:
        response = client.get(url)
        if response.status_code != 200:
            return None, f"HTTP {response.status_code}"
        if re.search(r"/login\b|/signin\b|/authwall", str(response.url)) or job_sites._is_blocked(response.text):
            return None, "sign-in or access challenge"
        return response, "page loaded"
    except Exception as exc:
        return None, f"{type(exc).__name__}: {str(exc)[:100]}"


def check_source(item, companies: dict[str, Company], cfg: dict, today: str):
    name, urls = item
    searches, details, candidates = [], [], {}
    seen_detail = set()
    with httpx.Client(timeout=10, follow_redirects=True, headers={"User-Agent": boards.UA}) as client:
        for url in dict.fromkeys(urls):
            response, note = fetch(client, url)
            searches.append([url, note])
            if response is None:
                continue
            for job in parse_postings(response, companies, cfg, today):
                candidates[job.key] = job
            parser = job_sites.LinkExtractor()
            parser.feed(response.text)
            for label, href in parser.links:
                if len(details) >= 12:
                    break
                if not href or href.startswith(("#", "javascript:")):
                    continue
                detail_url = urljoin(str(response.url), href)
                if (detail_url in seen_detail or not DETAIL_URL.search(detail_url)
                        or not ROLE.search(label + " " + href)
                        or re.search(r"\b(?:senior|staff|principal|manager|internship)\b", label, re.I)):
                    continue
                seen_detail.add(detail_url)
                detail, detail_note = fetch(client, detail_url)
                jobs = parse_postings(detail, companies, cfg, today) if detail is not None else []
                for job in jobs:
                    candidates[job.key] = job
                details.append([detail_url, ("verified US posting" if jobs else "detail opened; eligibility unverified")
                                if detail is not None else detail_note])
    return name, {
        "searches": searches, "details": details,
        "candidates": [job.to_dict() for job in candidates.values()],
    }, list(candidates.values())


def main():
    cfg = load_cfg(str(ROOT / "config.yaml"))
    profile = load_profile(cfg)
    today = os.getenv("JOBAPPLIER_RUN_DATE") or datetime.now(ZoneInfo("America/Los_Angeles")).date().isoformat()
    companies = {company.name: company for company in resolve_companies(cfg)}
    registry = boards.REGISTRY.keys() | custom.REGISTRY.keys()
    targets = {name: [custom.manual_search_url(company, query) for query in QUERIES]
               for name, company in companies.items() if company.ats not in registry or company.ats == "microsoft"}
    automatic_path = ROOT / "data" / f"automatic_source_checks_{today}.json"
    if automatic_path.exists():
        for result in json.loads(automatic_path.read_text()):
            name = result["company"]
            if name in companies and not result.get("raw") and name not in targets:
                targets[name] = [custom.manual_search_url(companies[name], query) for query in QUERIES]
    for source in cfg.get("external_job_sites", {}).get("sources", []):
        if source.get("mode") == "manual":
            targets[source["name"]] = [source["search_url"].format(q=quote_plus(query)) for query in QUERIES]
    targets.setdefault("Handshake", []).append("https://joinhandshake.com/find-jobs/role/software-engineering/")
    targets.setdefault("FrogHire", []).extend(
        "https://www.froghire.ai/jobs/" + role for role in
        ("software-engineering", "backend-engineering", "data-engineering", "machine-learning")
    )
    targets.setdefault("Jobright", []).append(
        "https://jobright.ai/jobs/software-engineering%2C-new-grad-jobs-in-san-francisco%2C-ca"
    )
    targets.setdefault("United OPT", []).append("https://www.unitedopt.com/public/jobcate/9")
    with ThreadPoolExecutor(max_workers=15) as pool:
        results = list(pool.map(lambda item: check_source(item, companies, cfg, today), targets.items()))
    eligible = [job for _, _, jobs in results for job in jobs
                if opt_fit(f"{job.title} {job.description}")[0] == "confirmed"]
    ranked = rank(eligible, cfg, profile)
    with Tracker(cfg["storage"]["db"]) as tracker:
        new, refreshed = tracker.upsert_jobs(ranked)
    report = {name: detail for name, detail, _ in results}
    out = ROOT / "outputs" / "01a062f0-4464-75f0-9a5e-de60e492a9a1" / f"manual_source_checks_{today}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2))
    print(f"Manual sources: {len(report)} checked, {sum(any(s == 'page loaded' for _, s in d['searches']) for d in report.values())} with public pages, "
          f"{sum(len(d['candidates']) for d in report.values())} US candidates, {new} OPT-confirmed new jobs, {refreshed} refreshed.")


if __name__ == "__main__":
    main()
