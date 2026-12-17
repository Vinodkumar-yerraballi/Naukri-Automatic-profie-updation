# Repository Audit

Audit date: 2026-12-01

## Scope and verification

This audit covers the tracked repository structure, README and command guides,
CLI entry points, configuration, job-source adapters, company-careers scraping,
matching, SQLite persistence, resume parsing/tailoring, Excel exports, browser
sessions, application review, tests, and GitHub Actions.

Verification performed:

- `.\.venv\Scripts\python.exe main.py --help` — passed; confirmed the CLI
  options shown below.
- `.\.venv\Scripts\python.exe -m pytest -q` — passed: **230 tests**.
- Inspected tracked-file names to identify generated and user-specific data.
  File contents containing personal information were not reproduced here.
- No live job portals, account sessions, resume uploads, profile changes, or
  application submissions were run as part of this audit.

## Architecture and actual behavior

- `main.py` is the CLI composition root. It dispatches search/import, session
  setup, profile update, export, scheduling, and resume-analysis commands.
- `src/ingestion/` contains browser-backed Naukri, Instahyre, Foundit, and
  Shine searches; manual LinkedIn-job import; and company-careers scraping.
- `src/matching/` evaluates roles, skills, experience, location, education,
  freshness, and weighted match scores.
- `src/database/` creates/migrates the local SQLite jobs table and persists
  jobs and application status.
- `src/profile/` extracts PDF/DOCX/TXT/Markdown resume text, creates AI-assisted
  DOCX/TXT drafts and profile proposals, and supports selected profile/resume
  browser actions.
- `src/application/` contains review, permission, tracking, and application
  workflow logic. A supported Naukri application is submitted only after the
  user approves that individual job in the interactive review queue.
- `src/pipelines/` contains the daily scheduler and pipeline components.
- `scripts/` includes Excel/JSON/report exports, a daily Naukri report, and a
  separate company-portal monitor.
- `dashboard/` contains the Streamlit app. It has ten navigation views and
  reads the existing SQLite database; application-tracker edits are explicit
  user actions persisted with append-only tracker snapshots. Labels and counts
  reflect stored values, not independently verified activity. Search, profile
  updates, uploads, and application submission are not dashboard actions.

### CLI surface verified from `--help`

The CLI includes `--suggest-roles`, `--schedule`, `--headless-run`,
`--search-naukri`, `--search-instahyre`, `--search-foundit`, `--search-shine`,
`--search-company-careers`, `--import-linkedin-job`, `--export-jobs-excel`,
profile-text generate/apply commands, per-platform session setup and resume
update commands, `--update-all-profiles`, `--update-naukri-profile`, and
`--prepare-profile-update`.

The CLI also provides `--setup` to create missing first-run configuration
without overwriting existing files and `--run-all` to invoke each configured
job source independently, export the combined tracker, and write a source
success/failure summary. It suppresses resume uploads, external profile
updates, and application submission. The default `python main.py` path still
runs the Naukri pipeline; source-specific commands remain available.
LinkedIn is a manual listing import, not an automated search adapter.

### Job discovery, scoring, and exports

- **Naukri:** Playwright-based search and detail extraction. It can optionally
  submit a supported one-step application only after per-job approval.
- **Instahyre:** Searches public listings and filters visible results; it does
  not submit applications.
- **Foundit:** A real public-search adapter exists. It reads up to three
  result pages per role/location, opens job details, filters freshness and
  configured locations, and does not apply to jobs.
- **Shine:** Searches fresh public listings and requires a verifiable full
  description to process a job. Its standalone search may upload the best
  generated resume draft to enabled profiles.
- **LinkedIn:** Accepts a URL and job description pasted by the user, scores
  and stores the listing, and can write outreach drafts. It does not automate
  LinkedIn search or send messages.
- **Company careers:** The configured workflow uses a bounded scraper for
  public pages, observes `robots.txt` and request delays, uses public
  Greenhouse/Lever listing APIs where supported, and can render selected
  JavaScript-heavy pages with Playwright. Workday support is best-effort, not a
  universal ATS adapter. Its separate workbook now includes page checks and
  match explanations. `scripts/company_portal_monitor.py` is a second,
  separate workflow that reads a local Excel input and has its own checkpoint.
- **Scoring:** The evaluator combines role, skill, experience, location,
  education, and freshness. Role, experience, and location are principally
  boolean matches; skills use normalized aliases and literal matching.
  Missing job skills receive a neutral skill score rather than a perfect one.
  The evaluator exposes its configured component weights and match reasons;
  company-career reports reuse these results rather than calculating a second
  score. Scores are project-generated relevance estimates, not ATS scores or
  guarantees of interview or selection.
  The configured salary weight is not currently passed a salary match by the
  evaluator, so salary does not contribute to its normal score.
- **SQLite:** Jobs are unique by URL. Repository initialization creates the
  database/table and adds missing columns. There is no explicit versioned
  migration framework. `JobRepository.get_all_jobs()` is defined twice.
- **Excel:** `scripts/export_jobs_excel.py` produces `Job Tracker`,
  `Job Descriptions`, and a timestamped log sheet; it preserves selected
  user-editable tracker columns. The workbook's APPLY link opens the listing,
  it does not apply. The company-careers report has separate matched/all jobs,
  company summary, skills analysis, and scrape-error sheets.
  Its job sheets also show score category, role/skill/experience/location/
  education/freshness factors, weighted breakdown, and textual match reasons;
  `Matched Jobs` uses the configured strict-above threshold by default.

### Resume, AI, and browser behavior

- `src/extraction/resume_parser.py` supports text extraction from PDF, DOCX,
  TXT, and Markdown; it rejects unsupported/encrypted or text-empty files.
  Scanned PDFs have no OCR path.
- `ResumeTailoringService` writes separate AI-assisted DOCX and TXT drafts and
  labels drafts for human review; it does not overwrite the source resume.
  Profile-text and profile-field proposals are also generated for review.
- The checked-in job preferences select Groq as the primary AI provider and
  local Ollama as fallback. When the cloud provider is used, resume text and
  job descriptions included in prompts leave the machine; local-first wording
  should make this distinction prominent. No API key value is included in this
  report.
- Browser sessions use persistent local profiles for supported accounts;
  Shine also has explicit session-state handling. These are sensitive local
  authentication data and must never be published.
- Resume/profile configuration enables uploads for multiple platforms.
  Running the default pipeline can upload a source or tailored resume to
  enabled accounts, and profile-field changes require typing `APPLY`. The
  standalone Shine search also uploads its best tailored draft when one is
  produced. In contrast, `--search-naukri` calls the pipeline with profile
  updates disabled. These different side effects need a single, clear,
  opt-in policy.
- `--headless-run` sets the browser headless and skips interactive job review,
  but still uses the default profile-update setting. Profile-field proposals
  can call `input()` for `APPLY`, so this mode can still prompt or fail in a
  non-interactive environment. The scheduled job also runs the pipeline with
  profile updates enabled.
- The main pipeline catches broad `Exception` and prints an error without
  re-raising it. Callers and automation can therefore receive a success-shaped
  process exit after a pipeline failure. `--run-all` opts into error
  propagation for its Naukri source runner and records per-source failures.

## Documentation discrepancies

- `HOW_TO_RUN_FOUNDIT.txt` says Foundit job search is unavailable, but
  `--search-foundit` and `FounditJobSearch` are implemented.
- `HOW_TO_RUN.txt` has conflicting descriptions of whether normal/scheduled
  runs apply profile fields. The implementation may ask for `APPLY` and then
  update supported fields; scheduled/non-interactive behavior is especially
  unclear.
- The Word-compatible project guide describes a `Read Me` sheet in the
  combined tracker, while the actual exporter creates `Job Tracker`,
  `Job Descriptions`, and a log sheet.
- Company-careers documentation describes both the configurable company-page
  flow and the separate supplied-workbook crawler. Their inputs, outputs, and
  checkpoint behavior should stay clearly distinguished.
- README now correctly lists the dashboard and Foundit search. Job Search and
  Settings are informational views; application-tracker changes are the
  dashboard's only user-editable workflow.

## Findings and risks

### High priority: tracked personal and generated data

The tracked-file listing includes local databases, logs, generated job reports,
test databases, profile proposal/state files, a rewritten resume, numerous
Python bytecode files, and `generate_resume.py`. `config/profile.yaml` also
contains candidate-specific information. These are not appropriate for a
public repository. `.gitignore` contains relevant ignore patterns, but ignore
rules do not remove files already tracked.

Do not delete, untrack, replace, or rewrite history for these files as part of
this audit: doing so could destroy user data or alter published history.
Before a public release, obtain explicit approval for a separate privacy
cleanup, replace personal inputs with safe templates, inspect the complete
Git history, and coordinate any necessary credential/session revocation. No
credential value is reproduced here.

### High priority: unexpected remote/profile side effects

The enabled resume-upload settings, default pipeline behavior, and Shine
search can upload files to signed-in third-party accounts. Profile-field
updates are confirmed interactively, but resume uploads do not use the same
confirmation step. Scheduled and headless workflows also inherit profile
updates. Make all remote writes explicit, opt-in, and consistent before
presenting the project as a one-command beginner workflow.

### Other correctness and portability risks

- `config/company_careers.json` references a machine-specific absolute seed
  file. If that optional file is missing, `--search-company-careers` logs a
  warning and continues crawling configured careers pages, but the path remains
  nonportable. The separate workbook monitor also has a hard-coded local
  input path.
- The pipeline's broad exception handler does not propagate failure status.
- Headless/scheduled execution can reach interactive profile confirmation.
- The configured salary score weight is unused by normal evaluation.
- There is a duplicate `get_all_jobs()` definition and an empty misspelled
  `src/config/config_manger.py` beside the active `config_manager.py`.
- Exact dependency versions are not pinned. The CI workflow uses Python 3.11
  and runs a focused set of eight test files rather than the full suite.
- Several adapters depend on third-party page markup and browser behavior;
  current tests are not a guarantee of live-site availability.
- The separate company portal monitor stores checkpointed scraped job data;
  input workbooks, output reports, and checkpoints should be treated as
  private local data.

## Recommended implementation sequence

1. With explicit user approval, plan a privacy-safe repository/history cleanup
   and replace personal/runtime files with templates; do not silently alter
   tracked data or history.
2. Make profile uploads and profile-field writes opt-in, consistent across
   commands, and disabled by default in unattended/headless workflows.
3. Correct the main pipeline's failure exit behavior and make headless/scheduled
   execution free of terminal prompts.
4. Remove machine-specific career inputs from shared configuration and provide
   portable examples with clear setup validation.
5. Reconcile all command guides and workbook descriptions with verified
   behavior, including Foundit and dashboard limitations.
6. Resolve duplicate/empty modules and either implement salary scoring or
   remove the unused weight; add targeted tests for whichever behavior is
   chosen.
7. Expand deterministic CI toward the complete suite and keep any live-browser
   checks opt-in, isolated, and free of account credentials.

## Security and privacy follow-up (2026-12-02)

The subsequent privacy implementation strengthens `.gitignore` for local
configuration, data, secrets, browser state, and generated files. Private
configuration, runtime data, a user-specific resume generator, and tracked
bytecode were removed from the current Git index without deleting their local
copies. These index removals still need to be committed to affect new clones.
They do not erase earlier commits; repository history cleanup and session/key
revocation remain necessary before public release if those older objects were
shared.

Resume uploads now require the explicit interactive
`--allow-resume-upload` option; unattended workflows reject it. Cloud resume
tailoring and non-local Ollama endpoints separately require
`resume_tailoring.allow_cloud_data_sharing: true`.
API keys continue to come from environment variables or a private `.env`, and
provider error handling is tested to redact the key. Documentation now
describes local export/deletion steps and the one-profile-per-workspace model;
in-app multi-profile switching is not implemented.

Validation after these changes: `.\.venv\Scripts\python.exe -m pytest -q` —
**256 passed**.
