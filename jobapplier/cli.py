"""Command line entry point.

  resolve   detect which ATS backs each of the 100 companies
  discover  pull live postings, score them, fill the queue
  queue     show what's waiting
  prep      fill application forms (stops before Submit)
  review    look at filled forms and approve submissions
  status    counts + recent activity
  export    dump everything to CSV
  manual    links for portals with no usable API
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml
from rich.console import Console
from rich.table import Table

from .db import Tracker
from .discover import discover, manual_links, resolve_companies, save_jobs
from .connectors.job_sites import verification_links
from .models import STATUS_FILLED, STATUS_QUEUED
from .work_authorization import opt_fit

console = Console()
ROOT = Path(__file__).resolve().parent.parent


def _csv_hyperlink(label: str, url: str) -> str:
    """Spreadsheet-friendly hyperlink formula for Excel/Google Sheets CSV imports."""
    if not url:
        return ""
    safe_label = (label or url).replace('"', '""')
    safe_url = url.replace('"', '""')
    return f'=HYPERLINK("{safe_url}","{safe_label}")'


def load_cfg(path: str) -> dict:
    cfg = yaml.safe_load(Path(path).read_text())
    return cfg


def load_profile(cfg: dict) -> dict:
    return json.loads(Path(cfg["sources"]["profile"]).read_text())


def _warn_todos(profile: dict) -> list[str]:
    """Find TODO_CONFIRM placeholders so they're flagged before a real submit."""
    todos: list[str] = []

    def walk(node, path=""):
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, f"{path}.{k}" if path else k)
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, f"{path}[{i}]")
        elif isinstance(node, str) and node.strip().upper().startswith("TODO_CONFIRM"):
            todos.append(path)

    walk(profile)
    return todos


# --- commands -------------------------------------------------------------

def cmd_resolve(args, cfg, profile):
    console.print("[bold]Detecting ATS for each company…[/bold]")
    companies = resolve_companies(cfg, refresh=args.refresh)

    by_ats: dict[str, list[str]] = {}
    for c in companies:
        by_ats.setdefault(c.ats, []).append(c.name)

    t = Table(title=f"{len(companies)} companies")
    t.add_column("ATS", style="cyan")
    t.add_column("Count", justify="right")
    t.add_column("Examples", style="dim", max_width=64)
    for ats, names in sorted(by_ats.items(), key=lambda kv: -len(kv[1])):
        t.add_row(ats, str(len(names)), ", ".join(sorted(names)[:5]))
    console.print(t)
    console.print(f"[dim]cached → {cfg['storage']['companies_json']}[/dim]")


def cmd_discover(args, cfg, profile):
    companies = resolve_companies(cfg, refresh=False)
    if args.company:
        companies = [c for c in companies if args.company.lower() in c.name.lower()]
        if not companies:
            console.print(f"[red]No company matching {args.company!r}[/red]")
            return

    external_total = len(cfg.get("external_job_sites", {}).get("sources", [])) \
        if cfg.get("external_job_sites", {}).get("enabled", False) else 0
    total_sources = len(companies) + external_total
    console.print(f"[bold]Searching {len(companies)} companies and {external_total} job boards…[/bold]")
    done = {"n": 0}

    def progress(entry):
        done["n"] += 1
        colour = "green" if entry["raw"] else "dim"
        console.print(f"[{colour}]{done['n']:3d}/{total_sources} "
                      f"{entry['company'][:26]:28s} {entry['ats']:16s} {entry['note'][:52]}[/{colour}]")

    jobs, report = discover(cfg, profile, companies, progress=progress)
    run_date = os.getenv("JOBAPPLIER_RUN_DATE") or datetime.now(ZoneInfo("America/Los_Angeles")).date().isoformat()
    source_report = Path("data") / f"automatic_source_checks_{run_date}.json"
    source_report.parent.mkdir(parents=True, exist_ok=True)
    source_report.write_text(json.dumps(report, indent=2))
    save_jobs(jobs, cfg["storage"]["jobs_json"])

    reached = sum(1 for r in report if r["raw"] > 0)
    with Tracker(cfg["storage"]["db"]) as tracker:
        new, updated = tracker.upsert_jobs(jobs)
        # Search results can be partial even when a source returns postings.
        # Only the direct availability check may retire a queued job.
        stale = 0

    console.print(f"\n[bold green]{len(jobs)} matching jobs[/bold green] "
                  f"({new} new, {updated} refreshed, {stale} stale) "
                  f"from {reached}/{total_sources} reachable sources")

    if jobs:
        t = Table(title="Top matches")
        t.add_column("Score", justify="right", style="bold")
        t.add_column("Company", style="cyan", max_width=20)
        t.add_column("Title", max_width=42)
        t.add_column("Location", style="dim", max_width=24)
        t.add_column("Visa", style="yellow", max_width=12)
        for j in jobs[:args.top]:
            t.add_row(f"{j.score:.2f}", j.company, j.title[:42],
                      j.location[:24], j.visa_sponsorship)
        console.print(t)


def cmd_queue(args, cfg, profile):
    with Tracker(cfg["storage"]["db"]) as tracker:
        rows = tracker.queue(limit=args.limit, status=args.status,
                             company=args.company, min_score=args.min_score)
        if not rows:
            console.print(f"[dim]Nothing with status={args.status!r}.[/dim]")
            return
        t = Table(title=f"{len(rows)} × {args.status}")
        t.add_column("Key", style="dim", max_width=16)
        t.add_column("Score", justify="right", style="bold")
        t.add_column("Company", style="cyan", max_width=18)
        t.add_column("Title", max_width=40)
        t.add_column("Location", style="dim", max_width=22)
        t.add_column("Visa", style="yellow", max_width=12)
        for r in rows:
            t.add_row(r["key"], f"{r['score']:.2f}", r["company"], r["title"][:40],
                      (r["location"] or "")[:22], r["visa_sponsorship"] or "unknown")
        console.print(t)


def cmd_prep(args, cfg, profile):
    from .fill import Filler

    todos = _warn_todos(profile)
    if todos:
        console.print(f"[yellow]⚠ {len(todos)} unconfirmed profile field(s):[/yellow] "
                      f"{', '.join(todos[:8])}")
        console.print("[dim]These are left blank on forms rather than guessed. "
                      "Fill them in profile/profile.json when you can.[/dim]\n")

    with Tracker(cfg["storage"]["db"]) as tracker:
        rows = tracker.queue(limit=args.limit, status=STATUS_QUEUED,
                             company=args.company, min_score=args.min_score)
        if not rows:
            console.print("[dim]Queue empty — run `discover` first.[/dim]")
            return

        console.print(f"[bold]Preparing {len(rows)} application(s). "
                      f"Nothing will be submitted.[/bold]\n")

        with Filler(profile, cfg) as filler:
            for i, row in enumerate(rows, 1):
                console.print(f"[cyan]{i}/{len(rows)}[/cyan] {row['company']} — {row['title'][:52]}")
                result = filler.prepare(row["url"], row["key"], row)
                tracker.set_status(row["key"], result.status, result.note,
                                   filled_fields=result.fields, screenshot=result.screenshot)
                colour = {"filled": "green", "needs_login": "yellow"}.get(result.status, "red")
                console.print(f"   [{colour}]{result.status}[/{colour}] — {result.note}")

        console.print(f"\n[bold]Done.[/bold] Run [cyan]review[/cyan] to approve submissions.")


def cmd_review(args, cfg, profile):
    from .fill import Filler
    from .review import review_loop

    with Tracker(cfg["storage"]["db"]) as tracker:
        rows = tracker.queue(limit=args.limit, status=STATUS_FILLED,
                             company=args.company, min_score=args.min_score)
        if not rows:
            console.print("[dim]Nothing filled and waiting — run `prep` first.[/dim]")
            return
        with Filler(profile, cfg) as filler:
            tally = review_loop(tracker, filler, rows, dry_run=args.dry_run)
        console.print(f"\n[bold]{tally['submitted']} submitted, "
                      f"{tally['skipped']} skipped, {tally['failed']} failed[/bold]")


def cmd_status(args, cfg, profile):
    with Tracker(cfg["storage"]["db"]) as tracker:
        counts = tracker.counts()
        if not counts:
            console.print("[dim]No jobs tracked yet.[/dim]")
            return
        t = Table(title="Pipeline")
        t.add_column("Status", style="cyan")
        t.add_column("Count", justify="right", style="bold")
        for k, v in sorted(counts.items(), key=lambda kv: -kv[1]):
            t.add_row(k, str(v))
        console.print(t)

        recent = tracker.conn.execute(
            "SELECT e.ts, e.kind, j.company, j.title FROM events e "
            "JOIN jobs j ON j.key = e.job_key ORDER BY e.id DESC LIMIT 12"
        ).fetchall()
        if recent:
            r = Table(title="Recent activity", box=None)
            r.add_column("When", style="dim", max_width=20)
            r.add_column("Event", style="cyan", max_width=14)
            r.add_column("Job", max_width=52)
            for e in recent:
                r.add_row(e["ts"][:19], e["kind"], f"{e['company']} — {e['title'][:34]}")
            console.print(r)


def cmd_export(args, cfg, profile):
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with Tracker(cfg["storage"]["db"]) as tracker:
        rows = tracker.all_jobs()
        if args.status != "all":
            rows = [r for r in rows if r["status"] == args.status]
        if not rows:
            console.print("[dim]Nothing to export.[/dim]")
            return
        cols = ["company", "title", "job_role_hyperlink", "location", "ats", "opt_fit", "opt_evidence", "visa_sponsorship", "visa_notes",
                "myvisajobs_url", "h1bgrader_url", "score", "status", "status_note",
                "url", "discovered_at"]
        with out.open("w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=cols)
            w.writeheader()
            for r in rows:
                links = {
                    v["site"].lower().replace(" ", ""): v["url"]
                    for v in verification_links(r["company"], cfg)
                }
                row = {c: r[c] if c in r.keys() else "" for c in cols}
                row["job_role_hyperlink"] = _csv_hyperlink(r["title"], r["url"])
                row["opt_fit"], row["opt_evidence"] = opt_fit(
                    f"{r['title']} {r['description'] if 'description' in r.keys() else ''}"
                )
                row["myvisajobs_url"] = links.get("myvisajobs", "")
                row["h1bgrader_url"] = links.get("h1bgrader", "")
                w.writerow(row)
    console.print(f"[green]Exported {len(rows)} rows → {out}[/green]")


def cmd_manual(args, cfg, profile):
    companies = resolve_companies(cfg, refresh=False)
    links = manual_links(companies, cfg)
    if not links:
        console.print("[green]Every portal has a working connector.[/green]")
        return
    out = Path("data/manual_portals.csv")
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="") as fh:
        w = csv.DictWriter(
            fh,
            fieldnames=[
                "company", "sector", "ats", "query", "role_search_hyperlink",
                "portal", "search_url", "profile_url",
            ],
            extrasaction="ignore",
        )
        w.writeheader()
        for link in links:
            row = dict(link)
            label = f"{link.get('company', '')} - {link.get('query', '')}".strip(" -")
            row["role_search_hyperlink"] = _csv_hyperlink(label, link.get("search_url", ""))
            w.writerow(row)
    t = Table(title=f"{len(links)} portals needing a manual click-through")
    t.add_column("Company", style="cyan", max_width=22)
    t.add_column("Query", max_width=24)
    t.add_column("Search URL", style="dim", max_width=66)
    for l in links[:args.limit]:
        t.add_row(l["company"], l["query"][:24], l["search_url"][:66])
    console.print(t)
    console.print(f"[dim]full list → {out}[/dim]")


# --- wiring ---------------------------------------------------------------

def main(argv=None):
    p = argparse.ArgumentParser(prog="jobapplier", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--config", default=str(ROOT / "config.yaml"))
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp, limit=25):
        sp.add_argument("--company", help="filter to companies matching this substring")
        sp.add_argument("--limit", type=int, default=limit)
        sp.add_argument("--min-score", type=float, default=0.0, dest="min_score")

    s = sub.add_parser("resolve", help="detect the ATS behind each company")
    s.add_argument("--refresh", action="store_true", help="ignore the cache and re-detect")
    s.set_defaults(fn=cmd_resolve)

    s = sub.add_parser("discover", help="pull live postings and score them")
    s.add_argument("--company")
    s.add_argument("--top", type=int, default=25)
    s.set_defaults(fn=cmd_discover)

    s = sub.add_parser("queue", help="show tracked jobs by status")
    common(s)
    s.add_argument("--status", default=STATUS_QUEUED)
    s.set_defaults(fn=cmd_queue)

    s = sub.add_parser("prep", help="fill forms and stop before Submit")
    common(s, limit=5)
    s.set_defaults(fn=cmd_prep)

    s = sub.add_parser("review", help="approve and submit filled applications")
    common(s, limit=10)
    s.add_argument("--dry-run", action="store_true", help="walk the flow without clicking Submit")
    s.set_defaults(fn=cmd_review)

    s = sub.add_parser("status", help="pipeline counts and recent activity")
    s.set_defaults(fn=cmd_status)

    s = sub.add_parser("export", help="dump all tracked jobs to CSV")
    s.add_argument("--out", default="data/applications.csv")
    s.add_argument("--status", default="all", help="queued, stale, submitted, failed, skipped, or all")
    s.set_defaults(fn=cmd_export)

    s = sub.add_parser("manual", help="portals with no API - pre-filtered search links")
    s.add_argument("--limit", type=int, default=30)
    s.set_defaults(fn=cmd_manual)

    args = p.parse_args(argv)
    cfg = load_cfg(args.config)
    profile = load_profile(cfg)
    return args.fn(args, cfg, profile) or 0


if __name__ == "__main__":
    sys.exit(main())
