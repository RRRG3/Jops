"""Classify H-1B / visa-sponsorship signals for a posting.

The result is advisory, not a legal conclusion. Job-specific "no sponsorship"
language wins over company-level historical sponsor evidence because companies
often sponsor some roles and not others.
"""
from __future__ import annotations

import re

from .models import Company, Job


NEGATIVE = re.compile(
    r"(will\s+not|do\s+not|does\s+not|cannot|can't|unable\s+to|not\s+able\s+to)"
    r".{0,80}(sponsor|visa|h-?1b|immigration|work\s+authorization)|"
    r"(no|without).{0,40}(visa|h-?1b|immigration)\s+sponsorship|"
    r"must\s+be\s+(?:currently\s+)?authorized.{0,80}without.{0,40}sponsorship|"
    r"require.{0,60}no\s+sponsorship",
    re.I,
)

POSITIVE = re.compile(
    r"(will|may|can|able\s+to|open\s+to|available\s+for).{0,80}"
    r"(?:sponsor.{0,60}(?:visas?|h-?1b|immigration|work\s+authorization)|"
    r"visa\s+sponsorship|h-?1b|immigration\s+sponsorship)|"
    r"(h-?1b|visa|immigration)\s+sponsorship.{0,40}(available|provided|offered|considered)|"
    r"sponsorship.{0,40}(available|provided|offered|considered)",
    re.I,
)


def annotate_job(job: Job, company: Company, cfg: dict | None = None) -> Job:
    """Set `visa_sponsorship` and `visa_notes` on a discovered job."""
    text = " ".join(
        part for part in [job.title, job.department, job.location, job.description] if part
    )
    if NEGATIVE.search(text):
        job.visa_sponsorship = "not_offered"
        job.visa_notes = (
            "posting says sponsorship is not offered or requires work authorization "
            "without sponsorship"
        )
        return job

    if POSITIVE.search(text):
        job.visa_sponsorship = "offered"
        job.visa_notes = "posting mentions visa/H-1B/immigration sponsorship"
        return job

    evidence = (company.sponsorship_evidence or "").strip()
    if evidence and not re.search(r"\b(no|none|not)\b", evidence, re.I):
        job.visa_sponsorship = "likely"
        job.visa_notes = evidence
        return job

    job.visa_sponsorship = "unknown"
    job.visa_notes = "no sponsorship signal found in posting"
    return job
