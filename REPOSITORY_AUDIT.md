# Repository Audit

Audit date: 2026-12-01

## Current architecture

- `main.py` is the command-line composition root. It wires configuration,
  ingestion adapters, matching, database access, review, resume tailoring,
  and profile-update automation.
- `src/ingestion/` contains Naukri, Instahyre, Foundit, Shine, LinkedIn import,
  company-careers crawling, and shared collection logic.
- `src/matching/` evaluates role, skill, experience, location, education,
  freshness, and configured job score weights.
- `src/database/` provides SQLite schema creation, migration-like column
  additions, and job persistence.
- `src/profile/` provides resume parsing, tailoring, profile proposals, and
  browser-based resume/profile actions.
- `src/application/` provides review, permissions, tracker, and application
  workflow logic.
- `src/pipelines/` provides the daily scheduler and job pipeline.
- `scripts/` contains daily reporting and Excel export utilities.
- `tests/` contains the automated pytest suite.
- `.github/workflows/daily-tests.yml` runs a focused deterministic test set on
  pushes and pull requests and a separate manual/live report workflow.

## Implemented features

- Naukri, Instahyre, Foundit, Shine, LinkedIn import, and company-careers
  job discovery flows.
- Shared SQLite storage and duplicate prevention by job URL.
- Candidate skill, role, location, experience, education, and freshness
  scoring through `JobEvaluator`.
- Review-first application workflow with explicit confirmation and local
  application-day limits.
- PDF resume parsing and AI-assisted resume/profile text generation.
- DOCX/text resume drafts for suitable jobs.
- Local browser sessions and manual sign-in for supported profiles.
- Shared Excel job tracker and separate company-careers workbook.
- Daily scheduling and headless review reporting.
- Browser resume/profile update commands for supported platforms.

## Missing or incomplete public-product features

- There is no `--setup` first-time setup wizard.
- There is no `--run-all` orchestration command.
- There is no Streamlit dashboard or dashboard package.
- Company-careers discovery is useful but static-only for some JavaScript
  pages; it does not yet provide modular ATS adapters or Playwright fallback
  scraping.
- No dedicated first-class skills-gap report is implemented.
- Application tracking fields are not fully standardized around the proposed
  public statuses.
- Data export and deletion workflows are documented only partially.
- CI runs a focused subset rather than the complete deterministic suite.
- The project does not yet expose a complete beginner onboarding UI.

## Bugs and risks

- The repository includes duplicate names and implementations:
  `config_manger.py` is empty while `config_manager.py` is the active module,
  and `JobRepository.get_all_jobs()` is duplicated.
- `main.py` is large (about 2,800 lines) and combines command routing,
  browser orchestration, scoring, profile updates, and presentation.
- `config/company_careers.json` contains a machine-specific absolute Windows
  `seed_jobs_file` path. A public default must not depend on a contributor's
  local Downloads directory.
- Profile, database, browser-session, resume, and generated-report data is
  user-sensitive and must remain outside Git.
- Some Naukri and browser code catches broad `Exception` types. Specific
  browser, timeout, and persistence errors should be isolated and logged.
- Several broad live-browser flows may change with third-party site markup.
- Exact dependency versions are not pinned.
- README text claims or structure may drift from implementation; this audit
  intentionally distinguishes release code from planned product additions.

## Recommended implementation sequence

1. Add complete public documentation, a truthful capability matrix, issue and
   pull-request templates, and a privacy/security review.
2. Make configuration validation and setup deterministic; remove the
   machine-specific careers configuration default.
3. Add a small setup wizard and `--run-all` orchestration without changing
   existing CLI behavior.
4. Expand company-careers adapters and tests, then formalize source failure
   isolation and run summaries.
5. Add Streamlit with read-only database views before any write actions.
6. Standardize application statuses and add skills-gap reporting.
7. Run the full suite in CI and add live-browser checks only as opt-in/manual
   workflows.
