from scripts.retry_company_careers_errors import (
    _job_from_report_row,
    _refresh_company_summaries,
)


def test_job_from_report_row_restores_experience_from_description():
    job = _job_from_report_row({
        "Company": "Example Co",
        "Job Title": "Data Analyst",
        "Location": "Bengaluru, India",
        "Experience": None,
        "Matching Skills": "Python",
        "Missing Skills": "Tableau",
        "Date Posted": "Today",
        "Job Description": (
            "The role requires 2-4 years of experience and strong Python "
            "skills."
        ),
        "Job URL": "https://example.com/jobs/123",
    })

    assert job["experience"] == "2-4 years"
    assert job["skills"] == ["Python", "Tableau"]


def test_refresh_company_summaries_restores_names_and_export_fields():
    summaries = _refresh_company_summaries(
        [
            {
                "company": "Example Co",
                "careers_url": "https://example.com/careers",
            },
            {
                "company": "No Listings",
                "careers_url": "https://none.example/jobs",
            },
        ],
        [{"Company": None, "Jobs Found": 0}],
        [
            {
                "company": "Example Co",
                "match_score": 65,
            },
            {
                "company": "Example Co",
                "match_score": 75,
            },
        ],
        [
            {
                "company": "Example Co",
                "job_url": "https://example.com/jobs/unreadable",
            },
            {
                "company": "No Listings",
                "job_url": "https://none.example/jobs/one",
            },
        ],
        threshold=70,
    )

    assert summaries == [
        {
            "company": "Example Co",
            "careers_url": "https://example.com/careers",
            "status": "Partial",
            "pages_visited": 0,
            "jobs_found": 2,
            "preferred_location_jobs": 2,
            "matched_jobs": 1,
            "details": "1 job URL(s) still unreadable; see Scrape Errors.",
        },
        {
            "company": "No Listings",
            "careers_url": "https://none.example/jobs",
            "status": "Failed",
            "pages_visited": 0,
            "jobs_found": 0,
            "preferred_location_jobs": 0,
            "matched_jobs": 0,
            "details": "1 job URL(s) still unreadable; see Scrape Errors.",
        },
    ]
