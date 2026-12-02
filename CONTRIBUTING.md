# Contributing

Thank you for helping improve AI Job Search Assistant. Contributions that
improve correctness, safety, documentation, accessibility, and tests are
welcome.

Before starting substantial work, search existing issues and open a focused
issue to discuss the approach. Small documentation fixes and well-scoped bugs
can be submitted directly. Read the [Code of Conduct](CODE_OF_CONDUCT.md) and
the [repository audit](REPOSITORY_AUDIT.md) before changing behavior that
touches browser sessions, profile updates, or application workflows.

## Development setup

The project requires Python 3.10 or newer and Git. CI currently runs on
Python 3.11.

Clone the repository and create an isolated environment:

**Windows PowerShell**

```powershell
git clone https://github.com/Vinodkumar-yerraballi/Naukri-Automatic-profie-updation.git
cd Naukri-Automatic-profie-updation
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt pytest
```

**macOS or Linux**

```sh
git clone https://github.com/Vinodkumar-yerraballi/Naukri-Automatic-profie-updation.git
cd Naukri-Automatic-profie-updation
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt pytest
```

Install the Playwright browser only when you need browser-backed workflows:

```sh
python -m playwright install chromium
```

The automated tests should not require a live account, real resume, API key,
or authenticated browser profile. For a local CLI session, run
`python main.py --setup` to create missing configuration files; review them
before running searches. Keep candidate details, credentials, generated
resumes, databases, and browser state out of commits.

## Tests

Run the complete test suite from the repository root:

```sh
python -m pytest -q
```

For a focused change, run the relevant tests first, for example:

```sh
python -m pytest -q tests/test_dashboard_data.py tests/test_dashboard_app.py
```

Pull requests should include the exact validation command and its result.
If a test cannot be run, explain why rather than implying it passed.

## Code and documentation style

- Follow the surrounding code's naming, formatting, and error-handling
  patterns. Use four-space indentation in Python.
- Keep changes focused. Prefer existing helpers and types over duplicate
  implementations.
- Add or update tests for behavior changes; keep automated tests deterministic
  and independent of external job sites.
- Update user-facing documentation when a command, configuration option, or
  workflow changes.
- Do not add credentials, personal information, browser sessions, or private
  job-search data to examples, tests, logs, or screenshots.

There is no repository-wide formatter or linter configured at present. The
test suite and review checklist are the required local checks.

## Branch names

Use a short, descriptive prefix and kebab-case name:

- `feat/<name>` for features
- `fix/<name>` for bug fixes
- `docs/<name>` for documentation
- `test/<name>` for tests
- `chore/<name>` for maintenance

## Issues and beginner-friendly work

Use the bug-report form for reproducible failures and the feature-request form
for proposed behavior. For setup questions, use the support guidance rather
than filing a bug without reproduction steps.

Maintainers should use these labels where applicable:

| Label | Use |
| --- | --- |
| `bug` | Verified incorrect behavior |
| `enhancement` | A scoped feature or improvement |
| `documentation` | Guides, examples, or clarity |
| `testing` | Test coverage or test infrastructure |
| `good first issue` | Small, bounded task with acceptance criteria |
| `help wanted` | A task where maintainer assistance is welcome |

Pair `good first issue` or `help wanted` with a type label. The `testing`
label may need to be created in the repository's **Issues → Labels** settings.
Suggested starter tasks are listed in [ROADMAP.md](ROADMAP.md); they are
proposals, not published GitHub issues until a maintainer opens them.

## Pull requests

1. Keep each pull request focused and describe the user or developer problem.
2. Link the related issue when one exists; call out intentional behavior
   changes and any limitations.
3. Add or update focused tests and run the complete suite when feasible.
4. Include validation commands and actual results in the pull-request
   template.
5. Update relevant documentation and check that examples contain no private
   data or credentials.
6. Confirm changes do not bypass site terms, robots rules, rate limits,
   authentication, CAPTCHAs, or other access controls. Never make applications,
   uploads, or profile changes automatic without explicit user approval.

## GitHub Discussions

Discussions are currently disabled for this repository. A repository
administrator can enable them under **Settings → General → Features →
Discussions**, then choose **Set up discussions** and add suitable categories
such as Q&A and Ideas. Until then, use [SUPPORT.md](SUPPORT.md) and the
appropriate issue form.
