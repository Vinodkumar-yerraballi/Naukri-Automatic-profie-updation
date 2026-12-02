"""Read-only job-data access, filtering, and dashboard summaries."""

from collections import Counter
from datetime import date, timedelta
import logging
from pathlib import Path
import re
import sqlite3
from typing import Any

from dashboard.constants import DEFAULT_DATABASE_PATH, TRACKER_DETAIL_FIELDS
from dashboard.errors import DashboardDataError


logger = logging.getLogger(__name__)

JobRecord = dict[str, Any]

_JOB_FIELDS = (
    "id",
    "title",
    "company",
    "location",
    "experience",
    "job_url",
    "description",
    "skills",
    "match_score",
    "status",
    "source",
    "date_found",
    "date_applied",
    "application_date",
    "notes",
    "referral_contact",
    "follow_up_date",
    "interview_details",
    "posted",
)
_REQUIRED_JOB_FIELDS = {"title", "job_url"}


def load_jobs(
    database_path: str | Path = DEFAULT_DATABASE_PATH,
) -> list[JobRecord]:
    """Load job and tracker fields without creating or modifying the database."""
    path = Path(database_path)
    if not path.is_file():
        return []

    connection: sqlite3.Connection | None = None
    try:
        connection = sqlite3.connect(
            path.resolve().as_uri() + "?mode=ro",
            uri=True,
            timeout=5,
        )
        connection.row_factory = sqlite3.Row
        columns = {
            row["name"]
            for row in connection.execute("PRAGMA table_info(jobs)")
        }
        if not columns:
            return []
        missing = _REQUIRED_JOB_FIELDS.difference(columns)
        if missing:
            raise DashboardDataError(
                "The local jobs table is missing required columns: "
                + ", ".join(sorted(missing))
            )

        tables = {
            row["name"]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        has_tracker_details = "dashboard_application_details" in tables
        selected_fields = [
            _select_job_field(field, columns, has_tracker_details)
            for field in _JOB_FIELDS
        ]
        order_by = "id DESC" if "id" in columns else "rowid DESC"
        join_tracker_details = (
            "LEFT JOIN dashboard_application_details AS details "
            "ON details.job_url = jobs.job_url "
            if has_tracker_details
            else ""
        )
        rows = connection.execute(
            f"SELECT {', '.join(selected_fields)} FROM jobs "
            f"{join_tracker_details} ORDER BY jobs.{order_by}"
        ).fetchall()
        return [dict(row) for row in rows]
    except sqlite3.Error as error:
        logger.exception(
            "Failed to read dashboard jobs",
            extra={"database": path.name},
        )
        raise DashboardDataError(
            f"Could not read the local jobs database at {path}: {error}"
        ) from error
    finally:
        if connection is not None:
            connection.close()


def _select_job_field(
    field: str,
    job_columns: set[str],
    has_tracker_details: bool,
) -> str:
    if field == "application_date":
        if has_tracker_details:
            if "date_applied" in job_columns:
                expression = (
                    "COALESCE(details.application_date, jobs.date_applied)"
                )
            else:
                expression = "details.application_date"
            return f"{expression} AS application_date"
        if "date_applied" in job_columns:
            return "jobs.date_applied AS application_date"
        return "NULL AS application_date"
    if field in TRACKER_DETAIL_FIELDS[1:] and has_tracker_details:
        return f"details.{field} AS {field}"
    if field in job_columns:
        return f"jobs.{field} AS {field}"
    return f"NULL AS {field}"


def parse_match_score(value: Any) -> float | None:
    """Convert a stored score to a finite number, or return None."""
    try:
        score = float(value)
    except (TypeError, ValueError):
        return None
    if not 0 <= score <= 100:
        return None
    return score


def parse_posted_date(value: Any, today: date | None = None) -> date | None:
    """Parse common absolute and relative posting dates when available."""
    if not value:
        return None
    today = today or date.today()
    text = str(value).strip().casefold()
    if text in {"today", "just now", "just posted"} or re.search(
        r"\b(?:hour|hours|hr|hrs|minute|minutes|min|mins)\b", text
    ):
        return today
    if text == "yesterday":
        return today - timedelta(days=1)

    absolute_date = re.match(r"^(\d{4}-\d{2}-\d{2})", text)
    if absolute_date:
        try:
            return date.fromisoformat(absolute_date.group(1))
        except ValueError:
            return None

    relative_days = re.match(r"^(\d+)\s+days?\b", text)
    if relative_days:
        return today - timedelta(days=int(relative_days.group(1)))
    return None


def filter_jobs(
    jobs: list[JobRecord],
    *,
    title: str = "",
    company: str = "",
    location: str = "",
    platform: str = "",
    experience: str = "",
    status: str = "",
    minimum_score: float = 0,
    maximum_score: float = 100,
    posted_after: date | None = None,
    posted_before: date | None = None,
    today: date | None = None,
) -> list[JobRecord]:
    """Return jobs matching the selected dashboard filters."""
    today = today or date.today()
    filters = {
        "title": title.casefold().strip(),
        "company": company.casefold().strip(),
        "location": location.casefold().strip(),
        "experience": experience.casefold().strip(),
    }
    results: list[JobRecord] = []
    for job in jobs:
        if any(
            value and value not in str(job.get(field) or "").casefold()
            for field, value in filters.items()
        ):
            continue
        if platform and str(job.get("source") or "").casefold() != (
            platform.casefold()
        ):
            continue
        if status and str(job.get("status") or "").casefold() != (
            status.casefold()
        ):
            continue

        score = parse_match_score(job.get("match_score"))
        if score is None:
            if minimum_score > 0 or maximum_score < 100:
                continue
        elif not minimum_score <= score <= maximum_score:
            continue

        if posted_after or posted_before:
            posted = parse_posted_date(job.get("posted"), today)
            if posted is None:
                continue
            if posted_after and posted < posted_after:
                continue
            if posted_before and posted > posted_before:
                continue
        results.append(job)
    return results


def dashboard_metrics(
    jobs: list[JobRecord],
    minimum_score: float,
    today: date | None = None,
) -> dict[str, int]:
    """Summarize only values present in stored job rows."""
    today = today or date.today()
    scores = [parse_match_score(job.get("match_score")) for job in jobs]
    statuses = [str(job.get("status") or "").strip().upper() for job in jobs]
    return {
        "total": len(jobs),
        "new_today": sum(
            str(job.get("date_found") or "")[:10] == today.isoformat()
            for job in jobs
        ),
        "matched": sum(score is not None for score in scores),
        "above_threshold": sum(
            score is not None and score >= minimum_score for score in scores
        ),
        "applied": sum(status == "APPLIED" for status in statuses),
        "interviews": sum(
            status in {"INTERVIEW", "INTERVIEWING"} for status in statuses
        ),
    }


def count_by(jobs: list[JobRecord], field: str) -> dict[str, int]:
    """Count job rows by a field, grouping blank values as Unknown."""
    counts = Counter(
        str(job.get(field) or "").strip() or "Unknown"
        for job in jobs
    )
    return dict(counts.most_common())


def score_distribution(jobs: list[JobRecord]) -> dict[str, int]:
    """Count scored jobs in fixed, readable score bands."""
    buckets = {
        "0-19": 0,
        "20-39": 0,
        "40-59": 0,
        "60-79": 0,
        "80-100": 0,
    }
    for job in jobs:
        score = parse_match_score(job.get("match_score"))
        if score is None:
            continue
        if score < 20:
            bucket = "0-19"
        elif score < 40:
            bucket = "20-39"
        elif score < 60:
            bucket = "40-59"
        elif score < 80:
            bucket = "60-79"
        else:
            bucket = "80-100"
        buckets[bucket] += 1
    return buckets
