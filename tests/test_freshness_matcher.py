
from src.matching.freshness_matcher import FreshnessMatcher


def test_is_within_last_24_hours_accepts_recent_postings():
    matcher = FreshnessMatcher()

    assert matcher.is_within_last_hours("Just now")
    assert matcher.is_within_last_hours("Today")
    assert matcher.is_within_last_hours("5 hours ago")
    # 1 day ago = 24 hours, which exceeds the 5-hour default window
    assert not matcher.is_within_last_hours("1 day ago")


def test_is_within_last_24_hours_rejects_old_or_unknown_postings():
    matcher = FreshnessMatcher()

    # With the 5-hour default, these should all be rejected
    assert not matcher.is_within_last_hours("25 hours ago")
    assert not matcher.is_within_last_hours("2 days ago")
    assert not matcher.is_within_last_hours("2 weeks ago")
    assert not matcher.is_within_last_hours("")
    assert not matcher.is_within_last_hours("Posting age unknown")


def test_minute_windows_distinguish_ten_minutes_from_coarse_age():
    matcher = FreshnessMatcher()

    assert matcher.age_minutes("Just posted") == 0
    assert matcher.age_minutes("10 minutes ago") == 10
    assert matcher.age_minutes("11 mins ago") == 11
    assert matcher.age_minutes("a minute ago") == 1
    assert matcher.age_minutes("an hour ago") == 60
    assert matcher.age_minutes("10+ mins ago") is None
    assert matcher.age_minutes("1.5 hours ago") == 90
    assert matcher.ordering_key("Just now") < matcher.ordering_key("Today")
    assert matcher.ordering_key("5 minutes ago") < (
        matcher.ordering_key("a few minutes ago")
    )
    assert matcher.ordering_key("a few minutes ago") < (
        matcher.ordering_key("few hours ago")
    )
    assert matcher.best_window_minutes("10 minutes ago", [10, 30]) == 10
    assert matcher.best_window_minutes("11 minutes ago", [10, 30]) == 30
    assert matcher.best_window_minutes("Today", [10, 30]) is None


def test_freshness_score_recognizes_minute_precision():
    matcher = FreshnessMatcher()

    assert matcher.get_match_result("10 minutes ago")["score"] == 100
    assert matcher.get_match_result("11 minutes ago")["score"] == 90
    assert matcher.get_match_result("Today")["score"] == 60
    assert matcher.get_match_result("a few minutes ago")["score"] == 95


def main():
    matcher = FreshnessMatcher()

    test_cases = [
        "Just now",
        "Today",
        "5 hours ago",
        "1 day ago",
        "3 days ago",
        "6 days ago",
        "2 weeks ago",
        "1 month ago",
        "",
    ]

    for posted in test_cases:
        result = matcher.get_match_result(posted)
        print(f"Posted: {posted or 'Unknown'}")
        print(f"Result: {result}")
        print("-" * 50)


if __name__ == "__main__":
    main()
