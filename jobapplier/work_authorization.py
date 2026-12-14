"""Conservative posting-specific F-1 OPT / STEM OPT eligibility signals."""
from __future__ import annotations

import html
import re


_OPT = r"(?:f-?1\s+)?(?:stem[\s-]+)?opt"
_OPT_TERM = re.compile(rf"\b{_OPT}\b", re.I)
_REJECT_BEFORE = re.compile(
    rf"\b(?:do\s+not|does\s+not|will\s+not|cannot|can't|unable\s+to|"
    rf"not\s+eligible\s+to|ineligible\s+to)\s+(?:hire|employ|accept|consider|support|take)"
    rf".{{0,100}}\b{_OPT}\b|"
    rf"\b(?:no|without)\s+\b{_OPT}\b\s+(?:candidates?|applicants?|hires?)",
    re.I,
)
_REJECT_AFTER = re.compile(
    rf"\b{_OPT}\b.{{0,100}}\b(?:not\s+(?:eligible|accepted|considered|supported)|"
    rf"cannot\s+(?:apply|be\s+hired)|ineligible)\b",
    re.I,
)
_PERMANENT_ONLY = re.compile(
    r"\b(?:must\s+have|requires?|need\s+to\s+have)\b.{0,90}"
    r"\b(?:permanent|unrestricted)\b.{0,50}"
    r"\b(?:work\s+authorization|authorization\s+to\s+work)\b",
    re.I,
)
_OPT_SPONSORSHIP_EXCLUDED = re.compile(
    rf"\b(?:will\s+not|does\s+not|do\s+not|cannot)\s+"
    rf"(?:offer|provide)\s+sponsorship\s+for\s+employment\s+status"
    rf".{{0,180}}\b{_OPT}\b",
    re.I,
)
_ACCEPT_BEFORE = re.compile(
    rf"\b(?:welcome|accept|consider|hire|employ|open\s+to|eligible\s+for|"
    rf"eligible\s+to\s+apply|may\s+apply|can\s+apply)\b"
    rf".{{0,100}}\b{_OPT}\b",
    re.I,
)
_ACCEPT_AFTER = re.compile(
    rf"\b{_OPT}\b.{{0,100}}\b(?:candidates?|applicants?|students?|"
    rf"welcome|accepted|considered|eligible|may\s+apply|can\s+apply)\b",
    re.I,
)


def opt_fit(text: str) -> tuple[str, str]:
    """Return confirmed, excluded, or unverified and the supporting text.

    A generic right-to-work statement, an OPT-focused board label, and silence
    are not evidence that this specific opening accepts F-1 OPT workers.
    """
    clean = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text or ""))).strip()
    if not clean:
        return "unverified", "No posting-specific OPT statement found."
    for pattern in (_REJECT_BEFORE, _REJECT_AFTER, _PERMANENT_ONLY,
                    _OPT_SPONSORSHIP_EXCLUDED):
        match = pattern.search(clean)
        if match:
            return "excluded", match.group(0)
    if not _OPT_TERM.search(clean):
        return "unverified", "No posting-specific OPT statement found."
    for pattern in (_ACCEPT_BEFORE, _ACCEPT_AFTER):
        match = pattern.search(clean)
        if match:
            return "confirmed", match.group(0)
    return "unverified", "OPT is mentioned without an affirmative hiring statement."
