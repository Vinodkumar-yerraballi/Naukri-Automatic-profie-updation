from scripts.company_portal_monitor import _is_timeout_failure


def test_retry_timeouts_only_matches_failed_timeout_entries():
    assert _is_timeout_failure({
        "portal_result": {
            "status": "Failed",
            "error": "RuntimeError: <urlopen error timed out>",
        },
    })
    assert not _is_timeout_failure({
        "portal_result": {
            "status": "Failed",
            "error": "RuntimeError: Could not read robots.txt: HTTP 403",
        },
    })
    assert not _is_timeout_failure({
        "portal_result": {
            "status": "Complete",
            "error": "",
        },
    })
