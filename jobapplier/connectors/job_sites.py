"""External job-site discovery.

The company ATS connectors are the primary source because they usually expose
stable public APIs. This module adds job-board sources requested by the user.
Only pages that return public HTML are scraped; login/challenge-heavy sites are
exported as filtered links for manual review.
"""
from __future__ import annotations

import concurrent.futures as cf
import html
import json
import re
from html.parser import HTMLParser
from urllib.parse import quote_plus, unquote_plus, urljoin, urlparse

import httpx
import certifi

from ..models import Company, Job
from ..sponsorship import annotate_job
from .boards import UA

_TAG = re.compile(r"<[^>]+>")
_SPACE = re.compile(r"\s+")
_JOB_LINK_HINT = re.compile(
    r"/job-detail/|view-jobid-|/jobs/|/job/|job[-_ ]?id|start-apply",
    re.I,
)


def _clean(raw: str | None) -> str:
    text = html.unescape(_TAG.sub(" ", raw or ""))
    return _SPACE.sub(" ", text).strip()


def _clean_company(raw: str | None, default: str = "") -> str:
    text = _clean(unquote_plus(raw or ""))
    for marker in (
        "... Save Job Email",
        " Save Job Email",
        " Job Summary",
        " Job Description",
        " Job Title:",
        " Experience:",
        " About the Role",
        " About Us",
    ):
        if marker in text:
            text = text.split(marker, 1)[0]
    return text.strip(" .,-") or default


def _is_blocked(text: str) -> bool:
    low = text[:3000].lower()
    return any(
        marker in low
        for marker in (
            "just a moment",
            "enable javascript and cookies",
            "captcha",
            "cf_chl",
            "access denied",
            "unusual traffic",
        )
    )


class LinkExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self._href = ""
        self._text: list[str] = []
        self.links: list[tuple[str, str]] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._href = dict(attrs).get("href", "")
            self._text = []

    def handle_data(self, data):
        if self._href:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._href:
            text = _SPACE.sub(" ", " ".join(self._text)).strip()
            if text:
                self.links.append((text, self._href))
            self._href = ""
            self._text = []


def source_links(cfg: dict) -> list[dict[str, str]]:
    """All configured external source links, one row per site/query."""
    ext = cfg.get("external_job_sites", {})
    queries = _external_queries(cfg)
    limit = int(ext.get("max_queries_per_site", len(queries)))
    out: list[dict[str, str]] = []
    for src in ext.get("sources", []):
        pages = src.get("pages", [])
        if pages:
            for page in pages:
                if isinstance(page, str):
                    page = {"url": page, "label": page}
                url = page.get("url", "")
                if not url:
                    continue
                out.append({
                    "site": src.get("name", src.get("key", "")),
                    "key": src.get("key", ""),
                    "mode": src.get("mode", "manual"),
                    "query": page.get("label", url),
                    "url": url,
                    "note": src.get("note", ""),
                    "profile_url": src.get("profile_url", ""),
                })
            continue
        template = src.get("search_url", "")
        if not template:
            continue
        for query in queries[:limit]:
            out.append({
                "site": src.get("name", src.get("key", "")),
                "key": src.get("key", ""),
                "mode": src.get("mode", "manual"),
                "query": query,
                "url": template.format(q=quote_plus(query)),
                "note": src.get("note", ""),
                "profile_url": src.get("profile_url", ""),
            })
    return out


def _external_queries(cfg: dict) -> list[str]:
    discovery = cfg.get("discovery", {})
    seen: set[str] = set()
    out: list[str] = []
    for query in discovery.get("search_queries", []) + discovery.get("extra_search_queries", []):
        q = str(query).strip()
        if q and q.lower() not in seen:
            seen.add(q.lower())
            out.append(q)
    return out


def verification_links(company: str, cfg: dict) -> list[dict[str, str]]:
    out = []
    for src in cfg.get("sponsorship_verification", {}).get("sources", []):
        template = src.get("search_url", "")
        if template:
            out.append({
                "site": src.get("name", src.get("key", "")),
                "company": company,
                "url": template.format(company=quote_plus(company)),
            })
    return out


def _optnation(html_text: str, src: dict) -> list[Job]:
    jobs: list[Job] = []
    blocks = re.findall(
        r'<div class="job_cent_box">.*?(?=<div class="job_cent_box"|<div class="job_page_cent_btn")',
        html_text,
        re.S,
    )
    for block in blocks:
        url_m = re.search(r'href="([^"]*view-jobid-[^"]+)"', block)
        title_m = re.search(r"<h4>\s*<b>(.*?)</b>", block, re.S)
        if not (url_m and title_m):
            continue
        url = urljoin("https://www.optnation.com/", html.unescape(url_m.group(1)))
        title = _clean(title_m.group(1))
        text = _clean(block)
        company_m = re.search(r"Company:\s*(.*?)(?:\s+Location:|\s+Posted|Job Description|Keyskills|$)", text, re.I)
        recruiter_m = re.search(r'title="([^"]+)">All Jobs by this Recruiter', block, re.I)
        loc_m = re.search(r"Location:\s*([^|]+?)(?:Posted|Job Description|Keyskills|$)", text, re.I)
        posted_m = re.search(r"Posted\s+([A-Za-z]{3,9}\s+\d{1,2},\s+\d{4})", text)
        company = _clean_company(
            company_m.group(1) if company_m else (recruiter_m.group(1) if recruiter_m else ""),
            src.get("name", "OPTnation"),
        )
        if company == src.get("name", "OPTnation") and recruiter_m:
            company = _clean_company(recruiter_m.group(1), src.get("name", "OPTnation"))
        loc = loc_m.group(1).strip(" .") if loc_m else "United States"
        job = Job(
            company=company,
            title=title,
            url=url,
            location=loc or "United States",
            ats=src.get("key", "optnation"),
            job_id=url.rsplit("-", 1)[-1],
            posted_at=posted_m.group(1) if posted_m else "",
            description=text,
        )
        annotate_job(job, Company(name=company), {})
        if job.visa_sponsorship == "unknown":
            job.visa_sponsorship = "likely"
            job.visa_notes = "listed on OPTnation, an OPT/CPT/H-1B-focused job board"
        jobs.append(job)
    return jobs


def _card_blocks(html_text: str, marker: str) -> list[str]:
    starts = [m.start() for m in re.finditer(re.escape(marker), html_text)]
    blocks: list[str] = []
    for i, start in enumerate(starts):
        end = starts[i + 1] if i + 1 < len(starts) else len(html_text)
        blocks.append(html_text[start:end])
    return blocks


def _first_match(pattern: str, text: str, default: str = "") -> str:
    m = re.search(pattern, text, re.S | re.I)
    return _clean(m.group(1)) if m else default


def _dice(html_text: str, src: dict) -> list[Job]:
    jobs: list[Job] = []
    for block in _card_blocks(html_text, 'data-job-guid="'):
        guid = _first_match(r'data-job-guid="([^"]+)"', block)
        title = _first_match(r'data-testid="job-search-job-detail-link"[^>]*>(.*?)</a>', block)
        if not (guid and title):
            continue
        company = _first_match(r'data-testid="job-card-company-name"[^>]*>(.*?)</p>', block)
        if not company:
            company = _first_match(r"companyname=([^\"&]+)", block, src.get("name", "Dice"))
        company = _clean_company(company, src.get("name", "Dice"))
        location = _first_match(
            r'data-testid="job-search-job-detail-link"[^>]*>.*?</a>.*?'
            r'<p class="text-sm font-normal text-foreground-light">(.*?)</p>',
            block,
            "United States",
        )
        posted = _first_match(r'<p class="text-sm font-normal text-foreground-light">(?:.*?)</p>.*?'
                              r'<p class="text-sm font-normal text-foreground-light">(Today|Yesterday|\d+\s+days?\s+ago)</p>',
                              block)
        description = _first_match(r'<p class="line-clamp-2[^"]*"[^>]*>(.*?)</p>', block)
        url = urljoin("https://www.dice.com/", f"/job-detail/{guid}")
        job = Job(
            company=company,
            title=title,
            url=url,
            location=location,
            ats=src.get("key", "dice"),
            job_id=guid,
            posted_at=posted,
            description=description or title,
        )
        annotate_job(job, Company(name=company), {})
        jobs.append(job)
    return jobs


class _DiceDescriptionParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.depth = 0
        self.target_depth: int | None = None
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs):
        if tag == "div":
            self.depth += 1
            classes = dict(attrs).get("class", "")
            if self.target_depth is None and "jobDescription" in classes:
                self.target_depth = self.depth
        elif self.target_depth is not None and tag in {"br", "p", "li", "ul"}:
            self.parts.append(" ")

    def handle_endtag(self, tag: str):
        if tag != "div":
            return
        if self.target_depth == self.depth:
            self.target_depth = None
        self.depth = max(0, self.depth - 1)

    def handle_data(self, data: str):
        if self.target_depth is not None:
            self.parts.append(data)


def _dice_detail_text(html_text: str) -> str:
    parser = _DiceDescriptionParser()
    parser.feed(html_text)
    return _clean(" ".join(parser.parts))


def _optnation_detail_text(html_text: str, title: str) -> str:
    """Use only this posting's structured description, not nearby job cards."""
    for script in re.findall(
        r'<script\b[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
        html_text, re.S | re.I,
    ):
        try:
            # OPTnation emits raw newlines inside its JSON-LD description.
            payload = json.loads(script.strip(), strict=False)
        except (ValueError, TypeError):
            continue
        records = payload if isinstance(payload, list) else [payload]
        for record in records:
            if not isinstance(record, dict):
                continue
            candidates = record.get("@graph", [record])
            for candidate in candidates if isinstance(candidates, list) else [candidates]:
                if not isinstance(candidate, dict) or "JobPosting" not in str(candidate.get("@type", "")):
                    continue
                if _clean(candidate.get("title", "")).casefold() != title.casefold():
                    continue
                return _clean(str(candidate.get("description") or ""))
    return ""


def _enrich_public_job(client: httpx.Client, job: Job, source_key: str) -> Job | None:
    """Return a job only after its current full posting text is available."""
    try:
        response = client.get(job.url, headers={"Accept": "text/html,application/xhtml+xml"})
        response.raise_for_status()
        if _is_blocked(response.text):
            return None
        if source_key == "migratemate":
            detail = _migratemate_detail_text(response.text, job.job_id)
        elif source_key == "optnation":
            detail = _optnation_detail_text(response.text, job.title)
        else:
            detail = _dice_detail_text(response.text) if source_key == "dice" else _clean(response.text)
        if detail:
            job.description = (f"{job.title} {detail}" if source_key == "optnation"
                               else f"{job.description} {detail}").strip()[:100000]
            return job
    except Exception:
        pass
    return None


def _next_flight_payloads(html_text: str) -> list[str]:
    """Decode Next.js React Flight payloads embedded in server-rendered HTML."""
    payloads: list[str] = []
    scripts = re.findall(r"<script\b[^>]*>(.*?)</script>", html_text, re.S | re.I)
    prefix = "self.__next_f.push("
    for script in scripts:
        raw = html.unescape(script).strip()
        if not raw.startswith(prefix) or not raw.endswith(")"):
            continue
        try:
            item = json.loads(raw[len(prefix):-1])
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(item, list) and len(item) > 1 and isinstance(item[1], str):
            payloads.append(item[1])
    return payloads


def _migratemate_detail_text(html_text: str, job_id: str) -> str:
    """Read the exact job's public description, not the profile form or scripts."""
    payloads = _next_flight_payloads(html_text)
    decoder = json.JSONDecoder()
    for payload in payloads:
        for match in re.finditer(r'"job"\s*:\s*', payload):
            try:
                record, _ = decoder.raw_decode(payload[match.end():])
            except json.JSONDecodeError:
                continue
            if not isinstance(record, dict) or str(record.get("id")) != str(job_id):
                continue
            description = record.get("description")
            if not isinstance(description, str):
                continue
            if not description.startswith("$"):
                return _clean(description)
            if not re.fullmatch(r"\$[0-9a-f]+", description):
                continue
            # Flight text records use hexadecimal UTF-8 byte lengths and may
            # be split across multiple script payloads.
            stream = "".join(payloads).encode("utf-8")
            marker = re.search(
                rb"(?:^|\n)" + description[1:].encode() + rb":T([0-9a-f]+),",
                stream,
            )
            if marker:
                size = int(marker[1], 16)
                raw = stream[marker.end():marker.end() + size]
                if len(raw) != size:
                    continue
                try:
                    return _clean(raw.decode("utf-8"))
                except UnicodeDecodeError:
                    continue
    return ""


def _migratemate(html_text: str, src: dict) -> list[Job]:
    """Parse the public listings embedded in a MigrateMate role page."""
    page_url = src.get("_page_url") or src.get("search_url", "https://migratemate.co/")
    page_path = urlparse(page_url).path.strip("/").split("/", 1)[0]
    role_slug = re.sub(r"-jobs$", "", page_path) or "software-engineer"
    decoder = json.JSONDecoder()
    hits: list[dict] = []
    for payload in _next_flight_payloads(html_text):
        marker = '"initialHits":'
        start = payload.find(marker)
        if start < 0:
            continue
        try:
            parsed, _ = decoder.raw_decode(payload[start + len(marker):].lstrip())
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, list):
            hits.extend(hit for hit in parsed if isinstance(hit, dict))

    jobs: list[Job] = []
    for hit in hits:
        job_id = str(hit.get("objectID") or "").strip()
        title = _clean(str(hit.get("title") or ""))
        company = _clean_company(str(hit.get("company") or ""), src.get("name", "MigrateMate"))
        if not (job_id and title):
            continue
        if company.casefold() == "smart apply test company":
            # This source fixture is not a verified employer vacancy.
            continue

        tags = hit.get("job_function_tags") or []
        industries = hit.get("industry_tags") or []
        visa_types = hit.get("visa_types_sponsored") or []
        if not isinstance(tags, list):
            tags = []
        if not isinstance(industries, list):
            industries = []
        if not isinstance(visa_types, list):
            visa_types = []
        description_parts = [
            _clean(str(hit.get("short_description") or "")),
            "Skills/functions: " + ", ".join(str(v) for v in tags[:12]) if tags else "",
            "Industries: " + ", ".join(str(v) for v in industries[:8]) if industries else "",
        ]
        years = hit.get("minimum_years_of_experience")
        if isinstance(years, (int, float)):
            description_parts.append(f"Minimum experience: {years:g} years")
        work_type = _clean(str(hit.get("work_location_type") or ""))
        if work_type:
            description_parts.append(f"Work arrangement: {work_type}")
        description = ". ".join(part.strip(" .") for part in description_parts if part)

        job = Job(
            company=company,
            title=title,
            url=f"https://migratemate.co/apply/{job_id}?ref=rb&r={role_slug}",
            location=_clean(str(hit.get("location") or "United States")),
            ats=src.get("key", "migratemate"),
            job_id=job_id,
            posted_at=_clean(str(hit.get("date_posted") or "")),
            description=description or title,
            remote="remote" in work_type.lower() or "remote" in str(hit.get("location") or "").lower(),
        )
        annotate_job(job, Company(name=company), {})
        if job.visa_sponsorship == "unknown" and visa_types:
            job.visa_sponsorship = "likely"
            job.visa_notes = "MigrateMate lists historical sponsorship types: " + ", ".join(
                str(v) for v in visa_types
            )
        jobs.append(job)
    return jobs


def _migratemate_browser_pages(urls: list[str], src: dict, timeout: float) -> tuple[list[tuple[str, str]], str]:
    """Load MigrateMate in a real browser when its Vercel checkpoint blocks HTTP."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        return [], f"browser fallback unavailable: {exc}"

    pages: list[tuple[str, str]] = []
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                headless=False,
            )
            context = browser.new_context(viewport={"width": 1280, "height": 800})
            try:
                page = context.new_page()
                for url in urls:
                    try:
                        page.goto(url, wait_until="domcontentloaded", timeout=int(timeout * 1000))
                        page.wait_for_timeout(6000)
                        text = page.content()
                        if not _is_blocked(text) and "initialHits" in text:
                            pages.append((url, text))
                    except Exception:
                        continue
            finally:
                context.close()
                browser.close()
    except Exception as exc:
        return pages, f"browser fallback failed: {type(exc).__name__}: {exc}"
    return pages, f"browser fallback loaded {len(pages)}/{len(urls)} role pages"


def _fetch_migratemate(client: httpx.Client, src: dict, timeout: float) -> tuple[list[Job], str]:
    page_urls = [
        page if isinstance(page, str) else page.get("url", "")
        for page in src.get("pages", [])
    ]
    page_urls = [url for url in page_urls if url]
    loaded: list[tuple[str, str]] = []
    blocked: list[str] = []
    for url in page_urls:
        try:
            response = client.get(url)
            response.raise_for_status()
            # Next.js embeds JSON in escaped Flight strings; use decoded jobs.
            if _is_blocked(response.text) or not _migratemate(response.text, {**src, "_page_url": url}):
                blocked.append(url)
            else:
                loaded.append((url, response.text))
        except Exception:
            blocked.append(url)

    note = "public HTML loaded"
    if blocked and src.get("browser_fallback", False):
        browser_pages, note = _migratemate_browser_pages(blocked, src, timeout)
        loaded.extend(browser_pages)

    jobs: list[Job] = []
    for url, text in loaded:
        jobs.extend(_migratemate(text, {**src, "_page_url": url}))
    if blocked and not src.get("browser_fallback", False):
        note = f"{len(blocked)} role pages blocked by browser checkpoint"
    return jobs, note


def _generic_anchor_jobs(html_text: str, src: dict, base_url: str) -> list[Job]:
    parser = LinkExtractor()
    parser.feed(html_text)
    jobs: list[Job] = []
    seen: set[str] = set()
    for title, href in parser.links:
        url = urljoin(base_url, html.unescape(href))
        if url in seen or not _JOB_LINK_HINT.search(url):
            continue
        seen.add(url)
        title = _clean(title)
        if len(title) < 4 or len(title) > 140:
            continue
        job = Job(
            company=src.get("name", "External job board"),
            title=title,
            url=url,
            location="United States",
            ats=src.get("key", "external"),
            job_id=url.rstrip("/").rsplit("/", 1)[-1],
            description=title,
        )
        annotate_job(job, Company(name=job.company), {})
        jobs.append(job)
    return jobs


SCRAPERS = {
    "optnation": _optnation,
    "dice": _dice,
    "migratemate": _migratemate,
}


def fetch_jobs(cfg: dict) -> tuple[list[Job], list[dict[str, str]]]:
    """Fetch external job-site postings from public scrape-enabled sources."""
    ext = cfg.get("external_job_sites", {})
    if not ext.get("enabled", False):
        return [], []

    queries = _external_queries(cfg)
    query_limit = int(ext.get("max_queries_per_site", len(queries)))
    max_jobs_per_site = int(ext.get("max_jobs_per_site", 80))
    max_pages_per_query = max(1, int(ext.get("max_pages_per_query", 1)))
    timeout = float(cfg.get("discovery", {}).get("timeout_seconds", 30))
    jobs: list[Job] = []
    report: list[dict[str, str]] = []

    with httpx.Client(
        headers={"User-Agent": UA, "Accept": "text/html,application/xhtml+xml"},
        timeout=timeout,
        follow_redirects=True,
        verify=certifi.where(),
    ) as client:
        for src in ext.get("sources", []):
            if src.get("mode") != "scrape":
                report.append({
                    "site": src.get("name", ""),
                    "mode": "manual",
                    "raw": 0,
                    "note": "manual link source",
                })
                continue

            site_jobs: list[Job] = []
            source_note = ""
            if src.get("key") == "migratemate" and src.get("pages"):
                site_jobs, source_note = _fetch_migratemate(client, src, timeout)
                deduped = {job.key: job for job in site_jobs}
                site_jobs = list(deduped.values())[:max_jobs_per_site]
                if site_jobs:
                    with cf.ThreadPoolExecutor(max_workers=8) as pool:
                        enriched = list(pool.map(
                            lambda job: _enrich_public_job(client, job, "migratemate"),
                            site_jobs,
                        ))
                        site_jobs = [job for job in enriched if job is not None]
                jobs.extend(site_jobs)
                report.append({
                    "site": src.get("name", ""),
                    "mode": "scrape",
                    "raw": len(site_jobs),
                    "note": f"{len(site_jobs)} public postings; {source_note}",
                })
                continue
            for query in queries[:query_limit]:
                url = src.get("search_url", "").format(q=quote_plus(query))
                for _page in range(max_pages_per_query):
                    try:
                        r = client.get(url)
                        r.raise_for_status()
                        text = r.text
                    except Exception as exc:
                        report.append({
                            "site": src.get("name", ""),
                            "mode": "scrape",
                            "raw": 0,
                            "note": f"{type(exc).__name__}: {exc}",
                        })
                        break
                    if _is_blocked(text):
                        report.append({
                            "site": src.get("name", ""),
                            "mode": "manual",
                            "raw": 0,
                            "note": "blocked by challenge/login page; exported filtered link",
                        })
                        break

                    scraper = SCRAPERS.get(src.get("key", ""))
                    found = scraper(text, src) if scraper else _generic_anchor_jobs(text, src, url)
                    site_jobs.extend(found)
                    next_m = re.search(r'<link\s+rel=next\s+href=[\'"]?([^\'"\s>]+)', text, re.I)
                    if not next_m:
                        break
                    next_url = urljoin(url, html.unescape(next_m.group(1)))
                    if next_url == url:
                        break
                    url = next_url
                    if len(site_jobs) >= max_jobs_per_site:
                        break
                if len(site_jobs) >= max_jobs_per_site:
                    break

            deduped: dict[str, Job] = {}
            for job in site_jobs:
                deduped.setdefault(job.key, job)
            site_jobs = list(deduped.values())[:max_jobs_per_site]
            if src.get("key") in {"dice", "migratemate", "optnation"} and site_jobs:
                with cf.ThreadPoolExecutor(max_workers=8) as pool:
                    enriched = list(pool.map(
                        lambda job: _enrich_public_job(client, job, src.get("key", "")),
                        site_jobs,
                    ))
                    site_jobs = [job for job in enriched if job is not None]
            jobs.extend(site_jobs)
            report.append({
                "site": src.get("name", ""),
                "mode": "scrape",
                "raw": len(site_jobs),
                "note": f"{len(site_jobs)} public postings",
            })

    return jobs, report
