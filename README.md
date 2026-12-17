# AI Job Search Assistant

> **Discover relevant jobs, match your skills, prepare better resumes, and manage your job search in one place.**

[![CI](https://github.com/Vinodkumar-yerraballi/Naukri-Automatic-profie-updation/actions/workflows/daily-tests.yml/badge.svg)](https://github.com/Vinodkumar-yerraballi/Naukri-Automatic-profie-updation/actions/workflows/daily-tests.yml)

AI Job Search Assistant is a local-first, review-first Python application for
job seekers. It helps reduce the effort of checking job portals and company
career pages, comparing roles with your profile, preparing resume drafts, and
keeping track of applications.

## At a glance

- **Collect:** search supported portals or configure public company-career URLs.
- **Compare:** score jobs with the project's explainable profile-matching logic.
- **Prepare:** create optional resume drafts for human review.
- **Organize:** use the Streamlit dashboard, SQLite database, and Excel reports.
- **Stay in control:** automation does not silently apply to jobs or update
  external profiles.

### Implemented and planned

| Area | Status |
| --- | --- |
| Naukri, Instahyre, Foundit, and Shine job search | Implemented; site behavior and coverage vary |
| LinkedIn job import | Implemented as a user-pasted listing; no automated LinkedIn search |
| Company-career discovery | Implemented for configured public URLs; not every site is supported |
| Explainable matching and local SQLite storage | Implemented |
| Excel job and company-careers reports | Implemented |
| Resume drafts and profile proposals | Implemented; optional AI provider and user review required |
| Local dashboard, application tracker, skills-gap analysis | Implemented |
| `--setup`, `--search-company-careers`, and `--run-all` | Implemented |
| Consistent configuration validation and portable examples | Planned; see [ROADMAP.md](ROADMAP.md) |

This project is independent of the job platforms it supports. It does not
guarantee job availability, interviews, or offers.

## Screenshots and demo

> **Screenshots:** No verified, privacy-reviewed product screenshot is
> available to include yet. Add a sanitized capture under
> `docs/images/` and link it here when ready; this README does not use sample
> data as if it were real.

> **Demo video/GIF:** Placeholder — a public, privacy-reviewed walkthrough
> has not been prepared. No demo URL is claimed.

## Architecture

```mermaid
flowchart LR
    U[Job seeker] --> C[Local profile and preferences]
    U --> S[Enabled job sources]
    S --> A[Portal adapters and company-career adapters]
    A --> N[Normalize and deduplicate]
    C --> M[Existing matching engine]
    N --> M
    M --> D[(Local SQLite database)]
    D --> W[Excel reports]
    D --> UI[Streamlit dashboard]
    M --> R[Optional resume drafts]
    R --> H[Human review]
    AI[Optional AI provider] -. tailoring only .-> R
```

`--run-all` isolates source failures and creates a local run summary. It does
not submit applications, upload resumes, or update external profile fields.
Other standalone commands may perform explicitly configured browser actions;
review their instructions and settings before running them.

### Code layout

- `src/ingestion/` contains job-source integrations and company-career
  discovery; `company_careers_adapters.py` provides ATS-specific adapters.
- `src/matching/` contains the shared explainable scoring and matching logic.
- `src/extraction/` and `src/profile/` handle resume/job-description parsing,
  profile workflows, and optional resume tailoring.
- `src/application/`, `src/database/`, and `src/pipelines/` own review and
  tracking workflows, persistence, and job-discovery orchestration.
- `src/reporting/` contains reusable Excel report generation. The matching
  `scripts/` module remains as a compatibility import; scripts are otherwise
  entry points and maintenance utilities.
- `dashboard/` separates Streamlit presentation from database access,
  tracker persistence, and skills-gap analysis.

## Installation

Requirements: Python 3.10 or newer and Git. CI currently uses Python 3.11.

**Windows PowerShell**

```powershell
git clone https://github.com/Vinodkumar-yerraballi/Naukri-Automatic-profie-updation.git
cd Naukri-Automatic-profie-updation
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

**macOS or Linux**

```sh
git clone https://github.com/Vinodkumar-yerraballi/Naukri-Automatic-profie-updation.git
cd Naukri-Automatic-profie-updation
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

Install the Playwright browser when using browser-backed sources:

```sh
python -m playwright install chromium
```

## Quick start

From the repository root, create only missing configuration files:

```powershell
.\.venv\Scripts\python.exe main.py --setup
```

Review the candidate profile, preferences, and enabled sources. Add company
career-page URLs to `config/company_careers.json` if you want to use that
source. Then run the enabled discovery workflow:

```powershell
.\.venv\Scripts\python.exe main.py --run-all
```

The workflow records per-source outcomes, updates local job data, and exports
reports. Source failures do not stop later sources. No applications are
submitted. Browser-backed sources may require a local signed-in session and
can be affected by changes to external sites.

## Example commands

Run one source or operation at a time:

```powershell
.\.venv\Scripts\python.exe main.py --search-naukri
.\.venv\Scripts\python.exe main.py --search-instahyre
.\.venv\Scripts\python.exe main.py --search-foundit
.\.venv\Scripts\python.exe main.py --search-shine
.\.venv\Scripts\python.exe main.py --search-company-careers
.\.venv\Scripts\python.exe main.py --import-linkedin-job
.\.venv\Scripts\python.exe main.py --export-jobs-excel
```

Run `python main.py --help` for the full CLI. LinkedIn import asks you to
provide a listing; it does not automate LinkedIn search or apply to jobs.

Resume uploads are disabled unless explicitly opted in. For an interactive
Shine search or a resume-update command, add `--allow-resume-upload` after
checking the source file and destination accounts:

```powershell
.\.venv\Scripts\python.exe main.py --search-shine --allow-resume-upload
.\.venv\Scripts\python.exe main.py --update-all-profiles --allow-resume-upload
```

The flag is rejected for `--run-all`, scheduled, and headless workflows.
Configuration switches alone cannot authorize an upload.

## Configuration

`--setup` creates missing files and preserves files that already exist.
Review and edit these local configuration files:

| File | Purpose |
| --- | --- |
| `config/profile.yaml` | Candidate skills, education, and target roles |
| `config/job_preferences.yaml` | Search preferences, score threshold, resume and AI options |
| `config/job_sources.json` | Enable or disable sources used by `--run-all` |
| `config/company_careers.json` | Public company-career URLs, keywords, and crawl settings |
| `.env` | Optional AI provider keys; copy `.env.example`, then keep `.env` private |

Configuration files are local and gitignored; `--setup` creates missing
files. Never put API keys in YAML or source code. Anthropic, Gemini, Groq, and
non-local Ollama endpoints receive resume text and job descriptions only when
resume tailoring is enabled and
`resume_tailoring.allow_cloud_data_sharing: true` is explicitly set. Review
the selected provider's current data-use and retention terms first. Ollama
defaults to localhost.

## Supported platforms and limitations

| Source or capability | Current support and limits |
| --- | --- |
| Naukri | Job search and supported review-first one-step application; site changes, login checks, and listing availability may affect results |
| Instahyre | Job search; no automatic applications |
| Foundit | Public job search; coverage depends on visible listings and site behavior |
| Shine | Job search; separate profile/resume actions may be available when configured |
| LinkedIn | Manual import from a URL and description supplied by the user; no automated search |
| Company careers pages | Configurable public pages; static HTML, selected ATS adapters, and bounded Playwright fallback; Workday support is best-effort |
| Resume/profile actions | Supported actions vary by platform; they use local browser sessions and may change external accounts |

The scraper respects robots rules, rate limits, and access restrictions. It
does not bypass authentication, CAPTCHA, anti-bot controls, or blocked access.
Company pages are not guaranteed to be scrapeable. Match scores are project
relevance estimates, not ATS scores or selection guarantees. A supported
Naukri application still requires individual human approval and does not
support arbitrary multi-step forms.

## Dashboard

Start the local dashboard from the repository root:

```powershell
.\.venv\Scripts\python.exe -m streamlit run dashboard\app.py --server.address 127.0.0.1
```

Open the local address printed by Streamlit. The dashboard includes job
metrics, profile and source views, matched jobs, resume settings, an editable
application tracker, and skills-gap analysis. Filters include title, company,
location, platform, match score, experience, posting date, and status.

Tracker status changes are user-selected and saved explicitly. Notes,
application and follow-up dates, referral contacts, interview details, and
dashboard-recorded history are stored locally. Skills-gap frequencies and
learning priorities come from collected job data; role-specific priorities
are withheld when no matching job evidence exists. The dashboard does not
start job searches or submit applications.

By default, the dashboard reads configuration and local data under the
repository root. Set `AI_JOB_ASSISTANT_ROOT` to use a separate data/config
directory; it must contain the expected `config/` files and may contain `data/`.

## Excel report example

Reports contain real collected records, not bundled sample results. The
combined tracker includes:

| Sheet | Contents |
| --- | --- |
| `Job Tracker` | Job/source details, application status, dates, match score, link, and editable tracking fields |
| `Job Descriptions` | Stored job descriptions |
| Timestamped log | Export/run information |

The company-careers workbook includes `Matched Jobs`, `All Jobs`,
`Company Summary`, and `Skills Analysis`, plus `Scrape Errors`, `Page Checks`,
and `Report Info` sheets. Job links are clickable, and the workbook uses
filters and frozen headers. Opening a job link does not mark it as applied.

## Testing

Install the test dependency, then run the suite from the repository root:

```powershell
.\.venv\Scripts\python.exe -m pip install pytest
.\.venv\Scripts\python.exe -m pytest -q
```

CI runs the same command. Tests should not require real accounts, browser
sessions, resumes, API keys, or live job-site access. Inspect any manual
browser diagnostic before running it against a live account.

## Contributing and roadmap

Read [CONTRIBUTING.md](CONTRIBUTING.md) for development setup, code style,
branch naming, issue labels, and pull-request instructions. See
[ROADMAP.md](ROADMAP.md) for implemented work, remaining priorities, and
suggested beginner tasks. Use [SUPPORT.md](SUPPORT.md) for help and
[CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) for community expectations.

## Privacy and security

- **Local data:** Candidate configuration, source resumes, SQLite databases
  (including application notes), generated drafts, reports, and persistent
  browser profiles/cookies are stored locally. Keep the default `config/` and
  `data/` paths private and do not attach them to bug reports.
- **Secrets:** API keys are read from environment variables, optionally
  loaded from a local `.env`. Copy `.env.example` to `.env`; never commit the
  filled file or place a key in YAML, logs, screenshots, or source code.
- **Cloud AI:** Anthropic, Gemini, and Groq receive resume text and job
  descriptions when tailoring is enabled and cloud sharing has been
  explicitly enabled in local configuration. Ollama sends data to its
  configured endpoint, which may be remote. Review provider retention and
  privacy terms before enabling either kind of remote processing.
- **External resume uploads:** No CLI workflow uploads a resume by default.
  The interactive `--allow-resume-upload` flag is required for resume-update
  commands and Shine uploads; unattended `--run-all`, scheduled, and headless
  workflows reject it. Opening a job link does not submit an application.
- **Profile isolation:** This installation supports one candidate profile per
  workspace; it does not provide in-app multi-profile switching. Use a
  separate OS account or separate working copy for each person so profile
  files, databases, notes, resumes, and browser sessions are not shared. The
  dashboard's `AI_JOB_ASSISTANT_ROOT` changes its data/config root; CLI commands
  remain relative to each working copy's root.
- **Export and deletion:** `python main.py --export-jobs-excel` creates a
  reviewable jobs/tracking workbook under `data/reports/`; it is not a full
  backup of configuration, resumes, drafts, or browser sessions. For a full
  backup, stop the app and copy that workspace's `config/` and `data/`
  directories to encrypted storage; protect `.env` separately. To delete
  local data, stop the dashboard and browser processes, remove the workspace's
  `data/` directory and personal files in `config/`, delete any custom resume
  or draft paths configured outside those directories, and remove `.env` if
  no longer needed. Also sign out/revoke saved sessions on each job site and
  rotate API keys if they may have been exposed.
- **Repository hygiene:** `.gitignore` excludes local configuration, data,
  secrets, and generated files. Ignore rules do not erase earlier Git
  history; inspect history and coordinate any history cleanup before making a
  repository public. Browser automation must continue to respect site terms,
  robots rules, rate limits, authentication, CAPTCHA, and other access
  restrictions.

## License

This project is distributed under the [MIT License](LICENSE).
