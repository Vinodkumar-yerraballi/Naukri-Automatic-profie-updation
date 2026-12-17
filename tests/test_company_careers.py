import json

import pytest
from openpyxl import load_workbook

import src.ingestion.company_careers as company_careers
from scripts.company_careers_report import export_company_careers_report
from src.ingestion.company_careers import (
    AccessRestrictionError,
    CompanyCareersScraper,
    matches_country,
    matches_search_keywords,
    parse_career_page,
    score_passes_threshold,
)
from src.ingestion.company_careers_adapters import (
    GreenhouseAdapter,
    LeverAdapter,
    WorkdayAdapter,
    adapter_for_url,
)
from src.matching.job_evaluator import JobEvaluator


def test_parse_career_page_extracts_job_posting_and_job_links():
    posting = {
        "@context": "https://schema.org",
        "@type": "JobPosting",
        "title": "Junior Data Analyst",
        "description": "<p>Use Python and SQL to analyze data.</p>",
        "url": "https://jobs.example.com/jobs/123",
        "hiringOrganization": {"@type": "Organization", "name": "Example"},
        "jobLocation": {
            "address": {
                "addressLocality": "Bengaluru",
                "addressCountry": "India",
            }
        },
        "skills": ["Python", "SQL"],
    }
    html = (
        '<script type="application/ld+json">'
        + json.dumps({"@graph": [posting]})
        + '</script><a href="/jobs/456">Another role</a>'
    )

    jobs, links = parse_career_page(
        html,
        "https://jobs.example.com/careers",
        "Example",
    )

    assert len(jobs) == 1
    assert jobs[0]["title"] == "Junior Data Analyst"
    assert jobs[0]["company"] == "Example"
    assert jobs[0]["location"] == "Bengaluru, India"
    assert jobs[0]["skills"] == ["Python", "SQL"]
    assert "Python and SQL" in jobs[0]["description"]
    assert links == ["https://jobs.example.com/jobs/456"]


def test_scrape_job_urls_uses_source_title_and_reads_description(monkeypatch):
    scraper = CompanyCareersScraper(request_delay_seconds=0)
    html = (
        "<html><title>Company careers</title><body>"
        "<nav>Unrelated navigation words</nav>"
        "<main><h1>Details</h1><p>"
        + ("Use Python, SQL, and reporting tools to analyze data. " * 8)
        + "</p></main></body></html>"
    )
    monkeypatch.setattr(scraper, "_fetch", lambda _url: html)

    jobs, pages_read, errors = scraper.scrape_job_urls(
        "Example",
        [{
            "title": "Data Analyst",
            "location": "Bengaluru",
            "url": "https://jobs.example.com/jobs/123",
        }],
    )

    assert pages_read == 1
    assert errors == []
    assert jobs[0]["title"] == "Data Analyst"
    assert jobs[0]["location"] == "Bengaluru"
    assert "Unrelated navigation" not in jobs[0]["description"]
    assert "Python" in jobs[0]["description"]


def test_robots_timeout_retries_once_with_a_longer_timeout(monkeypatch):
    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def read(self, _limit):
            return b"User-agent: *\nAllow: /"

    timeouts = []
    responses = [
        company_careers.URLError(TimeoutError("timed out")),
        FakeResponse(),
    ]

    def fake_urlopen(_request, timeout):
        timeouts.append(timeout)
        response = responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    monkeypatch.setattr(company_careers, "urlopen", fake_urlopen)
    monkeypatch.setattr(company_careers.time, "sleep", lambda _seconds: None)
    scraper = CompanyCareersScraper(
        request_delay_seconds=0,
        timeout_seconds=5,
    )

    assert scraper._robots_allowed("https://example.com/careers")
    assert timeouts == [5, 10]


def test_persistent_robots_timeout_fails_without_fetching_page(monkeypatch):
    timeouts = []

    def fake_urlopen(_request, timeout):
        timeouts.append(timeout)
        raise company_careers.URLError(TimeoutError("timed out"))

    monkeypatch.setattr(company_careers, "urlopen", fake_urlopen)
    monkeypatch.setattr(company_careers.time, "sleep", lambda _seconds: None)
    scraper = CompanyCareersScraper(
        request_delay_seconds=0,
        timeout_seconds=5,
    )

    with pytest.raises(RuntimeError, match="Could not read robots.txt"):
        scraper._fetch("https://example.com/careers")
    assert timeouts == [5, 10]


def test_careers_report_keeps_equal_threshold_out_of_matched_sheet(tmp_path):
    output = tmp_path / "company_jobs.xlsx"
    jobs = [
        {
            "company": "Example",
            "title": "Data Analyst",
            "match_score": 70,
            "matching_skills": ["Python"],
            "missing_skills": ["Tableau"],
            "job_url": "https://jobs.example.com/jobs/70",
        },
        {
            "company": "Example",
            "title": "Senior Data Analyst",
            "match_score": 70.01,
            "matching_skills": ["Python", "SQL"],
            "missing_skills": [],
            "job_url": "https://jobs.example.com/jobs/71",
        },
    ]

    export_company_careers_report(
        jobs,
        [{
            "company": "Example",
            "status": "Complete",
            "jobs_found": 3,
            "preferred_location_jobs": 2,
        }],
        minimum_score=70,
        output_path=output,
    )

    workbook = load_workbook(output)
    assert workbook.sheetnames == [
        "Matched Jobs",
        "All Jobs",
        "Company Summary",
        "Skills Analysis",
        "Scrape Errors",
        "Page Checks",
        "Report Info",
    ]
    assert workbook["Matched Jobs"].max_row == 2
    assert workbook["Matched Jobs"]["B2"].value == "Senior Data Analyst"
    assert workbook["Matched Jobs"]["D1"].value == "Resume Match Score (%)"
    assert workbook["Matched Jobs"]["J1"].value == "Application Status"
    assert workbook["Matched Jobs"]["J2"].value == "Not recorded"
    assert "does not submit an application" in (
        workbook["Matched Jobs"]["J1"].comment.text
    )
    assert workbook["Company Summary"]["E2"].value == 3
    assert workbook["Company Summary"]["F2"].value == 2
    assert (
        workbook["Matched Jobs"]["I2"].hyperlink.target
        == "https://jobs.example.com/jobs/71"
    )
    assert (
        workbook["Matched Jobs"]["I2"].value
        == "https://jobs.example.com/jobs/71"
    )
    assert (
        workbook["Matched Jobs"]["K2"].hyperlink.target
        == "https://jobs.example.com/jobs/71"
    )
    assert workbook["Matched Jobs"].freeze_panes == "A2"
    assert workbook["Matched Jobs"].auto_filter.ref.startswith("A1:")
    assert workbook["Matched Jobs"].column_dimensions["B"].width >= 30
    assert workbook["All Jobs"].max_row == 3
    assert "Page Checks" in workbook.sheetnames
    assert workbook["Report Info"]["B2"].value


def test_ats_adapters_parse_greenhouse_and_lever_public_job_shapes():
    greenhouse_url = GreenhouseAdapter.api_url(
        "https://boards.greenhouse.io/example"
    )
    assert greenhouse_url == (
        "https://boards-api.greenhouse.io/v1/boards/example/jobs?content=true"
    )
    greenhouse_jobs = GreenhouseAdapter.parse_jobs(
        {
            "jobs": [{
                "title": "Data Analyst",
                "location": {"name": "Bengaluru, India"},
                "content": "<p>Use SQL and Python.</p>",
                "absolute_url": "https://boards.greenhouse.io/example/jobs/1",
            }]
        },
        "Example",
        "https://boards.greenhouse.io/example",
    )
    assert greenhouse_jobs[0]["ats_platform"] == "Greenhouse"
    assert greenhouse_jobs[0]["location"] == "Bengaluru, India"
    assert greenhouse_jobs[0]["description"] == "Use SQL and Python."

    lever_url = LeverAdapter.api_url("https://jobs.eu.lever.co/example")
    assert lever_url == (
        "https://api.eu.lever.co/v0/postings/example?mode=json"
    )
    lever_jobs = LeverAdapter.parse_jobs(
        [{
            "text": "Python Developer",
            "descriptionPlain": "Build software with Python.",
            "createdAt": 1735689600000,
            "hostedUrl": "https://jobs.eu.lever.co/example/123",
            "categories": {
                "location": "London",
                "commitment": "Full-time",
            },
        }],
        "Example",
        "https://jobs.eu.lever.co/example",
    )
    assert lever_jobs[0]["ats_platform"] == "Lever"
    assert lever_jobs[0]["location"] == "London"
    assert lever_jobs[0]["employment_type"] == "Full-time"
    assert lever_jobs[0]["posted"].startswith("2025-01-01")

    workday_url = "https://example.wd5.myworkdayjobs.com/External"
    assert WorkdayAdapter.matches(workday_url)
    assert adapter_for_url(workday_url) is WorkdayAdapter


def test_javascript_fallback_extracts_rendered_public_listings(monkeypatch):
    scraper = CompanyCareersScraper(request_delay_seconds=0)
    static_html = (
        '<html><body><div id="root"></div>'
        "<script>window.__APP__ = true;</script></body></html>"
    )
    rendered_html = (
        '<script type="application/ld+json">'
        + json.dumps({
            "@type": "JobPosting",
            "title": "Python Developer",
            "description": (
                "<p>Build and maintain data services with Python. "
                "Work with a cross-functional engineering team.</p>"
            ),
            "url": "https://jobs.example.com/jobs/42",
        })
        + "</script>"
    )
    monkeypatch.setattr(scraper, "_fetch", lambda _url: static_html)
    monkeypatch.setattr(
        scraper,
        "_fetch_rendered",
        lambda _url: rendered_html,
    )

    jobs, pages_read = scraper.scrape_company(
        "Example",
        "https://example.com/careers",
    )

    assert pages_read == 1
    assert jobs[0]["title"] == "Python Developer"
    assert jobs[0]["checked_at"]
    assert [check["method"] for check in scraper.page_checks] == [
        "Static HTML",
        "Playwright",
    ]


def test_scraper_follows_same_host_next_page_within_limit(monkeypatch):
    posting = {
        "@type": "JobPosting",
        "title": "Data Analyst",
        "description": (
            "<p>Use SQL and Python to analyze product data and share "
            "clear insights with the team.</p>"
        ),
        "url": "https://example.com/jobs/123",
    }
    pages = {
        "https://example.com/careers": (
            '<a href="/careers?page=2" rel="next">Next</a>'
        ),
        "https://example.com/careers?page=2": (
            '<script type="application/ld+json">'
            + json.dumps(posting)
            + "</script>"
        ),
    }
    visited_urls = []
    scraper = CompanyCareersScraper(
        request_delay_seconds=0,
        max_pages_per_company=2,
    )

    def fetch(url):
        visited_urls.append(url)
        return pages[url]

    monkeypatch.setattr(scraper, "_fetch", fetch)

    jobs, pages_read = scraper.scrape_company(
        "Example",
        "https://example.com/careers",
    )

    assert pages_read == 2
    assert visited_urls == [
        "https://example.com/careers",
        "https://example.com/careers?page=2",
    ]
    assert jobs[0]["job_url"] == "https://example.com/jobs/123"


def test_access_restriction_does_not_trigger_rendered_retry(monkeypatch):
    scraper = CompanyCareersScraper(request_delay_seconds=0)
    rendered_calls = []

    def blocked(_url):
        raise AccessRestrictionError("HTTP 403")

    monkeypatch.setattr(scraper, "_fetch", blocked)
    monkeypatch.setattr(
        scraper,
        "_fetch_rendered",
        lambda _url: rendered_calls.append(_url),
    )

    jobs, pages_read = scraper.scrape_company(
        "Example",
        "https://example.com/careers",
    )

    assert jobs == []
    assert pages_read == 1
    assert rendered_calls == []
    assert scraper.page_checks[0]["status"] == "Failed"


def test_keywords_country_and_inclusive_threshold_are_configurable():
    job = {
        "title": "Data Analyst",
        "description": "Use SQL and Python to prepare reports.",
    }
    assert matches_search_keywords(job, ["Python Developer", "SQL"])
    assert not matches_search_keywords(job, ["Java Developer"])
    assert matches_country("Bengaluru, India", "India")
    assert matches_country("London, United Kingdom", "United Kingdom")
    assert not matches_country("London", "United Kingdom")
    assert not score_passes_threshold(70, 70)
    assert score_passes_threshold(70, 70, include_equal_score=True)


def test_job_evaluator_exposes_its_weighted_explanation():
    evaluator = JobEvaluator(
        candidate_skills=["Python"],
        target_roles=["Data Analyst"],
        preferred_locations=["Bengaluru"],
        preferred_work_modes=["Remote"],
        candidate_min_experience=0,
        candidate_max_experience=2,
        candidate_education=["Bachelor of Science"],
    )
    evaluation = evaluator.evaluate({
        "title": "Data Analyst",
        "location": "Bengaluru, India",
        "experience": "0-2 years",
        "skills": ["Python", "SQL"],
        "education": ["Bachelor of Science"],
        "posted": "today",
    })

    breakdown = evaluation["score_breakdown"]
    assert [component["factor"] for component in breakdown] == [
        "Role",
        "Skills",
        "Experience",
        "Location",
        "Education",
        "Freshness",
    ]
    assert next(
        component["score"]
        for component in breakdown
        if component["factor"] == "Skills"
    ) == 50
    weighted_score = sum(
        component["score"] * component["weight"]
        for component in breakdown
    ) / sum(component["weight"] for component in breakdown)
    assert round(weighted_score, 2) == evaluation["final_score"]
    assert evaluation["role_match"]["matched_role"] == "data analyst"
    assert evaluation["experience_match"]["match"] is True
    assert evaluation["location_match"]["match"] is True
    assert evaluation["education_match"]["match"] is True
    assert any("Skills: 1 matched, 1 missing" in reason
               for reason in evaluation["matching_reasons"])

    unknown_requirements = evaluator.evaluate({
        "title": "Data Analyst",
        "skills": [],
    })
    unknown_factors = {
        component["factor"]: component["score"]
        for component in unknown_requirements["score_breakdown"]
    }
    assert unknown_factors["Skills"] == 50
    assert "Education" not in unknown_factors
    assert "Freshness" not in unknown_factors
    assert any(
        "omitted from the score" in reason
        for reason in unknown_requirements["matching_reasons"]
    )


def test_company_report_can_include_equal_threshold_and_page_checks(tmp_path):
    output = tmp_path / "inclusive_company_jobs.xlsx"
    export_company_careers_report(
        [{
            "company": "Example",
            "title": "Data Analyst",
            "match_score": 70,
            "job_url": "https://jobs.example.com/jobs/70",
            "ats_platform": "Greenhouse",
            "checked_at": "2026-12-01T10:00:00+05:30",
            "score_category": "Moderate Match",
            "role_match": True,
            "matched_target_role": "Data Analyst",
            "experience_match": True,
            "location_preference_match": True,
            "matched_location_preference": "Bengaluru",
            "education_match": True,
            "education_match_score": 100,
            "matched_education": ["Bachelor of Science"],
            "required_education": ["Bachelor of Science"],
            "freshness_score": 60,
            "score_breakdown": [
                {"factor": "Skills", "score": 50, "weight": 0.3},
                {"factor": "Experience", "score": 100, "weight": 0.2},
            ],
            "matching_reasons": [
                "Target role matched: Data Analyst.",
                "Experience requirement fits the candidate range (0-2 years).",
            ],
        }],
        [{
            "company": "Example",
            "careers_url": "https://example.com/careers",
            "status": "Complete",
            "matched_jobs": 1,
        }],
        minimum_score=70,
        output_path=output,
        include_equal_score=True,
        page_checks=[{
            "company": "Example",
            "url": "https://example.com/careers",
            "checked_at": "2026-12-01T10:00:00+05:30",
            "method": "Static HTML",
            "ats_platform": "Company careers page",
            "status": "Checked",
            "jobs_found": 1,
        }],
    )
    workbook = load_workbook(output)
    assert workbook["Matched Jobs"].max_row == 2
    matched = workbook["Matched Jobs"]
    headers = {cell.value: cell.column for cell in matched[1]}
    assert matched.cell(2, headers["ATS Platform"]).value == "Greenhouse"
    assert matched.cell(2, headers["Page Checked"]).value == (
        "2026-12-01T10:00:00+05:30"
    )
    assert matched.cell(2, headers["Score Category"]).value == "Moderate Match"
    assert matched.cell(2, headers["Role Match"]).value == "Yes"
    assert matched.cell(2, headers["Skill Component Score (%)"]).value == 50
    assert matched.cell(2, headers["Experience Match"]).value == "Yes"
    assert matched.cell(2, headers["Location Preference Match"]).value == "Yes"
    assert matched.cell(2, headers["Scoring Breakdown"]).value == (
        "Skills: 50 x 0.3; Experience: 100 x 0.2"
    )
    assert "not an employer ATS score" in (
        matched.cell(1, headers["Resume Match Score (%)"]).comment.text
    )
    assert workbook["Company Summary"]["G1"].value == "Jobs At/Above 70%"
    assert workbook["Page Checks"]["C2"].value == "2026-12-01T10:00:00+05:30"


def test_company_report_deduplicates_and_preserves_tracking_fields(tmp_path):
    output = tmp_path / "company_jobs_refresh.xlsx"
    original_job = {
        "company": "Example",
        "title": "Data Analyst",
        "location": "Bengaluru",
        "match_score": 81,
        "matching_skills": ["Python"],
        "missing_skills": ["Tableau"],
        "job_url": "https://example.com/jobs/1",
    }
    export_company_careers_report(
        [original_job, dict(original_job, title="Duplicate listing")],
        [],
        output_path=output,
    )
    workbook = load_workbook(output)
    sheet = workbook["All Jobs"]
    headers = {cell.value: cell.column for cell in sheet[1]}
    sheet.cell(2, headers["Application Status"]).value = "Applied manually"
    sheet.cell(2, headers["Application Date"]).value = "2026-11-30"
    sheet.cell(2, headers["Follow-up Date"]).value = "2026-12-05"
    sheet.cell(2, headers["Notes"]).value = "Followed up by email"
    workbook.save(output)
    workbook.close()

    refreshed_job = dict(
        original_job,
        job_url="https://EXAMPLE.com/jobs/1#apply",
        match_score=84,
    )
    export_company_careers_report(
        [refreshed_job, dict(refreshed_job, title="Duplicate listing")],
        [],
        output_path=output,
    )

    refreshed = load_workbook(output)
    all_jobs = refreshed["All Jobs"]
    headers = {cell.value: cell.column for cell in all_jobs[1]}
    assert all_jobs.max_row == 2
    assert all_jobs.cell(2, headers["Resume Match Score (%)"]).value == 84
    assert all_jobs.cell(2, headers["Application Status"]).value == (
        "Applied manually"
    )
    assert all_jobs.cell(2, headers["Application Date"]).value == "2026-11-30"
    assert all_jobs.cell(2, headers["Follow-up Date"]).value == "2026-12-05"
    assert all_jobs.cell(2, headers["Notes"]).value == "Followed up by email"
    assert refreshed["Matched Jobs"].max_row == 2
    assert refreshed["Report Info"]["B2"].value
