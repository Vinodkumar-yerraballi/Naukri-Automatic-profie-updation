# Roadmap

This roadmap distinguishes implemented behavior from remaining work. Work on
live job sites remains subject to each site's terms, robots rules, rate limits,
and access controls.

## Implemented

- Repository audit and public capability documentation.
- Configurable company-careers discovery, supported ATS adapters, per-source
  failure reporting, and company-careers workbooks.
- `--setup`, `--search-company-careers`, and enabled-source `--run-all`.
- Local Streamlit dashboard with real saved job data, editable application
  tracking, status history, and evidence-based skills-gap analysis.
- Issue forms, a pull-request template, contribution guidance, and CI tests.

## Remaining priorities

- Validate configuration consistently before starting long-running workflows.
- Replace machine-specific example paths with portable examples without
  disturbing user-owned configuration or data.
- Improve structured error reporting and keep failures visible to CLI callers.
- Expand deterministic coverage for configuration edge cases and external
  adapter failures.
- Reconcile older command guides with current commands and workbook sheets.
- Review release and privacy readiness before publishing releases. The audit
  identifies tracked personal/runtime data; cleanup requires a separate,
  explicit maintainer decision.

## Beginner-friendly contribution ideas

These are suggested tasks, not published GitHub issues. A maintainer should
verify the current behavior, open an issue with acceptance criteria, and apply
the suggested labels before contributors begin.

1. Update `HOW_TO_RUN_FOUNDIT.txt` to remove the obsolete claim that Foundit
   search is unavailable and document the existing `--search-foundit` command.
   Suggested labels: `good first issue`, `help wanted`, `documentation`.
2. Correct the Word-compatible guide's tracker sheet names to match the
   current Excel exporter (`Job Tracker`, `Job Descriptions`, and its log
   sheet). Suggested labels: `good first issue`, `documentation`.
3. Add offline tests for malformed or incomplete source configuration and
   document the expected actionable CLI error. Suggested labels:
   `good first issue`, `help wanted`, `testing`.

Do not include real account data, personal resumes, credentials, or live
browser-session files in these tasks or their test fixtures.
