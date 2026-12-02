"""Shared dashboard paths and application-tracker schema fields."""

from pathlib import Path


DEFAULT_DATABASE_PATH = Path("data/job_automation.db")
TRACKER_DETAIL_FIELDS = (
    "application_date",
    "notes",
    "referral_contact",
    "follow_up_date",
    "interview_details",
)
