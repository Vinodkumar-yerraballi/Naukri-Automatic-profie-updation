import sqlite3
from datetime import date

import pytest

from dashboard.data import (
    count_by,
    dashboard_metrics,
    filter_jobs,
    load_jobs,
    parse_posted_date,
    score_distribution,
)
from dashboard.errors import DashboardDataError
from dashboard.skills_gap import (
    skills_gap_analysis,
    skills_gap_summary,
)
from dashboard.tracker import (
    load_application_tracker_history,
    save_application_tracker_entry,
)


def test_load_jobs_reads_existing_rows_without_writing(tmp_path):
    database_path = tmp_path / "jobs.db"
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                id INTEGER PRIMARY KEY,
                title TEXT,
                job_url TEXT,
                company TEXT,
                match_score REAL,
                status TEXT,
                source TEXT,
                date_found TEXT,
                posted TEXT,
                skills TEXT
            )
            """
        )
        connection.execute(
            """
            INSERT INTO jobs
                (title, job_url, company, match_score, status, source,
                 date_found, posted, skills)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "Data Analyst",
                "https://example.test/jobs/1",
                "Example",
                82,
                "REVIEW",
                "Naukri",
                "2026-12-01T10:00:00",
                "today",
                "Python, SQL",
            ),
        )

    rows = load_jobs(database_path)

    assert len(rows) == 1
    assert rows[0]["match_score"] == 82
    assert rows[0]["skills"] == "Python, SQL"
    assert not list(tmp_path.glob("jobs.db-*"))


def test_load_jobs_does_not_create_missing_database(tmp_path):
    database_path = tmp_path / "not-created.db"

    assert load_jobs(database_path) == []
    assert not database_path.exists()


def test_load_jobs_reports_incompatible_jobs_schema(tmp_path):
    database_path = tmp_path / "jobs.db"
    with sqlite3.connect(database_path) as connection:
        connection.execute("CREATE TABLE jobs (id INTEGER PRIMARY KEY)")

    with pytest.raises(DashboardDataError, match="missing required columns"):
        load_jobs(database_path)


def test_filters_combine_text_score_status_and_posting_date():
    jobs = [
        {
            "title": "Senior Data Analyst",
            "company": "Example Co",
            "location": "Bengaluru",
            "experience": "2 years",
            "source": "Naukri",
            "status": "REVIEW",
            "match_score": 82,
            "posted": "2 days ago",
        },
        {
            "title": "Data Analyst",
            "company": "Other Co",
            "location": "Remote",
            "experience": "0 years",
            "source": "Shine",
            "status": "APPLIED",
            "match_score": 76,
            "posted": "2026-11-28",
        },
        {
            "title": "Data Analyst",
            "company": "Example Co",
            "location": "Bengaluru",
            "experience": "2 years",
            "source": "Naukri",
            "status": "REVIEW",
            "match_score": None,
            "posted": "",
        },
    ]

    result = filter_jobs(
        jobs,
        title="analyst",
        company="example",
        location="beng",
        platform="Naukri",
        experience="2 years",
        status="REVIEW",
        minimum_score=80,
        posted_after=date(2026, 11, 28),
        posted_before=date(2026, 11, 30),
        today=date(2026, 11, 30),
    )

    assert [job["match_score"] for job in result] == [82]


def test_metrics_and_charts_only_count_recorded_values():
    jobs = [
        {
            "date_found": "2026-12-01T09:00:00",
            "match_score": 90,
            "status": "APPLIED",
            "source": "Naukri",
            "company": "Example",
        },
        {
            "date_found": "2026-12-01T10:00:00",
            "match_score": 65,
            "status": "INTERVIEW",
            "source": "Naukri",
            "company": "Other",
        },
        {
            "date_found": "2026-11-30T10:00:00",
            "match_score": None,
            "status": "APPLICATION_UNCONFIRMED",
            "source": "",
            "company": "",
        },
    ]

    assert dashboard_metrics(jobs, 75, today=date(2026, 12, 1)) == {
        "total": 3,
        "new_today": 2,
        "matched": 2,
        "above_threshold": 1,
        "applied": 1,
        "interviews": 1,
    }
    assert count_by(jobs, "source") == {"Naukri": 2, "Unknown": 1}
    assert score_distribution(jobs) == {
        "0-19": 0,
        "20-39": 0,
        "40-59": 0,
        "60-79": 1,
        "80-100": 1,
    }


def test_invalid_scores_are_not_presented_as_profile_matches():
    jobs = [
        {"match_score": -1},
        {"match_score": 101},
        {"match_score": "not a score"},
    ]

    assert dashboard_metrics(jobs, 75, today=date(2026, 12, 1)) == {
        "total": 3,
        "new_today": 0,
        "matched": 0,
        "above_threshold": 0,
        "applied": 0,
        "interviews": 0,
    }


def test_posted_date_parses_iso_relative_and_unavailable_values():
    today = date(2026, 12, 1)

    assert parse_posted_date("2026-11-29T09:00:00", today) == date(
        2026, 11, 29
    )
    assert parse_posted_date("3 days ago", today) == date(2026, 11, 28)
    assert parse_posted_date("4 hours ago", today) == today
    assert parse_posted_date("not supplied", today) is None


def test_skills_gap_counts_actual_jobs_and_candidate_skills():
    result = skills_gap_summary(
        [
            {"skills": "Python, SQL, Power BI"},
            {"skills": "Python; Tableau"},
            {"skills": ""},
        ],
        {"programming": ["Python", "SQL"]},
    )

    assert result == [
        {
            "Skill": "Python",
            "Jobs requesting skill": 2,
            "In candidate profile": True,
        },
        {
            "Skill": "SQL",
            "Jobs requesting skill": 1,
            "In candidate profile": True,
        },
        {
            "Skill": "Power BI",
            "Jobs requesting skill": 1,
            "In candidate profile": False,
        },
        {
            "Skill": "Tableau",
            "Jobs requesting skill": 1,
            "In candidate profile": False,
        },
    ]


def test_skills_gap_analysis_ranks_only_observed_target_role_demand():
    analysis = skills_gap_analysis(
        [
            {
                "title": "Senior Data Analyst",
                "skills": "Python, SQL, Python",
            },
            {
                "title": "Data Scientist",
                "skills": "Python, Tableau",
            },
            {
                "title": "Software Developer",
                "skills": "Java",
            },
        ],
        {"technical": ["Python", "Power BI"]},
        ["Data Analyst", "Data Scientist"],
    )

    assert analysis["jobs_analyzed"] == 3
    assert analysis["jobs_with_skill_data"] == 3
    assert analysis["target_role_jobs_with_skill_data"] == 2
    assert analysis["candidate_skills"] == [
        {
            "Skill": "Python",
            "Jobs requesting skill": 2,
            "Target-role jobs requesting skill": 2,
        },
        {
            "Skill": "Power BI",
            "Jobs requesting skill": 0,
            "Target-role jobs requesting skill": 0,
        },
    ]
    assert analysis["learning_priorities"] == [
        {
            "Priority": 1,
            "Skill": "SQL",
            "Jobs requesting skill": 1,
            "Target-role jobs requesting skill": 1,
        },
        {
            "Priority": 2,
            "Skill": "Tableau",
            "Jobs requesting skill": 1,
            "Target-role jobs requesting skill": 1,
        },
    ]
    assert all(
        row["Skill"] != "Java"
        for row in analysis["learning_priorities"]
    )


def test_skills_gap_uses_stored_description_when_extracted_skills_missing():
    analysis = skills_gap_analysis(
        [
            {
                "title": "Data Engineer",
                "skills": "",
                "description": (
                    "Required skills include Python and PostgreSQL."
                ),
            }
        ],
        {"technical": ["Python"]},
        ["Data Engineer"],
    )

    assert analysis["jobs_with_skill_data"] == 1
    assert analysis["target_role_jobs_with_skill_data"] == 1
    skill_names = {row["Skill"] for row in analysis["skills"]}
    assert {"Python", "PostgreSQL"}.issubset(skill_names)
    assert analysis["learning_priorities"] == [
        {
            "Priority": 1,
            "Skill": "PostgreSQL",
            "Jobs requesting skill": 1,
            "Target-role jobs requesting skill": 1,
        }
    ]


def test_skills_gap_does_not_infer_target_role_demand_without_matching_jobs():
    analysis = skills_gap_analysis(
        [{"title": "Product Designer", "skills": "Figma"}],
        {},
        ["Data Analyst"],
    )

    assert analysis["target_role_jobs_with_skill_data"] == 0
    assert analysis["target_role_skills"] == []
    assert analysis["learning_priorities"] == []


def _create_tracker_database(database_path, status="REVIEW"):
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                id INTEGER PRIMARY KEY,
                title TEXT NOT NULL,
                job_url TEXT UNIQUE NOT NULL,
                status TEXT,
                date_applied TEXT
            )
            """
        )
        connection.execute(
            """
            INSERT INTO jobs (title, job_url, status, date_applied)
            VALUES (?, ?, ?, ?)
            """,
            (
                "Data Analyst",
                "https://example.test/jobs/tracker",
                status,
                "2026-11-20T09:00:00+05:30",
            ),
        )


def test_tracker_saves_explicit_details_and_appends_status_history(tmp_path):
    database_path = tmp_path / "jobs.db"
    _create_tracker_database(database_path)

    details_result = save_application_tracker_entry(
        "https://example.test/jobs/tracker",
        database_path=database_path,
        application_date="2026-11-20",
        notes="Recruiter referral",
        referral_contact="A. Contact",
        follow_up_date="2026-12-05",
        interview_details="",
    )
    status_result = save_application_tracker_entry(
        "https://example.test/jobs/tracker",
        database_path=database_path,
        status="INTERVIEW",
        application_date="2026-11-20",
        notes="Recruiter referral",
        referral_contact="A. Contact",
        follow_up_date="2026-12-05",
        interview_details="Technical round on 2026-12-08",
    )

    assert details_result == {
        "changed": True,
        "status_changed": False,
        "previous_status": "REVIEW",
        "status": "REVIEW",
    }
    assert status_result == {
        "changed": True,
        "status_changed": True,
        "previous_status": "REVIEW",
        "status": "INTERVIEW",
    }
    jobs = load_jobs(database_path)
    assert jobs[0]["status"] == "INTERVIEW"
    assert jobs[0]["application_date"] == "2026-11-20T09:00:00+05:30"
    assert jobs[0]["notes"] == "Recruiter referral"
    assert jobs[0]["referral_contact"] == "A. Contact"
    assert jobs[0]["follow_up_date"] == "2026-12-05"
    assert jobs[0]["interview_details"] == "Technical round on 2026-12-08"

    history = load_application_tracker_history(
        "https://example.test/jobs/tracker", database_path
    )
    assert len(history) == 2
    assert history[0]["status"] == "INTERVIEW"
    assert history[0]["change_type"] == "status_changed"
    assert history[0]["interview_details"] == "Technical round on 2026-12-08"
    assert history[1]["status"] == "REVIEW"
    assert history[1]["change_type"] == "details_updated"
    assert history[1]["notes"] == "Recruiter referral"


def test_tracker_does_not_change_status_without_explicit_selection(tmp_path):
    database_path = tmp_path / "jobs.db"
    _create_tracker_database(database_path, status="APPLICATION_UNCONFIRMED")

    result = save_application_tracker_entry(
        "https://example.test/jobs/tracker",
        database_path=database_path,
        notes="Waiting for confirmation",
    )

    assert result["status_changed"] is False
    assert result["status"] == "APPLICATION_UNCONFIRMED"
    assert load_jobs(database_path)[0]["status"] == "APPLICATION_UNCONFIRMED"


def test_tracker_supports_legacy_jobs_schema_without_application_date(
    tmp_path,
):
    database_path = tmp_path / "legacy-jobs.db"
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            """
            CREATE TABLE jobs (
                id INTEGER PRIMARY KEY,
                title TEXT NOT NULL,
                job_url TEXT UNIQUE NOT NULL,
                status TEXT
            )
            """
        )
        connection.execute(
            """
            INSERT INTO jobs (title, job_url, status)
            VALUES (?, ?, ?)
            """,
            (
                "Data Analyst",
                "https://example.test/jobs/legacy",
                "FOUND",
            ),
        )

    result = save_application_tracker_entry(
        "https://example.test/jobs/legacy",
        database_path=database_path,
        notes="Legacy database is still editable",
    )

    assert result["changed"] is True
    assert result["status"] == "FOUND"
    loaded_job = load_jobs(database_path)[0]
    assert loaded_job["application_date"] == ""
    assert loaded_job["notes"] == "Legacy database is still editable"


def test_tracker_rejects_invalid_dates_without_writing_history(tmp_path):
    database_path = tmp_path / "jobs.db"
    _create_tracker_database(database_path)

    with pytest.raises(DashboardDataError, match="Follow-up date"):
        save_application_tracker_entry(
            "https://example.test/jobs/tracker",
            database_path=database_path,
            follow_up_date="next Friday",
        )

    assert load_application_tracker_history(
        "https://example.test/jobs/tracker", database_path
    ) == []
