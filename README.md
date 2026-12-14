# Jops

Jops is a local job search and application tracker for U.S. software, data, and AI roles. It checks configured company career sites and job boards, highlights postings that welcome F-1 OPT or STEM OPT applicants, and exports clickable Excel workbooks. The application desk brings your shortlist, résumé comparisons, and follow-ups into one place.

## Quick start

From a terminal with Python 3 and Git installed, run the following on macOS or Linux. If you already have the repo, start with the virtual environment step.

```bash
git clone https://github.com/RRRG3/Jops.git
cd Jops
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp profile/profile.example.json profile/profile.json
```

Edit `profile/profile.json` with your own details, skills, and work authorization. For résumé comparison, place a PDF in `profile/` and set `documents.resume` to its path, such as `profile/resume.pdf`. You can upload additional PDFs under **Manage Resumes**.

```bash
./scripts/refresh_jobs_and_workbooks.sh
./web.sh
```

Open the [local application desk](http://127.0.0.1:8765) after starting the server. The first refresh builds the tracker and exports using the company list bundled with the repo.

## Application desk

| View | What it shows |
| --- | --- |
| **OPT welcome** | Saved roles with affirmative OPT wording, ordered by match score. Each card shows the supporting excerpt. Check the employer’s STEM OPT extension policy separately. |
| **Found today** | Roles first discovered today in your local time zone. |
| **Follow-ups due** | Reminders due today or earlier, oldest first. Set or clear the date under **Application**, where you can also update your stage and notes. |

Open **Compare résumés & prepare for interview** on a job card to review skills mentioned in the posting, compare keyword coverage across your saved PDFs, and download practice prompts. Ties favor the role-specific résumé. Read the posting to distinguish required skills from preferred ones, then select the résumé you want to upload under **Run Options**.

## Job refresh and exports

`./scripts/refresh_jobs_and_workbooks.sh` checks configured sources, updates the SQLite tracker, and checks saved listings for closures and explicit eligibility restrictions. New jobs need posting-specific evidence that the employer accepts F-1 OPT or STEM OPT applicants. H-1B sponsorship is optional. Job-board branding and generic work authorization language are insufficient evidence. The default filters target U.S. roles with up to four years of required experience and exclude roles that explicitly require U.S. citizenship. MigrateMate is excluded.

The refresh writes `current_matches.csv`, `all_tracked_jobs.csv`, and `manual_portals.csv` under `data/`. The [export directory](#export-directory) contains the workbooks and dated source coverage reports. The refresh only updates discovery, tracking, and exports.

### Export directory

Files are written to `outputs/01a062f0-4464-75f0-9a5e-de60e492a9a1/`.

| File | Contents |
| --- | --- |
| `current_matches_clickable.xlsx` | The current queue, with OPT evidence where available |
| `all_tracked_jobs_clickable.xlsx` | Active and historical listings with tracker status |
| `manual_portals_clickable.xlsx` | Search links for portals you can check directly |
| `atlanta_opt_h1b_companies_clickable.xlsx` | Atlanta employer reference list and careers links |
| `source_coverage_YYYY-MM-DD.json` | Source check results, new matches, and confirmed closures for that refresh |

The workbooks group rows into an **All** sheet and sector tabs. Job hyperlinks open the posting when a listing URL is available. The coverage report distinguishes sources that returned results from sources whose listings could not be verified. Access errors and incomplete search results leave a listing’s closure status unverified.

### Schedule a local refresh

For a daily run at 7 a.m. in the scheduler’s local time zone, edit your crontab and replace the path with your actual checkout path.

```cron
0 7 * * * cd "/absolute/path/to/Jops" && ./scripts/refresh_jobs_and_workbooks.sh >> data/refresh.log 2>&1
```

Scheduling is managed outside this repository, through a local scheduler such as cron or a Codex automation.

## Prepare and review applications

For browser-assisted form filling, install Chromium once with `.venv/bin/playwright install chromium`. For portals that use saved signup credentials, copy `secrets.example.json` to `secrets.json` and fill in your credentials locally.

Review the example values and any `TODO_CONFIRM` fields in your profile before preparing applications, especially work authorization, sponsorship, education, and start date. Unresolved fields are left blank for manual review. In the dashboard, configure **Run Options** and select **Start**. Jops prepares applications one at a time and pauses for your review. Check the populated answers and uploaded file, then choose **Submit application** or **Skip**. Submission requires explicit approval.

## CLI reference

| Command | Purpose |
| --- | --- |
| `./run.sh discover` | Retrieve and rank listings |
| `./run.sh queue` | View queued jobs |
| `./run.sh prep --limit 1` | Prepare a single application for review |
| `./run.sh review --dry-run` | Walk through review without submitting |
| `./run.sh status` | View tracker counts and recent activity |
| `./run.sh manual` | Generate filtered search links for manual portals |
| `./run.sh export --out data/applications.csv` | Export tracked jobs to CSV |

## Configuration and local data

Edit `config.yaml` to configure role families, title exclusions, locations, experience limits, ranking, and job boards. Jops ships with a company seed list and a supplemental Atlanta reference CSV. To use your own company spreadsheet, set `sources.companies_xlsx` and run `./run.sh resolve --refresh`.

The dashboard binds to loopback. Credentials, your local profile and résumés, browser sessions, tracker data, and generated workbooks are ignored by Git. Keep these files local when sharing the repository.

Run the test suite with `.venv/bin/python -m unittest discover -s tests -q`.
