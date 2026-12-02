"""Read public company career pages and extract structured job postings."""

from collections import deque
from datetime import datetime
from html.parser import HTMLParser
import json
import logging
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urldefrag, urljoin, urlsplit
from urllib.request import (
    HTTPRedirectHandler,
    Request,
    build_opener,
    urlopen,
)
from urllib.robotparser import RobotFileParser

from src.ingestion.company_careers_adapters import adapter_for_url


USER_AGENT = "CompanyCareersJobSearch/1.0"
MAX_RESPONSE_BYTES = 5 * 1024 * 1024
VOID_TAGS = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "param",
    "source",
    "track",
    "wbr",
}
JOB_LINK_PATTERN = re.compile(
    r"(?:^|[/_.-])(jobs?|careers?|openings?|positions?|vacancies|"
    r"requisitions?)(?:[/_.-]|$)|greenhouse|lever|workday",
    re.IGNORECASE,
)
ACCESS_RESTRICTION_MARKERS = (
    "access denied",
    "captcha",
    "security check",
    "unusual traffic",
    "verify you are human",
    "verify that you are human",
    "complete the security check",
)
logger = logging.getLogger("company_careers")


class AccessRestrictionError(RuntimeError):
    """Raised when a site blocks or restricts automated public-page access."""


class _NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, url):
        return None


def _plain_text(value: str) -> str:
    if not value:
        return ""
    parser = _TextParser()
    parser.feed(value)
    return re.sub(r"\s+", " ", " ".join(parser.parts)).strip()


def _is_timeout_error(error) -> bool:
    reason = getattr(error, "reason", error)
    return (
        isinstance(reason, TimeoutError)
        or "timed out" in str(error).casefold()
        or "timeout" in str(error).casefold()
    )


class _TextParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


class _CareerPageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.json_ld = []
        self.links = []
        self.meta = {}
        self.title_parts = []
        self.text_parts = []
        self.content_parts = []
        self._in_title = False
        self._ignored_tags = 0
        self._json_ld_depth = 0
        self._json_ld_parts = []
        self._current_link = None
        self._content_depth = 0

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "script":
            content_type = attributes.get("type", "").lower()
            if "ld+json" in content_type:
                self._json_ld_depth += 1
                self._json_ld_parts = []
            self._ignored_tags += 1
        elif tag in ("style", "noscript"):
            self._ignored_tags += 1
        else:
            if tag in ("main", "article") and self._content_depth == 0:
                self._content_depth = 1
            elif self._content_depth and tag not in VOID_TAGS:
                self._content_depth += 1

            if tag == "title":
                self._in_title = True
            elif tag == "meta":
                name = (
                    attributes.get("name")
                    or attributes.get("property")
                    or ""
                ).lower()
                if name and attributes.get("content"):
                    self.meta[name] = attributes["content"].strip()
            elif tag == "a" and attributes.get("href"):
                self._current_link = [
                    attributes["href"].strip(),
                    attributes.get("aria-label")
                    or attributes.get("title", ""),
                    attributes.get("rel", ""),
                ]

    def handle_endtag(self, tag):
        if tag == "script":
            if self._json_ld_depth:
                self.json_ld.append("".join(self._json_ld_parts))
                self._json_ld_depth -= 1
            self._ignored_tags = max(0, self._ignored_tags - 1)
        elif tag in ("style", "noscript"):
            self._ignored_tags = max(0, self._ignored_tags - 1)
        else:
            if self._content_depth:
                self._content_depth -= 1
            if tag == "title":
                self._in_title = False
            elif tag == "a" and self._current_link:
                self.links.append(tuple(self._current_link))
                self._current_link = None

    def handle_data(self, data):
        if self._json_ld_depth:
            self._json_ld_parts.append(data)
        if self._current_link:
            self._current_link[1] += data
        if not self._ignored_tags:
            if self._in_title:
                self.title_parts.append(data)
            self.text_parts.append(data)
            if self._content_depth:
                self.content_parts.append(data)


def _walk_json(value):
    if isinstance(value, dict):
        yield value
        for item in value.values():
            yield from _walk_json(item)
    elif isinstance(value, list):
        for item in value:
            yield from _walk_json(item)


def _is_job_posting(value):
    types = value.get("@type", [])
    if isinstance(types, str):
        types = [types]
    return any(str(item).rsplit("/", 1)[-1] == "JobPosting" for item in types)


def _first_text(value):
    if isinstance(value, str):
        return _plain_text(value)
    if isinstance(value, list):
        return ", ".join(filter(None, (_first_text(item) for item in value)))
    if isinstance(value, dict):
        return _first_text(
            value.get("name")
            or value.get("value")
            or value.get("text")
            or value.get("description")
            or ""
        )
    return ""


def _location_text(value):
    locations = value if isinstance(value, list) else [value]
    result = []
    for location in locations:
        if not isinstance(location, dict):
            continue
        address = location.get("address", location)
        if isinstance(address, dict):
            parts = [
                address.get("addressLocality"),
                address.get("addressRegion"),
                address.get("addressCountry"),
            ]
            location_name = ", ".join(str(part) for part in parts if part)
        else:
            location_name = str(address)
        if location_name and location_name not in result:
            result.append(location_name)
    return ", ".join(result)


def _posting_from_json(value, page_url, company_name):
    organization = value.get("hiringOrganization", {})
    if isinstance(organization, dict):
        organization = organization.get("name", "")
    url = value.get("url") or value.get("mainEntityOfPage") or page_url
    if isinstance(url, dict):
        url = url.get("@id") or url.get("url") or page_url

    skills = value.get("skills") or value.get("qualifications") or []
    if isinstance(skills, str):
        skills = [item.strip() for item in re.split(r"[,;\n]", skills)]
    elif not isinstance(skills, list):
        skills = [skills]
    skills = [_first_text(item) for item in skills]

    education = value.get("educationRequirements") or []
    if not isinstance(education, list):
        education = [education]
    education = [_first_text(item) for item in education]

    location = _location_text(value.get("jobLocation"))
    if not location and str(value.get("jobLocationType", "")).upper() in (
        "TELECOMMUTE",
        "REMOTE",
    ):
        location = "Remote"

    return {
        "title": _first_text(value.get("title")) or "Not specified",
        "company": _first_text(organization) or company_name,
        "location": location or _first_text(value.get("jobLocationType")),
        "experience": _first_text(value.get("experienceRequirements")),
        "description": _plain_text(_first_text(value.get("description", ""))),
        "skills": [item for item in skills if item],
        "education": [item for item in education if item],
        "employment_type": _first_text(value.get("employmentType")),
        "posted": _first_text(value.get("datePosted")),
        "job_url": urljoin(page_url, str(url)),
    }


def _valid_http_url(url):
    parsed = urlsplit(url)
    return (
        parsed.scheme.lower() in ("http", "https")
        and bool(parsed.netloc)
        and not parsed.username
        and not parsed.password
        and "{" not in url
        and "}" not in url
    )


def canonical_job_url(url):
    """Remove fragments and normalize a URL's scheme and hostname."""
    parsed = urlsplit(urldefrag(url)[0])
    return parsed._replace(
        scheme=parsed.scheme.lower(),
        netloc=parsed.netloc.lower(),
    ).geturl()


def matches_search_keywords(job, keywords):
    """Return whether a posting matches any configured search keyword."""
    if not keywords:
        return True
    content = " ".join(
        str(job.get(field) or "")
        for field in ("title", "description", "skills")
    ).casefold()
    return any(
        str(keyword).strip().casefold() in content
        for keyword in keywords
        if str(keyword).strip()
    )


def matches_country(location, country):
    """Check a posting's stated location against a configured country."""
    location_text = str(location or "").strip()
    country_text = str(country or "").strip()
    if not country_text or not location_text:
        return False
    if country_text.casefold() == "india":
        from src.matching.location_matcher import LocationMatcher

        return LocationMatcher.is_india_location(location_text)
    return country_text.casefold() in location_text.casefold()


def score_passes_threshold(score, minimum_score, include_equal_score=False):
    """Apply the configured strict or inclusive match-score threshold."""
    try:
        numeric_score = float(score)
    except (TypeError, ValueError):
        return False
    if include_equal_score:
        return numeric_score >= minimum_score
    return numeric_score > minimum_score


def parse_career_page(
    html,
    page_url,
    company_name,
    is_job_page=False,
    fallback_metadata=None,
):
    """Return structured postings and likely job-detail links from HTML."""
    parser = _CareerPageParser()
    parser.feed(html)

    jobs = []
    for block in parser.json_ld:
        try:
            data = json.loads(block)
        except json.JSONDecodeError:
            continue
        for item in _walk_json(data):
            if _is_job_posting(item):
                jobs.append(
                    _posting_from_json(item, page_url, company_name)
                )

    page_text = _plain_text(
        " ".join(parser.content_parts or parser.text_parts)
    )
    for job in jobs:
        if not job.get("description") and len(page_text) > 120:
            job["description"] = page_text

    links = []
    for href, label, relation in parser.links:
        absolute_url = urldefrag(urljoin(page_url, href))[0]
        parsed = urlsplit(absolute_url)
        hostname = (parsed.hostname or "").casefold()
        current_hostname = (
            urlsplit(page_url).hostname or ""
        ).casefold()
        is_next_page = (
            hostname == current_hostname
            and (
                "next" in relation.casefold().split()
                or re.search(
                    r"\b(?:next|more jobs|load more)\b",
                    label,
                    re.IGNORECASE,
                )
            )
        )
        likely_job_link = (
            JOB_LINK_PATTERN.search(parsed.path)
            or hostname.endswith(
                (
                    "greenhouse.io",
                    "lever.co",
                    "myworkdayjobs.com",
                )
            )
            or re.search(
                r"\b(?:apply|view job|view details|open role|"
                r"see position|job opening)\b",
                label,
                re.IGNORECASE,
            )
            or is_next_page
        )
        if _valid_http_url(absolute_url) and likely_job_link and (
            absolute_url != page_url
        ):
            links.append(absolute_url)

    if is_job_page and not jobs:
        fallback_metadata = fallback_metadata or {}
        title = (
            _plain_text(" ".join(parser.title_parts))
            or fallback_metadata.get("title", "")
        )
        description = page_text
        if len(description) <= 120:
            description = (
                parser.meta.get("description")
                or parser.meta.get("og:description")
                or description
            )
        if title and len(description) > 120:
            jobs.append({
                "title": title,
                "company": company_name,
                "location": fallback_metadata.get("location", ""),
                "experience": fallback_metadata.get("experience", ""),
                "description": description,
                "skills": fallback_metadata.get("skills", []),
                "education": fallback_metadata.get("education", []),
                "employment_type": fallback_metadata.get(
                    "employment_type", ""
                ),
                "posted": fallback_metadata.get("posted", ""),
                "job_url": page_url,
            })

    return jobs, links


class CompanyCareersScraper:
    """Discover public career listings, honoring robots.txt and rate limits."""

    def __init__(
        self,
        request_delay_seconds=2,
        max_pages_per_company=10,
        max_jobs_per_company=50,
        timeout_seconds=20,
        enable_playwright=True,
    ):
        if float(request_delay_seconds) < 0:
            raise ValueError("request_delay_seconds cannot be negative.")
        if int(max_pages_per_company) < 1:
            raise ValueError("max_pages_per_company must be positive.")
        if int(max_jobs_per_company) < 1:
            raise ValueError("max_jobs_per_company must be positive.")
        if int(timeout_seconds) < 1:
            raise ValueError("timeout_seconds must be positive.")
        self.request_delay_seconds = float(request_delay_seconds)
        self.max_pages_per_company = max(1, int(max_pages_per_company))
        self.max_jobs_per_company = max(1, int(max_jobs_per_company))
        self.timeout_seconds = max(1, int(timeout_seconds))
        self.enable_playwright = bool(enable_playwright)
        self._last_request_time = None
        self._robots_cache = {}
        self._opener = build_opener(_NoRedirectHandler())
        self._playwright = None
        self._browser = None
        self.page_checks = []
        self._last_final_url = ""

    @staticmethod
    def _checked_at():
        return datetime.now().astimezone().isoformat(timespec="seconds")

    def _record_page_check(
        self,
        company_name,
        url,
        checked_at,
        method,
        ats_platform,
        status,
        jobs_found=0,
        error="",
    ):
        check = {
            "company": company_name,
            "url": url,
            "checked_at": checked_at,
            "method": method,
            "ats_platform": ats_platform,
            "status": status,
            "jobs_found": jobs_found,
            "error": error,
        }
        self.page_checks.append(check)
        if status == "Failed":
            logger.warning(
                "%s page check failed (%s): %s - %s",
                company_name,
                method,
                url,
                error,
            )
        else:
            logger.info(
                "%s page checked (%s, %s): %s; %s job(s)",
                company_name,
                method,
                ats_platform,
                url,
                jobs_found,
            )

    @staticmethod
    def _is_access_restricted(value):
        text = str(value or "").casefold()
        return any(marker in text for marker in ACCESS_RESTRICTION_MARKERS)

    def _wait(self):
        if self._last_request_time is not None:
            elapsed = time.monotonic() - self._last_request_time
            if elapsed < self.request_delay_seconds:
                time.sleep(self.request_delay_seconds - elapsed)
        self._last_request_time = time.monotonic()

    def _robots_allowed(self, url):
        parsed = urlsplit(url)
        robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
        if robots_url not in self._robots_cache:
            request = Request(robots_url, headers={"User-Agent": USER_AGENT})
            content = ""
            for attempt in range(2):
                self._wait()
                try:
                    with urlopen(
                        request,
                        timeout=self.timeout_seconds * (attempt + 1),
                    ) as response:
                        content = response.read(512 * 1024).decode(
                            "utf-8", errors="replace"
                        )
                    break
                except HTTPError as error:
                    if error.code == 404:
                        break
                    raise RuntimeError(
                        f"Could not read robots.txt for {url}: HTTP "
                        f"{error.code}"
                    ) from error
                except (OSError, URLError) as error:
                    if attempt == 0 and _is_timeout_error(error):
                        print(
                            f"robots.txt timed out for {url}; retrying once "
                            f"with a {self.timeout_seconds * 2}s timeout.",
                            flush=True,
                        )
                        time.sleep(1)
                        continue
                    raise RuntimeError(
                        f"Could not read robots.txt for {url}: {error}"
                    ) from error
            parser = RobotFileParser(robots_url)
            parser.parse(content.splitlines())
            self._robots_cache[robots_url] = parser
        return self._robots_cache[robots_url].can_fetch(USER_AGENT, url)

    def _open_checked(self, url, accept):
        current_url = url
        for redirect_count in range(6):
            if not _valid_http_url(current_url):
                raise ValueError(f"Unsupported career page URL: {current_url}")
            if not self._robots_allowed(current_url):
                raise AccessRestrictionError(
                    f"robots.txt disallows fetching {current_url}"
                )

            self._wait()
            request = Request(
                current_url,
                headers={"User-Agent": USER_AGENT, "Accept": accept},
            )
            try:
                response = self._opener.open(
                    request,
                    timeout=self.timeout_seconds,
                )
            except HTTPError as error:
                if 300 <= error.code < 400:
                    redirect_url = error.headers.get("Location")
                    if not redirect_url:
                        raise RuntimeError(
                            f"Redirect from {current_url} has no Location."
                        ) from error
                    current_url = urljoin(current_url, redirect_url)
                    continue
                if error.code in {401, 403, 429}:
                    raise AccessRestrictionError(
                        f"Site restricted access to {current_url}: "
                        f"HTTP {error.code}"
                    ) from error
                raise RuntimeError(
                    f"Could not fetch {current_url}: HTTP {error.code}"
                ) from error
            except (URLError, OSError) as error:
                raise RuntimeError(
                    f"Could not fetch {current_url}: {error}"
                ) from error

            with response:
                content_type = response.headers.get("Content-Type", "")
                content = response.read(MAX_RESPONSE_BYTES + 1)
            if len(content) > MAX_RESPONSE_BYTES:
                raise RuntimeError(
                    f"Career page is larger than 5 MB: {current_url}"
                )
            return current_url, content_type, content

        raise RuntimeError(
            f"Too many redirects while fetching {url}; stopping safely."
        )

    def _fetch(self, url):
        if not _valid_http_url(url):
            raise ValueError(f"Unsupported career page URL: {url}")
        final_url, content_type, content = self._open_checked(
            url,
            "text/html,application/xhtml+xml",
        )
        if content_type and "html" not in content_type.casefold():
            return None
        self._last_final_url = final_url
        html = content.decode("utf-8", errors="replace")
        page_parser = _CareerPageParser()
        page_parser.feed(html)
        if self._is_access_restricted(" ".join(page_parser.text_parts)):
            raise AccessRestrictionError(
                f"Site returned an access or verification challenge for "
                f"{final_url}; no bypass was attempted."
            )
        return html

    def _fetch_json(self, url):
        final_url, _content_type, content = self._open_checked(
            url,
            "application/json",
        )
        try:
            return json.loads(content.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise RuntimeError(
                f"Public ATS endpoint returned invalid JSON: {final_url}"
            ) from error

    @staticmethod
    def _should_render(html):
        return (
            bool(re.search(r"<script\b", html, re.IGNORECASE))
            and len(_plain_text(html)) < 4000
        )

    def _fetch_rendered(self, url):
        if not self.enable_playwright:
            return None
        if not self._robots_allowed(url):
            raise AccessRestrictionError(
                f"robots.txt disallows rendered fetch of {url}"
            )

        try:
            from playwright.sync_api import (
                Error as PlaywrightError,
                sync_playwright,
            )
        except ImportError as error:
            raise RuntimeError(
                "Playwright is required for JavaScript-rendered career "
                "pages. Install the project dependencies and Chromium."
            ) from error

        if self._playwright is None:
            try:
                self._playwright = sync_playwright().start()
                self._browser = self._playwright.chromium.launch(headless=True)
            except (OSError, PlaywrightError) as error:
                self.close()
                raise RuntimeError(
                    "Could not start Playwright for a public careers page: "
                    f"{error}"
                ) from error

        allowed_host = (urlsplit(url).hostname or "").casefold()
        context = self._browser.new_context(
            user_agent=USER_AGENT,
            service_workers="block",
        )
        page = context.new_page()

        def guard_request(route):
            request_url = route.request.url
            parsed_url = urlsplit(request_url)
            if parsed_url.scheme not in {"http", "https"}:
                route.abort()
                return
            if (
                route.request.is_navigation_request()
                and (parsed_url.hostname or "").casefold() != allowed_host
            ):
                route.abort()
                return
            if route.request.resource_type not in {
                "document",
                "script",
                "stylesheet",
                "xhr",
                "fetch",
            }:
                route.abort()
                return
            if not self._robots_allowed(request_url):
                route.abort()
                return
            self._wait()
            route.continue_()

        try:
            page.route("**/*", guard_request)
            response = page.goto(
                url,
                wait_until="domcontentloaded",
                timeout=self.timeout_seconds * 1000,
            )
            status = getattr(response, "status", None) if response else None
            if status in {401, 403, 429}:
                raise AccessRestrictionError(
                    f"Site restricted rendered access to {url}: "
                    f"HTTP {status}"
                )
            if status is not None and status >= 400:
                raise RuntimeError(
                    f"Rendered career page returned HTTP {status}: {url}"
                )
            page.wait_for_timeout(750)
            text = page.locator("body").inner_text()
            if self._is_access_restricted(text):
                raise AccessRestrictionError(
                    f"Site returned an access or verification challenge for "
                    f"{url}; no bypass was attempted."
                )
            if (urlsplit(page.url).hostname or "").casefold() != allowed_host:
                raise AccessRestrictionError(
                    f"Rendered page redirected away from its configured "
                    f"host: {url}"
                )
            return page.content()
        except (AccessRestrictionError, RuntimeError):
            raise
        except PlaywrightError as error:
            raise RuntimeError(
                f"Could not render public career page {url}: {error}"
            ) from error
        finally:
            context.close()

    def _render_if_needed(
        self,
        html,
        page_url,
        company_name,
        is_job_page,
        fallback_metadata=None,
        checked_at=None,
    ):
        page_jobs, links = parse_career_page(
            html,
            page_url,
            company_name,
            is_job_page=is_job_page,
            fallback_metadata=fallback_metadata,
        )
        static_jobs_count = len(page_jobs)
        static_checked_at = checked_at or self._checked_at()
        adapter = adapter_for_url(page_url)
        self._record_page_check(
            company_name,
            page_url,
            static_checked_at,
            "Static HTML",
            adapter.name,
            "Checked",
            jobs_found=static_jobs_count,
        )
        if (
            not page_jobs
            and not links
            and self.enable_playwright
            and (
                self._should_render(html)
                or adapter.name == "Workday"
            )
        ):
            checked_at = self._checked_at()
            try:
                rendered_html = self._fetch_rendered(page_url)
            except Exception as error:
                self._record_page_check(
                    company_name,
                    page_url,
                    checked_at,
                    "Playwright",
                    adapter_for_url(page_url).name,
                    "Failed",
                    error=f"{type(error).__name__}: {error}",
                )
            else:
                if rendered_html:
                    page_jobs, links = parse_career_page(
                        rendered_html,
                        page_url,
                        company_name,
                        is_job_page=is_job_page,
                        fallback_metadata=fallback_metadata,
                    )
                self._record_page_check(
                    company_name,
                    page_url,
                    checked_at,
                    "Playwright",
                    adapter_for_url(page_url).name,
                    "Checked",
                    jobs_found=len(page_jobs),
                )
            return (
                page_jobs,
                links,
                checked_at or static_checked_at,
                static_jobs_count,
            )
        return (
            page_jobs,
            links,
            static_checked_at,
            static_jobs_count,
        )

    def _add_page_jobs(
        self,
        jobs_by_url,
        page_jobs,
        page_url,
        company_name,
        adapter,
        checked_at,
    ):
        for job in page_jobs:
            job_url = canonical_job_url(
                urljoin(page_url, str(job.get("job_url") or page_url))
            )
            if not _valid_http_url(job_url):
                continue
            job["company"] = job.get("company") or company_name
            job["job_url"] = job_url
            job["ats_platform"] = job.get("ats_platform") or adapter.name
            job["checked_at"] = checked_at
            jobs_by_url.setdefault(job_url, job)
            if len(jobs_by_url) >= self.max_jobs_per_company:
                break

    def scrape_company(self, company_name, careers_url):
        if not _valid_http_url(careers_url):
            raise ValueError(
                f"Invalid careers URL for {company_name}: {careers_url}"
            )

        self.page_checks = []
        start_url = canonical_job_url(careers_url)
        queue = deque([(start_url, False)])
        visited = set()
        jobs_by_url = {}

        while queue and len(visited) < self.max_pages_per_company:
            page_url, is_job_page = queue.popleft()
            page_url = canonical_job_url(page_url)
            if page_url in visited:
                continue
            visited.add(page_url)
            adapter = adapter_for_url(page_url)
            page_jobs = []
            links = []
            checked_at = self._checked_at()
            api_url = adapter.api_url(page_url)

            if api_url:
                try:
                    payload = self._fetch_json(api_url)
                    page_jobs = adapter.parse_jobs(
                        payload,
                        company_name,
                        page_url,
                    )
                except AccessRestrictionError as error:
                    self._record_page_check(
                        company_name,
                        api_url,
                        checked_at,
                        "ATS API",
                        adapter.name,
                        "Failed",
                        error=str(error),
                    )
                    continue
                except (RuntimeError, ValueError, TypeError) as error:
                    self._record_page_check(
                        company_name,
                        api_url,
                        checked_at,
                        "ATS API",
                        adapter.name,
                        "Failed",
                        error=f"{type(error).__name__}: {error}",
                    )
                else:
                    self._record_page_check(
                        company_name,
                        api_url,
                        checked_at,
                        "ATS API",
                        adapter.name,
                        "Checked",
                        jobs_found=len(page_jobs),
                    )
                    self._add_page_jobs(
                        jobs_by_url,
                        page_jobs,
                        page_url,
                        company_name,
                        adapter,
                        checked_at,
                    )
                    continue

            try:
                html = self._fetch(page_url)
            except Exception as error:
                self._record_page_check(
                    company_name,
                    page_url,
                    checked_at,
                    "Static HTML",
                    adapter.name,
                    "Failed",
                    error=f"{type(error).__name__}: {error}",
                )
                continue
            if html is None:
                self._record_page_check(
                    company_name,
                    page_url,
                    checked_at,
                    "Static HTML",
                    adapter.name,
                    "Skipped",
                    error="The URL did not return an HTML page.",
                )
                continue

            final_page_url = self._last_final_url or page_url
            (
                page_jobs,
                links,
                job_checked_at,
                _,
            ) = self._render_if_needed(
                html,
                final_page_url,
                company_name,
                is_job_page,
                checked_at=checked_at,
            )
            self._add_page_jobs(
                jobs_by_url,
                page_jobs,
                final_page_url,
                company_name,
                adapter,
                job_checked_at,
            )

            for link in links:
                canonical_link = canonical_job_url(link)
                if (
                    canonical_link not in visited
                    and len(queue) + len(visited) < self.max_pages_per_company
                ):
                    queue.append((canonical_link, True))
            if len(jobs_by_url) >= self.max_jobs_per_company:
                break

        return list(jobs_by_url.values()), len(visited)

    def scrape_job_urls(self, company_name, job_records):
        """Fetch supplied job-detail links and retain per-link failures."""
        self.page_checks = []
        jobs_by_url = {}
        errors = []
        pages_read = 0

        for record in job_records:
            job_url = str(
                record.get("url") or record.get("job_url") or ""
            ).strip()
            if company_name.casefold() == "accenture" and "{0}" in job_url:
                job_url = job_url.replace("{0}", "in-en")
            if not _valid_http_url(job_url):
                errors.append({
                    "company": company_name,
                    "job_url": job_url,
                    "error": "Invalid or unsupported job URL.",
                })
                continue

            job_url = canonical_job_url(job_url)
            key = job_url
            if key in jobs_by_url:
                continue
            checked_at = self._checked_at()
            pages_read += 1
            adapter = adapter_for_url(job_url)
            try:
                html = self._fetch(job_url)
                if html is None:
                    self._record_page_check(
                        company_name,
                        job_url,
                        checked_at,
                        "Static HTML",
                        adapter_for_url(job_url).name,
                        "Skipped",
                        error="The URL did not return an HTML page.",
                    )
                    errors.append({
                        "company": company_name,
                        "job_url": job_url,
                        "error": "The URL did not return an HTML page.",
                    })
                    continue
                final_page_url = self._last_final_url or job_url
                (
                    page_jobs,
                    _,
                    checked_at,
                    _,
                ) = self._render_if_needed(
                    html,
                    final_page_url,
                    company_name,
                    is_job_page=True,
                    fallback_metadata=record,
                    checked_at=checked_at,
                )
                if not page_jobs:
                    errors.append({
                        "company": company_name,
                        "job_url": job_url,
                        "error": (
                            "No job description was readable from the page."
                        ),
                    })
                    continue
                job = page_jobs[0]
                job["company"] = company_name
                job["job_url"] = canonical_job_url(
                    urljoin(final_page_url, str(
                        job.get("job_url") or final_page_url
                    ))
                )
                job["title"] = record.get("title") or job.get(
                    "title",
                    "Not specified",
                )
                job["location"] = (
                    job.get("location") or record.get("location", "")
                )
                job["ats_platform"] = job.get("ats_platform") or adapter.name
                job["checked_at"] = checked_at
                jobs_by_url[key] = job
            except Exception as error:
                self._record_page_check(
                    company_name,
                    job_url,
                    checked_at,
                    "Static HTML",
                    adapter.name,
                    "Failed",
                    error=f"{type(error).__name__}: {error}",
                )
                errors.append({
                    "company": company_name,
                    "job_url": job_url,
                    "error": f"{type(error).__name__}: {error}",
                })

        return list(jobs_by_url.values()), pages_read, errors

    def close(self):
        browser = self._browser
        playwright = self._playwright
        try:
            if browser is not None:
                browser.close()
        finally:
            if playwright is not None:
                playwright.stop()
            self._browser = None
            self._playwright = None
