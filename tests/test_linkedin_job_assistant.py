import pytest
from openpyxl import load_workbook

import main
from scripts import export_jobs_excel
from src.ingestion.linkedin_job_assistant import (
    format_outreach_drafts,
    validate_linkedin_job_url,
)


def test_validate_linkedin_job_url_accepts_job_listing():
    url = "https://www.linkedin.com/jobs/view/123456/"
    assert validate_linkedin_job_url(url) == url


@pytest.mark.parametrize(
    "url",
    [
        "http://www.linkedin.com/jobs/view/123",
        "https://linkedin.com/in/someone",
        "https://example.com/jobs/view/123",
        "https://www.linkedin.com.evil.example/jobs/view/123",
        "https://user@www.linkedin.com/jobs/view/123",
        "https://www.linkedin.com:443/jobs/view/123",
    ],
)
def test_validate_linkedin_job_url_rejects_non_job_or_non_linkedin_urls(url):
    with pytest.raises(ValueError, match="LinkedIn job URL"):
        validate_linkedin_job_url(url)


def test_outreach_drafts_are_editable_and_not_sent():
    drafts = format_outreach_drafts("Data Analyst", "Example Co")

    assert "These are drafts only" in drafts
    assert "[specific reason based on the job description]" in drafts
    assert "[accurate example from your resume]" in drafts
    assert "[Data Analyst]" in drafts
    assert "[Example Co]" in drafts
    assert "would you be willing to refer me?" in drafts


def test_linkedin_import_saves_job_and_local_outreach_draft(
    monkeypatch,
    tmp_path,
):
    class ConfigManager:
        def get_job_search_config(self):
            return {
                "locations": ["Bengaluru"],
                "work_modes": [],
                "experience": {"minimum": 0, "maximum": 2},
            }

    class ProfileManager:
        def __init__(self, path):
            assert path == "config/profile.yaml"

        def load_profile(self):
            pass

        def get_all_skills(self):
            return ["Python", "SQL"]

        def get_target_roles(self):
            return ["Data Analyst"]

        def get_education(self):
            return []

    class JobScorer:
        role_weight = 1
        skill_weight = 1
        experience_weight = 1
        location_weight = 1
        education_weight = 1
        freshness_weight = 1

        def calculate_score(self, **scores):
            return 75

        def get_score_category(self, score):
            return "test"

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(main, "ConfigManager", ConfigManager)
    monkeypatch.setattr(main, "ProfileManager", ProfileManager)
    monkeypatch.setattr(
        "src.matching.job_evaluator.JobScorer",
        JobScorer,
    )
    repository_type = main.JobRepository
    database = tmp_path / "data" / "linkedin_jobs.db"
    monkeypatch.setattr(
        main,
        "JobRepository",
        lambda: repository_type(str(database)),
    )
    monkeypatch.setattr(export_jobs_excel, "DB_PATH", database)
    description = (
        "Build dashboards and analyze business data using Python and SQL. "
        "Collaborate with stakeholders to communicate reliable insights. "
    )
    prompts = iter([
        "https://www.linkedin.com/jobs/view/123456",
        "Data Analyst",
        "Example Co",
        "Bengaluru",
        "0-2 years",
        description,
        "END",
    ])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(prompts))

    main.run_linkedin_job_import()

    repository = repository_type(str(database))
    saved_job = repository.get_job_by_url(
        "https://www.linkedin.com/jobs/view/123456"
    )
    assert saved_job["source"] == "LinkedIn"
    assert saved_job["title"] == "Data Analyst"
    assert saved_job["description"]
    draft_files = list(
        (tmp_path / "data" / "processed" / "linkedin_outreach").glob("*.txt")
    )
    assert len(draft_files) == 1
    draft = draft_files[0].read_text(encoding="utf-8")
    assert "REFERRAL REQUEST" in draft
    assert "These are drafts only" in draft
    workbook = load_workbook(tmp_path / "data" / "reports" / "job_tracker.xlsx")
    assert workbook["Job Tracker"]["C2"].value == "LinkedIn"
    assert workbook["Job Descriptions"]["E2"].value
    workbook.close()
