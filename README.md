# Jops

## Application desk

After [setup](#setup), run `./web.sh` and open http://127.0.0.1:8765.

| View | What it shows |
| --- | --- |
| OPT welcome | Saved openings with affirmative OPT wording, ranked by fit. Check the excerpt against the listing and confirm STEM extension support separately. |
| Found today | Roles first discovered today in the local time zone. |
| Follow-ups due | Overdue and today's reminders, oldest first, excluding offers and rejections. Set or clear the date under Application. |

Select a view again to return to the queue. Counts cover the entire tracker.
Open **Compare résumés & prepare for interview** to compare keyword coverage
across local PDFs and download a text brief. Ties favor the role-specific
résumé. Coverage measures word overlap only. Review the actual requirements
and select the desired résumé in Run Options before filling forms. The
comparison does not change the automatic upload choice.

Finds live US software and data roles across configured company and job-board sources, fills the
application forms from your profile, and **stops at the Submit button** so you
approve each one.

Nothing is ever submitted without an explicit click.

---

## Quick start

```bash
./web.sh                      # → http://127.0.0.1:8765, then press Start
```

The run walks companies **one at a time**. For each matching role it opens the
form, fills what it can, and parks — the browser window stays open and the UI
shows every answer it entered. You press **Submit application** or **Skip**, and
only then does it move on.

CLI equivalent, if you prefer it:

```bash
./run.sh resolve      # detect which ATS backs each company (cached)
./run.sh discover     # pull live postings, score, queue them
./run.sh queue        # see what's waiting
./run.sh prep         # fill forms, stop before Submit
./run.sh review       # approve submissions one by one
./run.sh status       # pipeline counts
./run.sh export       # everything to CSV
./run.sh manual       # portals with no API: pre-filtered search links
```

---

## How it works

```
resources/companies_seed.json + data/atlanta_opt_h1b_companies.csv
        │
        ▼
  companies.py     load configured companies + career portal URLs
        │
        ▼
  ats.py           which ATS backs each portal?
        │            1. URL pattern    (already an ATS host)
        │            2. page sniff     (ATS link inside the HTML)
        │            3. slug probe     (ask vendor APIs by company name)
        │            4. overrides      (Amazon, Microsoft, Google, Meta, Apple)
        ▼
  connectors/      pull live postings from public job-board APIs
        │          greenhouse · lever · ashby · smartrecruiters · workday · amazon
        ▼
  match.py         score against your resume + preferences, US-only
        │
        ▼
  db.py            SQLite tracker — status per job, survives re-runs
        │
        ▼
  fill.py          Playwright: open form, resolve every field, upload resume
        │          ── STOPS HERE ──
        ▼
  review.py        the only code that clicks Submit, and only after you approve
```

### Where the answers come from

`profile/profile.json` is the answer bank. `answers.py` maps arbitrary form
labels onto it with ~50 ordered regex rules, so "Are you legally authorized to
work in the United States?" and "Do you have the right to work in the US?" both
resolve to the same value.

Anything no rule matches is left **blank** and reported as unanswered rather
than guessed at. Fields still marked `TODO_CONFIRM` are never written to a form.

---

## What it will and won't do

**Handles:**
- Forms embedded in iframes (Stripe serves a Greenhouse embed — the filler
  finds the frame with the most fields and works inside it)
- Radio groups, native selects, file uploads, fuzzy option matching
  ("Yes" → "Yes, I am legally authorized")
- Portal login/signup using `secrets.json`, with the session saved in
  `.browser-profile/` so you only log in once per company

**Won't:**
- **Solve CAPTCHAs.** Most major boards use reCAPTCHA. The filler detects one
  and says so; you solve it in the open browser window before approving.
- Guarantee every portal works. Some sites require login or offer no public
  connector; the refresh report marks these sources unverified.
- Submit anything on its own.

---

## Setup

```bash
python3.10 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/playwright install chromium
cp secrets.example.json secrets.json     # portal signup credentials
cp profile/profile.example.json profile/profile.json   # your answer bank
cp /path/to/your_resume.pdf profile/
```

The company seed and Atlanta company reference list are versioned with the
code. If you have the original company spreadsheet, set `sources.companies_xlsx`
in `config.yaml` to its path and run `./run.sh resolve --refresh`.

## Daily job refresh

Run this from the project root after setup:

```bash
./scripts/refresh_jobs_and_workbooks.sh
```

The script discovers jobs, checks existing listings, updates the tracker and
three CSV exports, builds four clickable Excel workbooks, and records source
coverage. New jobs require posting-specific evidence that F-1 OPT or STEM OPT
candidates are accepted. H-1B sponsorship is not required. MigrateMate is
excluded. The refresh does **not** submit applications. Inaccessible sources
remain unverified; a failed fetch is not evidence that a job closed.

To schedule it locally each day, add a cron entry with your actual checkout
path (for example, with `crontab -e`):

```cron
0 7 * * * cd /absolute/path/to/Jobapplier && ./scripts/refresh_jobs_and_workbooks.sh >> data/refresh.log 2>&1
```

The existing Codex automation is managed in the app and is not stored in this
repository. A GitHub repository by itself does not run the scheduler or retain
the local SQLite tracker between runs.

### Before your first real submit

Open `profile/profile.json` and replace every `TODO_CONFIRM`:

| Field | Why it matters |
|---|---|
| `address.street` | Asked on most long-form applications |
| `links.github` | Asked on nearly every engineering application |
| `education[].gpa` | Required by some new-grad forms |
| `preferences.earliest_start_date` | Common screening question |
| `preferences.desired_salary_number` | Some forms reject a non-numeric answer |
| `work_authorization.*` | Asked on every application; get this exactly right |

Check `work_authorization` carefully — it is the most consequential block in
the file. "Authorized to work now" and "will need sponsorship in future" can
both be true at once; forms ask them as separate questions, so set each on its
own terms. A wrong answer here is attached to your name permanently.

`voluntary_self_id` defaults to declining every EEO question. Declining is
always valid and never disadvantages an application; change it only if you
want to self-identify.

---

## Configuration

`config.yaml` controls discovery and ranking:

- `role_families` — title keywords per role type, with `must` gates and `boost` terms
- `title_exclusions` — principal/staff/director/intern etc. are dropped
- `locations.preferred` — ranked tiers; earlier tiers score higher
- `locations.exclude_countries` — **hard reject**, so a "Dublin" posting that
  means Dublin, Ireland never reaches your queue
- `scoring.min_score` — floor for entering the queue (default 0.35)

---

## Security

`secrets.json`, `profile/profile.json`, resumes, browser profiles, runtime
tracker data, and generated `output/`, `outputs/`, and `tmp/` directories are
gitignored. The public Atlanta company reference CSV is the only committed
file under `data/`. The browser profile holds live session cookies, and runtime
data can include screenshots and application answers. **Do not force-add these
private files.** The web UI binds to `127.0.0.1` only.
