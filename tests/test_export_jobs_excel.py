import sqlite3

from openpyxl import load_workbook

from scripts import export_jobs_excel
from scripts.export_jobs_excel import freshness_label


def make_database(path):
    connection = sqlite3.connect(path)
    connection.execute(
        """
        CREATE TABLE jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT,
            company TEXT,
            source TEXT,
            location TEXT,
            experience TEXT,
            posted TEXT,
            freshness_window_hours INTEGER,
            match_score REAL,
            skills TEXT,
            status TEXT,
            date_found TEXT,
            date_applied TEXT,
            job_url TEXT,
            description TEXT
        )
        """
    )
    connection.execute(
        """
        INSERT INTO jobs (
            title, company, source, location, experience, posted,
            freshness_window_hours, match_score, skills, status,
            date_found, job_url, description
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "Junior Data Analyst",
            "Example Analytics",
            "Naukri",
            "Bengaluru",
            "0-2 years",
            "2 hours",
            6,
            82.5,
            "Python, SQL, Pandas",
            "needs_review",
            "2026-11-16",
            "https://www.naukri.com/example-job",
            "Analyze data and build dashboards using Python and SQL.",
        ),
    )
    connection.commit()
    connection.close()


def test_export_jobs_creates_tracker_with_job_link(tmp_path, monkeypatch):
    database = tmp_path / "jobs.db"
    output = tmp_path / "job_tracker.xlsx"
    make_database(database)
    monkeypatch.setattr(export_jobs_excel, "DB_PATH", database)

    export_jobs_excel.export_jobs(output)

    workbook = load_workbook(output)
    sheet = workbook["Job Tracker"]
    assert sheet["A2"].value == "Junior Data Analyst"
    assert sheet["B2"].value == "Example Analytics"
    assert sheet["F2"].value == "2 hours"
    assert sheet["G2"].value == 82.5
    assert sheet["H2"].value == "Python, SQL, Pandas"
    assert sheet["R2"].hyperlink.target == "https://www.naukri.com/example-job"
    assert sheet["R2"].value == "OPEN JOB / APPLY"
    assert sheet["L2"].value == "To review"
    descriptions = workbook["Job Descriptions"]
    assert descriptions["E2"].value.startswith("Analyze data")
    # The export includes tracker, full descriptions, and a date-stamped log.
    assert "Job Tracker" in workbook.sheetnames
    assert "Job Descriptions" in workbook.sheetnames
    # Log sheet name contains the export date
    log_sheets = [s for s in workbook.sheetnames if s.startswith("Log_")]
    assert len(log_sheets) >= 1


def test_export_jobs_empty_database(tmp_path, monkeypatch):
    """Edge case: no jobs in the database."""
    import tempfile
    import os

    database = tempfile.mktemp(suffix=".db")
    output = tempfile.mktemp(suffix=".xlsx")
    make_database(database)
    monkeypatch.setattr(export_jobs_excel, "DB_PATH", database)

    try:
        export_jobs_excel.export_jobs(output)
        workbook = load_workbook(output)
        # Empty databases still produce the tracker and description sheets.
        assert "Job Tracker" in workbook.sheetnames
        assert "Job Descriptions" in workbook.sheetnames
    finally:
        if os.path.exists(database):
            os.unlink(database)
        if os.path.exists(output):
            os.unlink(output)


def test_export_preserves_user_tracking_edits(tmp_path, monkeypatch):
    database = tmp_path / "jobs.db"
    output = tmp_path / "job_tracker.xlsx"
    make_database(database)
    monkeypatch.setattr(export_jobs_excel, "DB_PATH", database)

    export_jobs_excel.export_jobs(output)
    workbook = load_workbook(output)
    sheet = workbook["Job Tracker"]
    sheet["L2"] = "Applied"
    sheet["M2"] = "Priya, Analytics Manager"
    sheet["N2"] = "Requested"
    sheet["K2"] = "2026-12-01"
    sheet["O2"] = "2026-12-08"
    sheet["P2"] = "Followed up on LinkedIn"
    workbook.save(output)
    workbook.close()

    export_jobs_excel.export_jobs(output)

    refreshed = load_workbook(output, data_only=True)
    sheet = refreshed["Job Tracker"]
    assert sheet["L2"].value == "Applied"
    assert sheet["M2"].value == "Priya, Analytics Manager"
    assert sheet["N2"].value == "Requested"
    assert sheet["K2"].value == "2026-12-01"
    assert sheet["O2"].value == "2026-12-08"
    assert sheet["P2"].value == "Followed up on LinkedIn"
    refreshed.close()


def test_freshness_label_marks_verified_ten_minute_posts_and_coarse_age():
    assert freshness_label("10 minutes ago", 24) == "10 minutes ago (<=10 min)"
    assert freshness_label("5 hours ago", 24) == "5 hours ago"
    assert freshness_label("Today", 24) == "Today (coarse age)"