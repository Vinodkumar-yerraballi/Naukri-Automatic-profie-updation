from types import SimpleNamespace

import main

from src.ingestion.foundit_job_search import FounditJobSearch


class FakeLocator:
    def __init__(self, text="", href=None, items=None):
        self.text = text
        self.href = href
        self.items = items

    def count(self):
        if self.items is not None:
            return len(self.items)
        return int(bool(self.text or self.href))

    @property
    def first(self):
        return self.items[0] if self.items is not None else self

    def all(self):
        return self.items if self.items is not None else [self]

    def is_visible(self):
        return True

    def inner_text(self):
        return self.text

    def get_attribute(self, name):
        assert name == "href"
        return self.href


class FakeCard:
    def __init__(self, title, posted, job_id, location="Bengaluru, India"):
        self.text = "\n".join(
            item for item in (title, "Example Company", "1-2 yrs", location,
                              f"Posted {posted}" if posted else "")
            if item
        )
        self.values = {
            FounditJobSearch.TITLE_SELECTOR: FakeLocator(
                title,
                f"/job/{job_id}",
            ),
            FounditJobSearch.COMPANY_SELECTOR: FakeLocator("Example Company"),
            FounditJobSearch.EXPERIENCE_SELECTOR: FakeLocator("1-2 yrs"),
            FounditJobSearch.LOCATION_SELECTOR: FakeLocator(location),
        }

    def locator(self, selector):
        return self.values[selector]

    def inner_text(self):
        return self.text


class FakeCards(FakeLocator):
    def __init__(self, cards):
        super().__init__(items=cards)


class FakeRegion(FakeLocator):
    def __init__(self):
        super().__init__(
            "Job Description\n"
            + "Analyze data, build dashboards, and communicate findings. " * 5
        )


class FakeDetailPage:
    def goto(self, *args, **kwargs):
        return SimpleNamespace(status=200)

    def title(self):
        return "Foundit job details"

    def locator(self, selector):
        assert selector == "body"
        return FakeLocator(
            "Job Description\n"
            + "Analyze data, build dashboards, and communicate findings. " * 5
            + "\nKey Skills\nSQL\nPython\nAbout Company"
        )

    def get_by_role(self, role, name):
        assert (role, name) == ("region", "Job description")
        return FakeLocator(items=[FakeRegion()])

    def close(self):
        pass


class FakeContext:
    def new_page(self):
        return FakeDetailPage()


class FakeSearchPage:
    def __init__(self, cards):
        self.cards = cards
        self.urls = []
        self.current_cards = []

    def goto(self, url, **kwargs):
        self.urls.append(url)
        page_number = len(self.urls)
        self.current_cards = self.cards if page_number == 1 else []
        return SimpleNamespace(status=200)

    def title(self):
        return "Foundit jobs"

    def locator(self, selector):
        if selector == FounditJobSearch.CARD_SELECTOR:
            return FakeCards(self.current_cards)
        assert selector == "body"
        return FakeLocator(
            "Showing search results"
            if self.current_cards
            else "No results found"
        )


def test_foundit_search_url_and_page_suffix_are_normalized():
    assert FounditJobSearch._search_url("Data Analyst", "Bangalore") == (
        "https://www.foundit.in/search/data-analyst-jobs-in-bangalore"
    )
    assert FounditJobSearch._search_url(
        "Data Analyst",
        "Bangalore",
        page_number=2,
    ) == (
        "https://www.foundit.in/search/data-analyst-jobs-in-bangalore-2"
    )


def test_foundit_search_orders_fresh_jobs_and_keeps_best_effort_ages():
    page = FakeSearchPage([
        FakeCard("Fresh", "5 minutes ago", "fresh"),
        FakeCard("Coarse", "Today", "coarse"),
        FakeCard("Unknown", "", "unknown"),
        FakeCard("Old", "2 days ago", "old"),
    ])
    search = FounditJobSearch()
    search.page = page
    search.context = FakeContext()

    jobs = search.search_jobs(
        "Data Analyst",
        "Bangalore",
        posted_within_hours=24,
        max_results=3,
    )

    assert [job["title"] for job in jobs] == ["Fresh", "Coarse", "Unknown"]
    assert jobs[0]["posted"] == "Posted 5 minutes ago"
    assert "Key Skills\nSQL\nPython" in jobs[0]["description"]
    assert page.urls == [
        "https://www.foundit.in/search/data-analyst-jobs-in-bangalore",
        "https://www.foundit.in/search/data-analyst-jobs-in-bangalore-2",
    ]


def test_foundit_search_command_keeps_only_recent_india_preferred_jobs(
    monkeypatch,
):
    class ConfigManager:
        def get_job_search_config(self):
            return {
                "roles": ["Data Analyst"],
                "locations": ["Bangalore"],
                "experience": {"minimum": 0, "maximum": 2},
                "max_searches_per_run": 1,
                "max_jobs_per_run": 4,
                "posted_within_hours": 24,
            }

    class ProfileManager:
        def __init__(self, path):
            assert path == "config/profile.yaml"

        def load_profile(self):
            pass

        def get_all_skills(self):
            return ["SQL"]

        def get_target_roles(self):
            return ["Data Analyst"]

        def get_education(self):
            return []

    class JobCollector:
        def __init__(
            self,
            evaluator,
            repository,
            allow_unknown_experience=False,
        ):
            assert allow_unknown_experience is True
            self.processed = []
            collectors.append(self)

        def process_job(self, **job):
            self.processed.append(job)
            return {"inserted": True, "updated": False, "skipped": False}

    class Browser:
        def __init__(self, headless):
            assert headless is False

        def start(self):
            pass

        def search_jobs(
            self,
            role,
            location,
            posted_within_hours,
            max_results=None,
        ):
            assert (role, location, posted_within_hours, max_results) == (
                "Data Analyst",
                "Bangalore",
                24,
                4,
            )
            return [
                {
                    "job_url": "https://www.foundit.in/job/fresh",
                    "title": "Fresh",
                    "location": "Bengaluru, India",
                    "posted": "5 minutes ago",
                    "description": "Complete description",
                },
                {
                    "job_url": "https://www.foundit.in/job/unknown",
                    "title": "Unknown age",
                    "location": "Bengaluru, India",
                    "posted": "",
                    "description": "Complete description",
                },
                {
                    "job_url": "https://www.foundit.in/job/old",
                    "title": "Old",
                    "location": "Bengaluru, India",
                    "posted": "2 days ago",
                    "description": "Complete description",
                },
                {
                    "job_url": "https://www.foundit.in/job/other-city",
                    "title": "Other city",
                    "location": "Pune, India",
                    "posted": "5 minutes ago",
                    "description": "Complete description",
                },
            ]

        def close(self):
            pass

    collectors = []
    monkeypatch.setattr(main, "ConfigManager", ConfigManager)
    monkeypatch.setattr(main, "ProfileManager", ProfileManager)
    monkeypatch.setattr(main, "JobEvaluator", lambda **kwargs: kwargs)
    monkeypatch.setattr(main, "JobRepository", lambda: object())
    monkeypatch.setattr(main, "JobCollector", JobCollector)
    monkeypatch.setattr(main, "FounditJobSearch", Browser)

    main.run_foundit_search()

    assert [job["job_metadata"]["title"] for job in collectors[0].processed] == [
        "Fresh",
        "Unknown age",
    ]
    assert all(
        job["source"] == "Foundit"
        for job in collectors[0].processed
    )
