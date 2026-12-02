"""Adapters for public ATS job-board pages and their documented listing APIs."""

from datetime import datetime, timezone
from html import unescape
import re
from typing import Any
from urllib.parse import quote, urlsplit


def _description_text(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    text = unescape(value)
    text = re.sub(r"<[^>]+>", " ", text)
    return " ".join(unescape(text).split())


def _location_name(value: Any) -> str:
    if isinstance(value, dict):
        return str(value.get("name") or value.get("location") or "")
    return str(value or "")


def _created_at(value: Any) -> str:
    if isinstance(value, (int, float)):
        timestamp = value / 1000 if value > 10_000_000_000 else value
        try:
            return datetime.fromtimestamp(
                timestamp,
                tz=timezone.utc,
            ).isoformat()
        except (OverflowError, OSError, ValueError):
            return ""
    return str(value or "")


class CareerPageAdapter:
    """Base contract for public ATS adapters."""

    name = "Generic"

    @classmethod
    def matches(cls, url: str) -> bool:
        return False

    @classmethod
    def api_url(cls, url: str) -> str | None:
        return None

    @classmethod
    def parse_jobs(
        cls,
        payload: Any,
        company_name: str,
        source_url: str,
    ) -> list[dict[str, Any]]:
        return []


class GreenhouseAdapter(CareerPageAdapter):
    """Use Greenhouse's public Job Board API for hosted board URLs."""

    name = "Greenhouse"
    HOSTS = {
        "boards.greenhouse.io",
        "job-boards.greenhouse.io",
        "boards-api.greenhouse.io",
    }

    @classmethod
    def _board_token(cls, url: str) -> str | None:
        parsed = urlsplit(url)
        if (parsed.hostname or "").casefold() not in cls.HOSTS:
            return None
        parts = [part for part in parsed.path.split("/") if part]
        if len(parts) >= 4 and parts[:2] == ["v1", "boards"]:
            token = parts[2]
        elif parts:
            token = parts[0]
        else:
            return None
        if token in {"jobs", "embed", "job"}:
            return None
        return token

    @classmethod
    def matches(cls, url: str) -> bool:
        return cls._board_token(url) is not None

    @classmethod
    def api_url(cls, url: str) -> str | None:
        token = cls._board_token(url)
        if token is None:
            return None
        return (
            "https://boards-api.greenhouse.io/v1/boards/"
            f"{quote(token, safe='')}/jobs?content=true"
        )

    @classmethod
    def parse_jobs(
        cls,
        payload: Any,
        company_name: str,
        source_url: str,
    ) -> list[dict[str, Any]]:
        if not isinstance(payload, dict) or not isinstance(
            payload.get("jobs"), list
        ):
            raise ValueError("Greenhouse returned an invalid jobs response.")

        jobs = []
        for item in payload["jobs"]:
            if not isinstance(item, dict):
                continue
            location = _location_name(item.get("location"))
            jobs.append({
                "title": str(item.get("title") or "Not specified"),
                "company": company_name,
                "location": location,
                "experience": "",
                "skills": [],
                "description": _description_text(item.get("content")),
                "posted": str(
                    item.get("first_published")
                    or item.get("datePosted")
                    or ""
                ),
                "job_url": str(item.get("absolute_url") or source_url),
                "ats_platform": cls.name,
            })
        return jobs


class LeverAdapter(CareerPageAdapter):
    """Use Lever's public Postings API for hosted job-board URLs."""

    name = "Lever"

    @classmethod
    def _site_and_region(cls, url: str) -> tuple[str, str] | None:
        parsed = urlsplit(url)
        hostname = (parsed.hostname or "").casefold()
        if hostname not in {
            "jobs.lever.co",
            "jobs.eu.lever.co",
            "api.lever.co",
            "api.eu.lever.co",
        }:
            return None
        parts = [part for part in parsed.path.split("/") if part]
        if not parts:
            return None
        if parts[0] == "v0" and len(parts) >= 3 and parts[1] == "postings":
            site = parts[2]
        else:
            site = parts[0]
        if site == "postings":
            return None
        region = "eu" if ".eu." in hostname else "global"
        return site, region

    @classmethod
    def matches(cls, url: str) -> bool:
        return cls._site_and_region(url) is not None

    @classmethod
    def api_url(cls, url: str) -> str | None:
        site_and_region = cls._site_and_region(url)
        if site_and_region is None:
            return None
        site, region = site_and_region
        api_host = "api.eu.lever.co" if region == "eu" else "api.lever.co"
        return (
            f"https://{api_host}/v0/postings/"
            f"{quote(site, safe='')}?mode=json"
        )

    @classmethod
    def parse_jobs(
        cls,
        payload: Any,
        company_name: str,
        source_url: str,
    ) -> list[dict[str, Any]]:
        if not isinstance(payload, list):
            raise ValueError("Lever returned an invalid jobs response.")

        jobs = []
        for item in payload:
            if not isinstance(item, dict):
                continue
            categories = item.get("categories")
            if not isinstance(categories, dict):
                categories = {}
            location = _location_name(categories.get("location"))
            workplace_type = str(item.get("workplaceType") or "")
            if workplace_type and workplace_type.casefold() not in (
                location.casefold()
            ):
                location = ", ".join(filter(None, (location, workplace_type)))
            jobs.append({
                "title": str(item.get("text") or "Not specified"),
                "company": company_name,
                "location": location,
                "experience": "",
                "skills": [],
                "description": _description_text(
                    item.get("descriptionPlain") or item.get("description")
                ),
                "employment_type": str(categories.get("commitment") or ""),
                "posted": _created_at(item.get("createdAt")),
                "job_url": str(item.get("hostedUrl") or source_url),
                "ats_platform": cls.name,
            })
        return jobs


class WorkdayAdapter(CareerPageAdapter):
    """Identify Workday boards and use rendered public pages for discovery."""

    name = "Workday"

    @classmethod
    def matches(cls, url: str) -> bool:
        hostname = (urlsplit(url).hostname or "").casefold()
        return hostname.endswith(".myworkdayjobs.com")


class GenericCareerPageAdapter(CareerPageAdapter):
    """Fallback adapter for public career sites and other ATS platforms."""

    name = "Company careers page"


ADAPTERS = (GreenhouseAdapter, LeverAdapter, WorkdayAdapter)


def adapter_for_url(url: str) -> type[CareerPageAdapter]:
    for adapter in ADAPTERS:
        if adapter.matches(url):
            return adapter
    return GenericCareerPageAdapter
