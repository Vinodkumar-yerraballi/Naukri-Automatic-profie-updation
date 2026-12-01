from src.matching.location_matcher import LocationMatcher


def test_india_location_check_rejects_global_remote_and_foreign_cities():
    assert LocationMatcher.is_india_location("Bengaluru, KA, IN")
    assert LocationMatcher.is_india_location("Remote - India")
    assert not LocationMatcher.is_india_location("Remote")
    assert not LocationMatcher.is_india_location("Remote - United States")
