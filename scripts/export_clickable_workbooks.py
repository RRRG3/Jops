from __future__ import annotations

import csv
import re
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter


ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "outputs" / "01a062f0-4464-75f0-9a5e-de60e492a9a1"

FILES = [
    ("data/current_matches.csv", "current_matches_clickable.xlsx", "title", "url"),
    ("data/all_tracked_jobs.csv", "all_tracked_jobs_clickable.xlsx", "title", "url"),
    ("data/manual_portals.csv", "manual_portals_clickable.xlsx", "query", "search_url"),
    ("data/atlanta_opt_h1b_companies.csv", "atlanta_opt_h1b_companies_clickable.xlsx", "company", "portal"),
]

SECTORS = [
    "Big Tech, Media, and Anchor Employers",
    "IT Services, Consulting, and Staffing",
    "Fintech, Finance, and Banking",
    "Healthcare, Biotech, and Life Sciences",
    "Supply Chain, Logistics, and Operations Tech",
    "Media, Telecom, Energy, and Fast-Growing Startups",
]

COMPANY_SECTORS = {
    "accenture": SECTORS[1],
    "airbnb": SECTORS[5],
    "amazon": SECTORS[0],
    "american express": SECTORS[2],
    "apple": SECTORS[0],
    "at&t": SECTORS[5],
    "bank of america": SECTORS[2],
    "block": SECTORS[2],
    "boeing": SECTORS[0],
    "booz allen": SECTORS[1],
    "calendly": SECTORS[5],
    "canonical": SECTORS[5],
    "capgemini": SECTORS[1],
    "cardlytics": SECTORS[2],
    "citi": SECTORS[2],
    "citigroup": SECTORS[2],
    "cloudflare": SECTORS[0],
    "cognizant": SECTORS[1],
    "cox": SECTORS[5],
    "crowdstrike": SECTORS[0],
    "databricks": SECTORS[0],
    "datadog": SECTORS[0],
    "deloitte": SECTORS[1],
    "delta": SECTORS[4],
    "elevance": SECTORS[3],
    "emory": SECTORS[3],
    "equifax": SECTORS[2],
    "ernst": SECTORS[1],
    "ey": SECTORS[1],
    "fiserv": SECTORS[2],
    "global payments": SECTORS[2],
    "google": SECTORS[0],
    "grady": SECTORS[3],
    "hcl": SECTORS[1],
    "home depot": SECTORS[4],
    "ibm": SECTORS[1],
    "infosys": SECTORS[1],
    "insight global": SECTORS[1],
    "jane street": SECTORS[2],
    "kabbage": SECTORS[2],
    "kpmg": SECTORS[1],
    "manhattan associates": SECTORS[4],
    "meta": SECTORS[0],
    "microsoft": SECTORS[0],
    "mongodb": SECTORS[0],
    "ncr": SECTORS[2],
    "okta": SECTORS[0],
    "onetrust": SECTORS[5],
    "optum": SECTORS[3],
    "palantir": SECTORS[0],
    "patientpoint": SECTORS[3],
    "piedmont": SECTORS[3],
    "pwc": SECTORS[1],
    "robinhood": SECTORS[2],
    "rubrik": SECTORS[0],
    "salesloft": SECTORS[5],
    "servicenow": SECTORS[0],
    "sharecare": SECTORS[3],
    "snowflake": SECTORS[0],
    "southern company": SECTORS[5],
    "state street": SECTORS[2],
    "stripe": SECTORS[2],
    "tata consultancy": SECTORS[1],
    "truist": SECTORS[2],
    "unitedhealth": SECTORS[3],
    "ups": SECTORS[4],
    "visa": SECTORS[2],
    "warner bros": SECTORS[5],
    "wells fargo": SECTORS[2],
    "wellstar": SECTORS[3],
    "wipro": SECTORS[1],
    "workday": SECTORS[0],
    "worldpay": SECTORS[2],
}

KEYWORD_SECTORS = [
    (SECTORS[3], [
        "health", "biotech", "bioinformatics", "life science", "clinical",
        "medical", "patient", "hospital", "pharma", "informatics",
    ]),
    (SECTORS[2], [
        "fintech", "finance", "financial", "bank", "banking", "payments",
        "credit", "risk", "trading", "fraud", "wealth", "capital markets",
    ]),
    (SECTORS[4], [
        "supply chain", "logistics", "operations tech", "warehouse",
        "transport", "delivery", "fleet", "retail operations",
    ]),
    (SECTORS[5], [
        "media", "telecom", "communications", "energy", "utilities",
        "startup", "wireless", "network", "power", "electric", "gas",
    ]),
    (SECTORS[1], [
        "consulting", "staffing", "services", "solutions", "consultant",
        "systems integrator",
    ]),
    (SECTORS[0], [
        "software", "cloud", "platform", "database", "infrastructure",
        "machine learning", "ai", "anchor",
    ]),
]


def classify_sector_label(raw_sector: str) -> str:
    raw = raw_sector.lower()
    if "healthcare" in raw or "biotech" in raw or "life sciences" in raw:
        return SECTORS[3]
    if "fintech" in raw or "finance" in raw or "bank" in raw:
        return SECTORS[2]
    if "supply chain" in raw or "logistics" in raw or "operations" in raw:
        return SECTORS[4]
    if "telecom" in raw or "energy" in raw or "media" in raw or "startup" in raw:
        return SECTORS[5]
    if "consulting" in raw or "staffing" in raw or "services" in raw:
        return SECTORS[1]
    if "tech" in raw or "anchor" in raw:
        return SECTORS[0]
    return SECTORS[5]


def load_atlanta_sectors() -> dict[str, str]:
    path = ROOT / "data/atlanta_opt_h1b_companies.csv"
    if not path.exists():
        return {}
    sector_map = {}
    with path.open(newline="", encoding="utf-8-sig") as fh:
        for row in csv.DictReader(fh):
            company = (row.get("company") or "").strip().lower()
            raw = (row.get("sector") or "").lower()
            sector_map[company] = classify_sector_label(raw)
    return sector_map


ATLANTA_SECTORS = load_atlanta_sectors()


def classify_sector(row: dict[str, str]) -> str:
    raw_sector = (row.get("sector") or "").lower()
    text = " ".join(
        row.get(key, "") or ""
        for key in ("company", "title", "query", "location", "ats", "sector", "visa_notes", "notes")
    ).lower()
    company = (row.get("company") or "").lower()

    for needle, sector in ATLANTA_SECTORS.items():
        if needle and needle in company:
            return sector
    for needle, sector in COMPANY_SECTORS.items():
        if needle in company:
            return sector
    label = classify_sector_label(raw_sector)
    known_sector_text = any(
        term in raw_sector
        for term in (
            "healthcare", "biotech", "life sciences", "fintech", "finance",
            "bank", "supply chain", "logistics", "operations", "telecom",
            "energy", "media", "startup", "consulting", "staffing",
            "services", "tech", "anchor",
        )
    )
    if known_sector_text:
        return label

    for sector, terms in KEYWORD_SECTORS:
        if any(re.search(rf"\b{re.escape(term)}\b", text) for term in terms):
            return sector
    return SECTORS[5]


def sheet_name(sector: str) -> str:
    names = {
        SECTORS[0]: "Big Tech & Anchor",
        SECTORS[1]: "IT Consulting Staffing",
        SECTORS[2]: "Fintech Finance Banking",
        SECTORS[3]: "Healthcare Biotech LifeSci",
        SECTORS[4]: "Supply Chain Logistics",
        SECTORS[5]: "Media Telecom Energy",
    }
    return names[sector]


def autosize(ws) -> None:
    for column in ws.columns:
        letter = get_column_letter(column[0].column)
        values = [
            str((cell.hyperlink.display if cell.hyperlink else None) or cell.value or "")
            for cell in column[:250]
        ]
        width = min(max([len(v) for v in values] + [10]) + 2, 56)
        ws.column_dimensions[letter].width = width


def fields_for(rows: list[dict[str, str]], link_label_col: str) -> list[str]:
    source_fields = list(rows[0].keys()) if rows else []
    fields = [c for c in source_fields if not c.endswith("_hyperlink")]
    if "sector_group" not in fields:
        fields.insert(0, "sector_group")
    if "clickable_link" not in fields:
        insert_at = fields.index(link_label_col) + 1 if link_label_col in fields else min(1, len(fields))
        fields.insert(insert_at, "clickable_link")
    return fields


def write_sheet(wb: Workbook, name: str, rows: list[dict[str, str]],
                fields: list[str], link_label_col: str, link_url_col: str) -> None:
    ws = wb.create_sheet(title=name[:31])

    ws.append(fields)
    header_fill = PatternFill("solid", fgColor="1F2937")
    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = Font(bold=True, color="FFFFFF")

    link_col_idx = fields.index("clickable_link") + 1
    label_col_idx = fields.index(link_label_col) + 1
    url_col_idx = fields.index(link_url_col) + 1
    link_text = {
        "url": "Open job listing",
        "search_url": "Open search results",
        "portal": "Open careers page",
    }.get(link_url_col, "Open link")
    for row in rows:
        sector = row.get("sector_group") or classify_sector(row)
        url = (row.get(link_url_col) or "").strip()
        values = []
        for field in fields:
            if field == "clickable_link":
                values.append(link_text if url else "")
            elif field == "sector_group":
                values.append(sector)
            else:
                values.append(row.get(field, ""))
        ws.append(values)
        if url:
            # Native XLSX hyperlinks keep the visible text in the cell. Formula
            # hyperlinks can appear blank or show the raw URL in some viewers.
            for column in (label_col_idx, link_col_idx, url_col_idx):
                cell = ws.cell(row=ws.max_row, column=column)
                if cell.value:
                    cell.hyperlink = url
                    cell.hyperlink.tooltip = link_text
                    cell.style = "Hyperlink"

    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    autosize(ws)


def write_workbook(csv_path: Path, out_path: Path, link_label_col: str, link_url_col: str) -> None:
    with csv_path.open(newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))

    for row in rows:
        row["sector_group"] = classify_sector(row)

    wb = Workbook()
    wb.remove(wb.active)
    if not rows:
        wb.create_sheet("All")
        wb.save(out_path)
        return

    fields = fields_for(rows, link_label_col)
    write_sheet(wb, "All", rows, fields, link_label_col, link_url_col)
    for sector in SECTORS:
        sector_rows = [row for row in rows if row["sector_group"] == sector]
        write_sheet(wb, sheet_name(sector), sector_rows, fields, link_label_col, link_url_col)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_path)


def main() -> None:
    for rel, name, label, url in FILES:
        write_workbook(ROOT / rel, OUT / name, label, url)


if __name__ == "__main__":
    main()
