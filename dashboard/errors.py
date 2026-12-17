"""Errors raised by dashboard data-access operations."""


class DashboardDataError(RuntimeError):
    """Raised when local dashboard data cannot be accessed or updated safely."""
