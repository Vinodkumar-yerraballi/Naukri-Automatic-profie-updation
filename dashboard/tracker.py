"""SQLite persistence for user-edited application-tracker data."""

from datetime import date, datetime
import logging
from pathlib import Path
import sqlite3
from typing import Any, TypedDict

from dashboard.constants import (
    DEFAULT_DATABASE_PATH,
    TRACKER_DETAIL_FIELDS,
)
from dashboard.errors import DashboardDataError


logger = logging.getLogger(__name__)

TRACKER_STATUSES = {
    "Discovered": "DISCOVERED",
    "To Review": "TO_REVIEW",
    "Interested": "INTERESTED",
    "Applied": "APPLIED",
    "Assessment": "ASSESSMENT",
    "Interview": "INTERVIEW",
    "Rejected": "REJECTED",
    "Offer": "OFFER",
    "Not Interested": "NOT_INTERESTED",
}


class TrackerSaveResult(TypedDict):
    """Outcome of an explicit tracker save."""

    changed: bool
    status_changed: bool
    previous_status: str
    status: str


class TrackerHistoryEntry(TypedDict):
    """One append-only snapshot of user-edited tracker state."""

    recorded_at: str
    status: str
    application_date: str
    notes: str
    referral_contact: str
    follow_up_date: str
    interview_details: str
    change_type: str


def save_application_tracker_entry(
    job_url: str,
    *,
    database_path: str | Path = DEFAULT_DATABASE_PATH,
    status: str | None = None,
    application_date: str = "",
    notes: str = "",
    referral_contact: str = "",
    follow_up_date: str = "",
    interview_details: str = "",
) -> TrackerSaveResult:
    """Save explicitly supplied details and append a history snapshot."""
    path = Path(database_path)
    if not path.is_file():
        raise DashboardDataError(
            f"The local jobs database does not exist: {path}"
        )
    if status is not None and status not in TRACKER_STATUSES.values():
        raise DashboardDataError("Select a valid application status.")

    details = {
        "application_date": _validate_optional_date(
            application_date, "Application date"
        ),
        "notes": notes,
        "referral_contact": referral_contact,
        "follow_up_date": _validate_optional_date(
            follow_up_date, "Follow-up date"
        ),
        "interview_details": interview_details,
    }

    connection: sqlite3.Connection | None = None
    try:
        connection = sqlite3.connect(path, timeout=5)
        connection.row_factory = sqlite3.Row
        columns = _job_columns(connection)
        if not {"job_url", "status"}.issubset(columns):
            raise DashboardDataError(
                "The local jobs table must contain job_url and status columns "
                "to edit tracker statuses."
            )
        applied_date_field = (
            "date_applied"
            if "date_applied" in columns
            else "NULL AS date_applied"
        )
        job = connection.execute(
            f"SELECT status, {applied_date_field} "
            "FROM jobs WHERE job_url = ?",
            (job_url,),
        ).fetchone()
        if job is None:
            raise DashboardDataError(
                "The selected job is no longer present in the local database."
            )

        _ensure_tracker_schema(connection)
        current = connection.execute(
            """
            SELECT application_date, notes, referral_contact, follow_up_date,
                   interview_details
            FROM dashboard_application_details
            WHERE job_url = ?
            """,
            (job_url,),
        ).fetchone()
        previous_details = _current_details(current, job["date_applied"])
        _preserve_legacy_application_date(
            details, previous_details, application_date
        )

        current_status = job["status"] or ""
        next_status = _selected_status(current_status, status)
        details_changed = details != previous_details
        status_changed = next_status != current_status
        if not details_changed and not status_changed:
            connection.commit()
            return {
                "changed": False,
                "status_changed": False,
                "previous_status": current_status,
                "status": current_status,
            }

        recorded_at = datetime.now().astimezone().isoformat()
        _upsert_tracker_details(
            connection, job_url, details, recorded_at
        )
        if status_changed:
            connection.execute(
                "UPDATE jobs SET status = ? WHERE job_url = ?",
                (next_status, job_url),
            )
        if (
            "date_applied" in columns
            and details["application_date"] != previous_details["application_date"]
        ):
            connection.execute(
                "UPDATE jobs SET date_applied = ? WHERE job_url = ?",
                (details["application_date"] or None, job_url),
            )
        _append_history(
            connection,
            job_url,
            recorded_at,
            next_status,
            details,
            status_changed,
        )
        connection.commit()
        return {
            "changed": True,
            "status_changed": status_changed,
            "previous_status": current_status,
            "status": next_status,
        }
    except sqlite3.Error as error:
        if connection is not None:
            connection.rollback()
        logger.exception(
            "Failed to save application tracker entry",
            extra={"database": path.name},
        )
        raise DashboardDataError(
            f"Could not save application tracker details: {error}"
        ) from error
    finally:
        if connection is not None:
            connection.close()


def load_application_tracker_history(
    job_url: str,
    database_path: str | Path = DEFAULT_DATABASE_PATH,
) -> list[TrackerHistoryEntry]:
    """Load saved tracker snapshots newest-first without creating tables."""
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
        table = connection.execute(
            """
            SELECT 1 FROM sqlite_master
            WHERE type = 'table' AND name = 'dashboard_application_history'
            """
        ).fetchone()
        if table is None:
            return []
        rows = connection.execute(
            """
            SELECT recorded_at, status, application_date, notes,
                   referral_contact, follow_up_date, interview_details,
                   change_type
            FROM dashboard_application_history
            WHERE job_url = ?
            ORDER BY id DESC
            """,
            (job_url,),
        ).fetchall()
        return [dict(row) for row in rows]
    except sqlite3.Error as error:
        logger.exception(
            "Failed to read application tracker history",
            extra={"database": path.name},
        )
        raise DashboardDataError(
            f"Could not read application history: {error}"
        ) from error
    finally:
        if connection is not None:
            connection.close()


def _job_columns(connection: sqlite3.Connection) -> set[str]:
    return {
        row["name"]
        for row in connection.execute("PRAGMA table_info(jobs)")
    }


def _ensure_tracker_schema(connection: sqlite3.Connection) -> None:
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS dashboard_application_details (
            job_url TEXT PRIMARY KEY,
            application_date TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            referral_contact TEXT NOT NULL DEFAULT '',
            follow_up_date TEXT NOT NULL DEFAULT '',
            interview_details TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL
        )
        """
    )
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS dashboard_application_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_url TEXT NOT NULL,
            recorded_at TEXT NOT NULL,
            status TEXT NOT NULL,
            application_date TEXT NOT NULL,
            notes TEXT NOT NULL,
            referral_contact TEXT NOT NULL,
            follow_up_date TEXT NOT NULL,
            interview_details TEXT NOT NULL,
            change_type TEXT NOT NULL
        )
        """
    )


def _current_details(
    current: sqlite3.Row | None,
    legacy_application_date: str | None,
) -> dict[str, str]:
    if current:
        return dict(current)
    return {
        "application_date": legacy_application_date or "",
        "notes": "",
        "referral_contact": "",
        "follow_up_date": "",
        "interview_details": "",
    }


def _preserve_legacy_application_date(
    details: dict[str, str],
    previous_details: dict[str, str],
    submitted_application_date: str,
) -> None:
    previous_date = previous_details["application_date"]
    if not submitted_application_date and previous_date:
        details["application_date"] = previous_date
    elif (
        previous_date
        and submitted_application_date
        and previous_date[:10] == submitted_application_date
    ):
        details["application_date"] = previous_date


def _selected_status(current_status: str, selected_status: str | None) -> str:
    if selected_status is None:
        return current_status
    if _status_group(selected_status) == _status_group(current_status):
        return current_status
    return selected_status


def _upsert_tracker_details(
    connection: sqlite3.Connection,
    job_url: str,
    details: dict[str, str],
    recorded_at: str,
) -> None:
    columns = ", ".join(TRACKER_DETAIL_FIELDS)
    placeholders = ", ".join("?" for _ in TRACKER_DETAIL_FIELDS)
    updates = ", ".join(
        f"{field} = excluded.{field}" for field in TRACKER_DETAIL_FIELDS
    )
    values = [details[field] for field in TRACKER_DETAIL_FIELDS]
    connection.execute(
        f"""
        INSERT INTO dashboard_application_details (
            job_url, {columns}, updated_at
        ) VALUES (?, {placeholders}, ?)
        ON CONFLICT(job_url) DO UPDATE SET
            {updates},
            updated_at = excluded.updated_at
        """,
        (job_url, *values, recorded_at),
    )


def _append_history(
    connection: sqlite3.Connection,
    job_url: str,
    recorded_at: str,
    status: str,
    details: dict[str, str],
    status_changed: bool,
) -> None:
    connection.execute(
        """
        INSERT INTO dashboard_application_history (
            job_url, recorded_at, status, application_date, notes,
            referral_contact, follow_up_date, interview_details, change_type
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            job_url,
            recorded_at,
            status,
            details["application_date"],
            details["notes"],
            details["referral_contact"],
            details["follow_up_date"],
            details["interview_details"],
            "status_changed" if status_changed else "details_updated",
        ),
    )


def _validate_optional_date(value: str, label: str) -> str:
    value = value.strip()
    if not value:
        return ""
    try:
        date.fromisoformat(value)
    except ValueError as error:
        raise DashboardDataError(f"{label} must use YYYY-MM-DD.") from error
    if len(value) != 10:
        raise DashboardDataError(f"{label} must use YYYY-MM-DD.")
    return value


def _status_group(status: str) -> str:
    normalized = status.strip().upper()
    aliases = {
        "FOUND": "DISCOVERED",
        "REVIEW": "TO_REVIEW",
        "INTERVIEWING": "INTERVIEW",
    }
    return aliases.get(normalized, normalized)
