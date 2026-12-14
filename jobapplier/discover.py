"""Discovery: resolve each company's ATS, pull live postings, score, store."""
from __future__ import annotations

import concurrent.futures as cf
import json
from pathlib import Path
from typing import Any

import certifi
import httpx

from . import ats as ats_mod
from .companies import (
    load_companies, load_companies_json, load_supplemental_companies,
    merge_companies, save_companies,
)
from .connectors import boards, custom, job_sites
from .match import rank
from .models import Company, Job
from .sponsorship import annotate_job

UA = boards.UA

# Upper bound on postings pulled from one company before scoring.
_RAW_SAFETY_LIMIT = 3000


def _client(timeout: float) -> httpx.Client:
    return httpx.Client(
        headers={"User-Agent": UA, "Accept": "application/json, text/html;q=0.9"},
        timeout=timeout,
        follow_redirects=True,
        verify=certifi.where(),
    )


def resolve_companies(cfg: dict, refresh: bool = False, progress=None) -> list[Company]:
    """Load companies and stamp each with its detected ATS, caching to JSON."""
    cache = Path(cfg["storage"]["companies_json"])
    extra = load_supplemental_companies(cfg["sources"].get("supplemental_companies_csv", ""))
    if cache.exists() and not refresh:
        return merge_companies(load_companies_json(cache), extra)
    seed = Path(cfg["sources"].get("companies_seed_json", ""))
    if not refresh and not Path(cfg["sources"]["companies_xlsx"]).is_file() and seed.is_file():
        companies = merge_companies(load_companies_json(seed), extra)
        save_companies(companies, cache)
        return companies

    try:
        base = load_companies(cfg["sources"]["companies_xlsx"], cfg["sources"].get("companies_sheet"))
    except FileNotFoundError:
        if seed.is_file():
            base = load_companies_json(seed)
        elif cache.exists():
            base = load_companies_json(cache)
        else:
            raise
    companies = merge_companies(base, extra)
    timeout = cfg["discovery"]["timeout_seconds"]

    def work(c: Company) -> Company:
        with _client(timeout) as client:
            try:
                return ats_mod.detect(c, client)
            except Exception:
                c.ats = "custom"
                return c

    with cf.ThreadPoolExecutor(max_workers=cfg["discovery"]["concurrency"]) as pool:
        futures = {pool.submit(work, c): c for c in companies}
        out = []
        for fut in cf.as_completed(futures):
            c = fut.result()
            out.append(c)
            if progress:
                progress(c)

    out.sort(key=lambda c: c.name)
    save_companies(out, cache)
    return out


def fetch_company_jobs(company: Company, cfg: dict) -> tuple[list[Job], str]:
    """Pull postings for one company. Returns (jobs, status message)."""
    timeout = cfg["discovery"]["timeout_seconds"]
    queries = cfg["discovery"]["search_queries"]
    cap = int(cfg["discovery"].get("max_jobs_per_company", _RAW_SAFETY_LIMIT))

    with _client(timeout) as client:
        try:
            if company.ats in boards.REGISTRY:
                fn = boards.REGISTRY[company.ats]
                if company.ats == "workday":
                    jobs: list[Job] = []
                    seen: set[str] = set()
                    for q in queries:
                        for j in fn(company, client, search=q):
                            if j.key not in seen:
                                seen.add(j.key)
                                jobs.append(j)
                        if len(jobs) >= cap:
                            break
                else:
                    jobs = fn(company, client)
            elif company.ats in custom.REGISTRY:
                jobs = custom.REGISTRY[company.ats](company, client, queries, limit=cap)
            else:
                return [], f"no connector for ats={company.ats!r} - use `manual` links"
        except Exception as exc:
            return [], f"{type(exc).__name__}: {exc}"

    jobs = [annotate_job(j, company, cfg) for j in jobs]

    # Deliberately NOT truncated to `cap` here: the cap limits how many jobs
    # we act on, and applying it before scoring would throw away good matches
    # purely because of the order the board returned them.
    return jobs[:_RAW_SAFETY_LIMIT], f"{len(jobs)} raw postings"


def rank_with_details(jobs: list[Job], cfg: dict, profile: dict,
                      companies: list[Company]) -> list[Job]:
    """Score jobs, enrich detail-only ATS matches, then score definitively."""
    preliminary = rank(jobs, cfg, profile)
    company_by_name = {company.name: company for company in companies}
    targets = [
        job for job in preliminary
        if job.ats in {"workday", "smartrecruiters"}
        and not job.description and job.company in company_by_name
    ]

    def enrich(job: Job) -> Job:
        company = company_by_name[job.company]
        try:
            with _client(cfg["discovery"]["timeout_seconds"]) as client:
                if job.ats == "workday":
                    boards.workday_detail(company, job, client)
                else:
                    boards.smartrecruiters_detail(company, job, client)
                annotate_job(job, company, cfg)
        except Exception:
            # Leave the description empty. Unverified matches are held out and
            # retried on the next discovery run.
            pass
        return job

    if targets:
        with cf.ThreadPoolExecutor(max_workers=cfg["discovery"]["concurrency"]) as pool:
            list(pool.map(enrich, targets))
    verified = [
        job for job in preliminary
        if job.ats not in {"workday", "smartrecruiters"} or job.description
    ]
    return rank(verified, cfg, profile)


def discover(cfg: dict, profile: dict, companies: list[Company],
             progress=None) -> tuple[list[Job], list[dict[str, Any]]]:
    """Fan out across companies, then rank everything collected."""
    all_jobs: list[Job] = []
    report: list[dict[str, Any]] = []

    with cf.ThreadPoolExecutor(max_workers=cfg["discovery"]["concurrency"]) as pool:
        futures = {pool.submit(fetch_company_jobs, c, cfg): c for c in companies}
        for fut in cf.as_completed(futures):
            company = futures[fut]
            try:
                jobs, msg = fut.result()
            except Exception as exc:
                jobs, msg = [], f"{type(exc).__name__}: {exc}"
            all_jobs.extend(jobs)
            entry = {"company": company.name, "ats": company.ats, "raw": len(jobs), "note": msg}
            report.append(entry)
            if progress:
                progress(entry)

    external_jobs, external_report = job_sites.fetch_jobs(cfg)
    all_jobs.extend(external_jobs)
    for src in external_report:
        entry = {
            "company": src["site"],
            "ats": f"external:{src['mode']}",
            "raw": int(src.get("raw", 0)),
            "note": src.get("note", ""),
        }
        report.append(entry)
        if progress:
            progress(entry)

    ranked = rank_with_details(all_jobs, cfg, profile, companies)
    return ranked, report


def manual_links(companies: list[Company], cfg: dict) -> list[dict[str, str]]:
    """Pre-filtered search URLs for portals with no usable API."""
    out = []
    queries = cfg["discovery"]["search_queries"]
    for c in companies:
        if c.ats in boards.REGISTRY or c.ats in custom.REGISTRY:
            continue
        for query in queries:
            out.append({
                "company": c.name,
                "sector": c.sector,
                "ats": c.ats,
                "query": query,
                "portal": c.portal,
                "search_url": custom.manual_search_url(c, query),
            })
    for link in job_sites.source_links(cfg):
        if link["mode"] == "scrape":
            continue
        out.append({
            "company": link["site"],
            "sector": "External job board",
            "ats": f"external:{link['mode']}",
            "query": link["query"],
            "portal": link["url"].split("?", 1)[0],
            "search_url": link["url"],
            "profile_url": link.get("profile_url", ""),
        })
    return sorted(out, key=lambda d: (d["company"], d["query"]))


def save_jobs(jobs: list[Job], path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps([j.to_dict() for j in jobs], indent=2))
    return p
