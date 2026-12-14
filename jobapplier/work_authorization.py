"""Conservative posting-specific F-1 OPT / STEM OPT eligibility signals."""
from __future__ import annotations

import html
from functools import lru_cache
import re


_OPT = r"(?:f-?1\s+)?(?:stem[\s-]+)?opt"
_OPT_TERM = re.compile(rf"\b{_OPT}\b", re.I)
_REJECT_BEFORE = re.compile(
    rf"\b(?:do\s+not|does\s+not|will\s+not|cannot|can't|unable\s+to|"
    rf"not\s+eligible\s+to|ineligible\s+to)\s+(?:hire|employ|accept|consider|support|take)"
    rf"[^.!?]{{0,100}}\b{_OPT}\b|"
    rf"\b(?:no|without)\s+\b{_OPT}\b\s+(?:candidates?|applicants?|hires?)",
    re.I,
)
_REJECT_AFTER = re.compile(
    rf"\b{_OPT}\b[^.!?]{{0,100}}\b(?:not\s+(?:eligible|accepted|considered|supported)|"
    rf"should not apply|cannot\s+(?:apply|be\s+hired)|ineligible)\b",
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
    rf"\b(?:welcome|accept|consider|hire|employ|open to)\s+"
    rf"(?:(?:international|qualified|applicants?|candidates?|students?|those|individuals|"
    rf"on|with|holding|eligible for|using|valid|an?)\s+)*(?:CPT\s*[/&]\s*)?{_OPT}\b", re.I,
)
_ACCEPT_AFTER = re.compile(
    rf"\b{_OPT}\b(?:\s+(?:visa|ead|holders?|candidates?|applicants?|students?|are|is|also|,))*"
    rf"\s*,?\s*(?:welcome|accepted|considered|eligible to apply|eligible(?! for)|may apply|can apply|encouraged to apply)\b", re.I,
)
_STEM_LIMIT = re.compile(r"\b(?:cannot|does not|do not|will not|unable to)\s+"
                         r"(?:provide|support|participate in)[^.?!]{0,100}\bSTEM OPT extensions?\b", re.I)
_TITLE = re.compile(r"\bOPT\s*[/&]\s*(?:CPT\s*[/&]\s*)?STEM OPT candidates?\b", re.I)


@lru_cache(maxsize=4096)
def opt_fit(text: str) -> tuple[str, str]:
    """Return confirmed, excluded, or unverified and the supporting text.

    A generic right-to-work statement, an OPT-focused board label, and silence
    are not evidence that this specific opening accepts F-1 OPT workers.
    """
    if not re.search(r"\bopt\b|permanent|unrestricted|[&<]", text or "", re.I):
        return "unverified", "No posting-specific OPT statement found."
    clean = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text or ""))).strip()
    # Legacy board captures can append cards for unrelated openings.
    clean = re.split(r"\b(?:View Job|Similar Jobs|Recommended Jobs|Related Jobs)\b", clean, maxsplit=1, flags=re.I)[0]
    clean = re.sub(r"\bopt(?:-|\s)+(?:in|out)\b", "subscription", clean, flags=re.I)
    if not clean:
        return "unverified", "No posting-specific OPT statement found."
    for pattern in (_REJECT_BEFORE, _REJECT_AFTER, _PERMANENT_ONLY,
                    _OPT_SPONSORSHIP_EXCLUDED):
        match = pattern.search(clean)
        if match:
            return "excluded", match.group(0)
    if not _OPT_TERM.search(clean):
        return "unverified", "No posting-specific OPT statement found."
    limit = _STEM_LIMIT.search(clean)
    for pattern in (_ACCEPT_BEFORE, _ACCEPT_AFTER, _TITLE):
        for match in pattern.finditer(clean):
            before = clean[max(0, match.start()-50):match.start()]
            after = clean[match.end():match.end()+65]
            if re.search(r"\b(?:not|never|cannot|don't|won't|no|unable to|do you|do we)\s+(?:\w+\s+){0,3}$", before, re.I):
                continue
            if re.match(r"[^.!?]{0,55}\?", after) or (limit and "stem" in match[0].lower()):
                continue
            return "confirmed", match[0] + (" / " + limit[0] if limit else "")
    if limit:
        return "unverified", limit[0]
    return "unverified", "OPT is mentioned without an affirmative hiring statement."
