import re
from urllib.parse import urljoin, urlparse

from playwright.sync_api import sync_playwright

from src.matching.freshness_matcher import FreshnessMatcher


class FounditJobSearch:
    """Search public Foundit listings and read their visible job details."""

    BASE_URL = "https://www.foundit.in"
    CARD_SELECTOR = ".jobCardWrapper"
    TITLE_SELECTOR = "a[href*='/job/']"
    COMPANY_SELECTOR = ".jobCardCompany"
    EXPERIENCE_SELECTOR = ".jobCardExperience"
    LOCATION_SELECTOR = ".jobCardLocation"
    MAX_SEARCH_PAGES = 3

    def __init__(self, headless: bool = False):
        self.headless = headless
        self.playwright = None
        self.browser = None
        self.context = None
        self.page = None

    def start(self) -> None:
        self.playwright = sync_playwright().start()
        self.browser = self.playwright.chromium.launch(headless=self.headless)
        self.context = self.browser.new_context(
            viewport={"width": 1440, "height": 900}
        )
        self.page = self.context.new_page()

    def search_jobs(
        self,
        role: str,
        location: str,
        posted_within_hours: int,
        max_results: int | None = None,
    ) -> list[dict]:
        if self.page is None or self.context is None:
            raise RuntimeError("Foundit job-search browser is not started.")
        if max_results is not None and max_results <= 0:
            return []

        freshness = FreshnessMatcher()
        candidates_by_url = {}
        for page_number in range(1, self.MAX_SEARCH_PAGES + 1):
            search_url = self._search_url(role, location, page_number)
            response = self.page.goto(
                search_url,
                wait_until="domcontentloaded",
                timeout=60000,
            )
            status = getattr(response, "status", None) if response else None
            if status is not None and status >= 400:
                raise RuntimeError(
                    f"Foundit search returned HTTP {status} for {role} in "
                    f"{location}."
                )
            self._raise_if_access_blocked(self.page)

            cards = self.page.locator(self.CARD_SELECTOR)
            if cards.count() == 0:
                body = self.page.locator("body").inner_text().casefold()
                if any(
                    phrase in body
                    for phrase in ("no jobs", "no results", "0 results")
                ):
                    break
                raise RuntimeError(
                    "Foundit's public job-card layout changed; no results "
                    "were processed."
                )

            for card in cards.all():
                candidate = self._parse_card(card, location)
                if candidate is None:
                    continue
                job_url = candidate["job_url"]
                if job_url in candidates_by_url:
                    continue

                age_hours = freshness.age_hours(candidate["posted"])
                if (
                    age_hours is not None
                    and age_hours > posted_within_hours
                ):
                    continue
                candidate["freshness_window_hours"] = freshness.best_window(
                    candidate["posted"],
                    [1, 6, posted_within_hours],
                )
                candidates_by_url[job_url] = candidate

        candidates = sorted(
            candidates_by_url.values(),
            key=lambda job: freshness.ordering_key(job.get("posted", "")),
        )
        jobs = []
        for candidate in candidates:
            if max_results is not None and len(jobs) >= max_results:
                break
            description = self._get_job_description(candidate["job_url"])
            if not description:
                print(
                    "Skipping Foundit listing because a full job "
                    "description could not be verified: "
                    f"{candidate['title']} ({candidate['job_url']})."
                )
                continue
            jobs.append({
                **candidate,
                "description": description,
                "description_is_complete": True,
            })
        return jobs

    @classmethod
    def _search_url(
        cls,
        role: str,
        location: str,
        page_number: int = 1,
    ) -> str:
        role_slug = cls._slug(role)
        location_slug = cls._slug(location)
        if not role_slug or not location_slug:
            raise ValueError("A Foundit role and location are required.")
        if page_number < 1:
            raise ValueError("Foundit page numbers must be positive.")
        page_suffix = f"-{page_number}" if page_number > 1 else ""
        return (
            f"{cls.BASE_URL}/search/{role_slug}-jobs-in-"
            f"{location_slug}{page_suffix}"
        )

    @staticmethod
    def _slug(value: str) -> str:
        return re.sub(r"[^a-z0-9]+", "-", value.strip().casefold()).strip("-")

    @classmethod
    def _parse_card(cls, card, requested_location: str) -> dict | None:
        title_link = card.locator(cls.TITLE_SELECTOR)
        if title_link.count() == 0:
            return None
        title = " ".join(title_link.first.inner_text().split())
        href = title_link.first.get_attribute("href")
        company = cls._first_text(card, cls.COMPANY_SELECTOR)
        if not title or not company or not href:
            return None

        job_url = urljoin(cls.BASE_URL, href)
        parsed_url = urlparse(job_url)
        if (
            parsed_url.scheme != "https"
            or parsed_url.hostname not in {"foundit.in", "www.foundit.in"}
            or not parsed_url.path.startswith("/job/")
        ):
            return None

        card_text = card.inner_text()
        posted_match = re.search(
            r"\bPosted\s+([^\r\n]+)",
            card_text,
            re.IGNORECASE,
        )
        experience = cls._first_text(card, cls.EXPERIENCE_SELECTOR)
        location = cls._first_text(card, cls.LOCATION_SELECTOR)
        if not location:
            location = cls._find_location(card_text, requested_location)

        return {
            "job_url": job_url,
            "title": title,
            "company": company,
            "location": location,
            "experience": experience,
            "posted": (
                f"Posted {posted_match.group(1).strip()}"
                if posted_match
                else ""
            ),
        }

    def _get_job_description(self, job_url: str) -> str:
        if self.context is None:
            raise RuntimeError("Foundit job-search browser is not started.")
        detail_page = self.context.new_page()
        try:
            response = detail_page.goto(
                job_url,
                wait_until="domcontentloaded",
                timeout=60000,
            )
            status = getattr(response, "status", None) if response else None
            if status is not None and status >= 400:
                raise RuntimeError(
                    f"Foundit job detail returned HTTP {status}: {job_url}"
                )
            self._raise_if_access_blocked(detail_page)

            body_text = detail_page.locator("body").inner_text()
            region = detail_page.get_by_role(
                "region",
                name="Job description",
            )
            if region.count():
                description = region.first.inner_text()
            else:
                description = self._extract_job_description(body_text)
            description = description.strip()
            if len(description) < 100:
                return ""

            key_skills = self._extract_key_skills(body_text)
            if key_skills:
                description = f"{description}\n\nKey Skills\n{key_skills}"
            return description
        finally:
            detail_page.close()

    @staticmethod
    def _extract_job_description(text: str) -> str:
        start = re.search(r"\bJob Description\b", text, re.IGNORECASE)
        if start is None:
            return ""
        content = text[start.end():]
        end = re.search(r"\n\s*More Info\b", content, re.IGNORECASE)
        if end is not None:
            content = content[:end.start()]
        return "\n".join(
            line.strip() for line in content.splitlines() if line.strip()
        ).strip()

    @staticmethod
    def _extract_key_skills(text: str) -> str:
        match = re.search(
            r"\bKey Skills\b(.*?)(?:\n\s*Login to check your skill match score"
            r"|\n\s*About Company\b|\n\s*Job ID:|$)",
            text,
            re.IGNORECASE | re.DOTALL,
        )
        if match is None:
            return ""
        return "\n".join(
            line.strip()
            for line in match.group(1).splitlines()
            if line.strip()
        ).strip()

    @staticmethod
    def _first_text(card, selector: str) -> str:
        locator = card.locator(selector)
        for item in locator.all():
            if item.is_visible():
                text = " ".join(item.inner_text().split())
                if text:
                    return text
        return ""

    @staticmethod
    def _find_location(card_text: str, requested_location: str) -> str:
        aliases = {
            "bangalore": ("bangalore", "bengaluru"),
            "bengaluru": ("bangalore", "bengaluru"),
            "remote": ("remote", "work from home"),
        }
        terms = aliases.get(
            requested_location.casefold(),
            (requested_location.casefold(),),
        )
        for line in card_text.splitlines():
            normalized = line.strip(" ,.;()[]").casefold()
            if any(term in normalized for term in terms):
                return line.strip()
        return ""

    @staticmethod
    def _raise_if_access_blocked(page) -> None:
        title = page.title().casefold()
        body = page.locator("body").inner_text().casefold()
        if any(
            phrase in title or phrase in body
            for phrase in (
                "access denied",
                "verify you are human",
                "unusual traffic",
                "captcha",
            )
        ):
            raise RuntimeError(
                "Foundit denied or challenged public browsing. No access "
                "controls were bypassed."
            )

    def close(self) -> None:
        browser = self.browser
        playwright = self.playwright
        try:
            if browser is not None:
                browser.close()
        finally:
            if playwright is not None:
                playwright.stop()
