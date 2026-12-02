import json
from pathlib import Path

import yaml
from streamlit.testing.v1 import AppTest

from dashboard.app import _filtered_jobs, _job_frame


def test_dashboard_renders_every_navigation_page(tmp_path, monkeypatch):
    pages = (
        "Dashboard",
        "My Profile",
        "Job Search",
        "Company Careers",
        "Matched Jobs",
        "Resume Assistant",
        "Application Tracker",
        "Skills Gap Analysis",
        "Settings",
        "About / Contribute",
    )
    root = tmp_path
    config_dir = root / "config"
    config_dir.mkdir()
    (root / "data").mkdir()
    (config_dir / "profile.yaml").write_text(
        yaml.safe_dump({
            "candidate": {"name": "Test Candidate"},
            "target_roles": ["Data Analyst"],
            "skills": {"technical": ["Python"]},
            "education": ["Test degree"],
        }),
        encoding="utf-8",
    )
    (config_dir / "job_preferences.yaml").write_text(
        yaml.safe_dump({
            "job_search": {"roles": ["Data Analyst"]},
            "matching": {"minimum_score": 75},
        }),
        encoding="utf-8",
    )
    (config_dir / "company_careers.json").write_text(
        json.dumps({"settings": {"enabled": False}, "companies": []}),
        encoding="utf-8",
    )
    monkeypatch.setenv("AI_JOB_ASSISTANT_ROOT", str(root))

    app_path = Path(__file__).resolve().parents[1] / "dashboard" / "app.py"
    app = AppTest.from_file(app_path, default_timeout=30).run()
    assert not app.exception, app.exception

    for page in pages:
        app.sidebar.radio[0].set_value(page).run()
        assert not app.exception, (page, app.exception)


def test_filtered_jobs_applies_platform_and_status_filters():
    jobs = [
        {
            "title": "Data Analyst",
            "company": "Example",
            "location": "Bengaluru",
            "experience": "2 years",
            "source": "Naukri",
            "status": "Applied",
            "match_score": 85,
        },
        {
            "title": "Data Analyst",
            "company": "Example",
            "location": "Bengaluru",
            "experience": "2 years",
            "source": "Foundit",
            "status": "Discovered",
            "match_score": 85,
        },
    ]

    filtered = _filtered_jobs(
        jobs,
        {
            "platform": ["naukri"],
            "status": ["applied"],
        },
    )

    assert [job["source"] for job in filtered] == ["Naukri"]


def test_job_frame_converts_match_scores_to_numbers_and_keeps_table_shape():
    frame = _job_frame([
        {"title": "Data Analyst", "match_score": "85.5"},
        {"title": "Python Developer", "match_score": "unknown"},
    ])

    assert frame.columns.tolist() == [
        "title",
        "company",
        "location",
        "experience",
        "source",
        "posted",
        "match_score",
        "status",
        "date_found",
        "job_url",
    ]
    assert frame.loc[0, "match_score"] == 85.5
    assert frame.loc[1, "match_score"] != frame.loc[1, "match_score"]
