"""Hard eligibility exclusions shared by discovery and dashboard insights."""
from __future__ import annotations

import re
import html


_US = r"(?:u\.?s\.?|united states)"

_CLEARANCE_CITIZENSHIP_REQUIRED = re.compile(
    rf"security\s+clearance.{{0,220}}(?:requires?.{{0,80}})?{_US}\s+citizenship|"
    rf"{_US}\s+citizenship\s+as\s+a\s+condition\s+of\s+employment|"
    rf"program\s+access.{{0,180}}{_US}\s+citizenship\s+only",
    re.I | re.S,
)

_US_CITIZENSHIP_REQUIRED = re.compile(
    rf"{_US}\s+citizenship.{{0,120}}"
    r"(?:is\s+)?(?:required|mandatory|a\s+requirement|as\s+a\s+condition\s+of\s+employment|only)|"
    rf"(?:requires?|must|shall).{{0,100}}(?:{_US}\s+citizenship|"
    rf"(?:be|is)\s+(?:a\s+)?{_US}\s+citizen\b)|"
    rf"{_US}\s+citizens?\s+only\b|"
    rf"only\s+{_US}\s+citizens?\s+(?:will\s+be\s+)?considered|"
    rf"\(\s*{_US}\s+citizen\s*\)|"
    rf"based\s+in\s+the\s+united\s+states\s+with\s+{_US}\s+citizenship",
    re.I | re.S,
)

_DIRECT_CITIZEN_ONLY = re.compile(
    rf"{_US}\s+citizens?\s*\(\s*required\b|"
    rf"{_US}\s+citizens?\s+and\s+(?:eligible|required|able)\b|"
    rf"(?:open|limited)\s+to\s+{_US}\s+citizens?\b|"
    rf"{_US}\s+citizenship\s+(?=(?:active|current|security|clearance)\b)",
    re.I,
)

_CLASSIFIED_CLEARANCE = (
    r"(?:secret|top\s+secret|ts(?:/sci)?|sci)"
    r"(?:\s+with\s+(?:a\s+)?polygraph)?\s+(?:security\s+)?clearance"
)

_CLASSIFIED_CLEARANCE_REQUIRED = re.compile(
    rf"(?:requires?|must|shall).{{0,180}}(?:active|current)?.{{0,50}}{_CLASSIFIED_CLEARANCE}|"
    rf"(?:requires?|must|shall).{{0,180}}security\s+clearance\s+(?:at\s+the\s+)?"
    rf"(?:secret|top\s+secret|ts(?:/sci)?|sci)\b|"
    rf"(?:active|current)\s+{_CLASSIFIED_CLEARANCE}.{{0,50}}(?:is\s+)?required|"
    rf"required\s+(?:experience\s*/\s*)?clearance\s*[:\-]?.{{0,50}}"
    rf"(?:active|current)\s+{_CLASSIFIED_CLEARANCE}|"
    rf"required\s+qualifications?\s*:(?:(?!preferred\s+qualifications?).){{0,250}}"
    rf"(?:active|current)\s+{_CLASSIFIED_CLEARANCE}|"
    rf"(?:ability|eligible)\s+to\s+obtain(?:\s+and\s+maintain)?.{{0,100}}{_CLASSIFIED_CLEARANCE}|"
    rf"{_CLASSIFIED_CLEARANCE}\s+(?:is\s+)?required|"
    rf"minimum\s+clearance\s+required\s*:\s*(?:secret|top\s+secret|ts(?:/sci)?|sci)|"
    rf"candidates?\s+(?:must|should)\s+have.{{0,100}}{_CLASSIFIED_CLEARANCE}",
    re.I | re.S,
)

_ACCEPTS_NON_CITIZENS = re.compile(
    r"(?:u\.?s\.?|united states)\s+citizen(?:ship)?"
    r".{0,80}\b(?:or|and)\b.{0,160}"
    r"(?:national|permanent\s+resident|green\s+card|refugee|asyl(?:ee|um)|u\.?s\.?\s+person)",
    re.I | re.S,
)

_CITIZENSHIP_NOT_REQUIRED = re.compile(
    rf"{_US}\s+citizenship(?:\s+or\s+(?:lawful\s+)?permanent\s+residency)?\s+is\s+not\s+required",
    re.I,
)


_MANDATED_CITIZENSHIP = re.compile(
    rf"\bmandates?\b.{{0,200}}\bbe\s+{_US}\s+citizens?\b|"
    rf"\bmust\s+be\s+(?:a\s+)?(?:citizen\s+of\s+the\s+united\s+states|{_US}\s+citizens?)\b|"
    rf"{_US}\s+citizenship\s*:\s*(?:required|mandatory|yes)\b",
    re.I,
)


def explicit_us_citizenship_required(text: str) -> bool:
    """Detect stated citizen-only rules, without inferring them from clearance."""
    if not text:
        return False
    text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text)))
    text = _CITIZENSHIP_NOT_REQUIRED.sub("", text)
    if _CLEARANCE_CITIZENSHIP_REQUIRED.search(text):
        return True
    for pattern in (_US_CITIZENSHIP_REQUIRED, _DIRECT_CITIZEN_ONLY, _MANDATED_CITIZENSHIP):
        for match in pattern.finditer(text):
            context = text[max(0, match.start() - 80):match.end() + 220]
            if not _ACCEPTS_NON_CITIZENS.search(context):
                return True
    return False


def requires_us_citizenship(text: str) -> bool:
    """True for explicit citizenship or mandatory classified-clearance roles.

    DCSA states that non-U.S. citizens do not qualify for personnel security
    clearances, apart from rare job-specific Limited Access Authorizations.
    """
    if not text:
        return False
    return explicit_us_citizenship_required(text) or bool(_CLASSIFIED_CLEARANCE_REQUIRED.search(text))
