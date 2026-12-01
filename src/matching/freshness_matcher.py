
import re


class FreshnessMatcher:
    """Score jobs according to how recently they were posted."""

    @staticmethod
    def age_minutes(posted: str) -> int | None:
        """Return the reported posting age in minutes when it is quantifiable."""
        if not posted:
            return None

        text = posted.lower().strip()
        if any(label in text for label in ("just now", "just posted", "posted now")):
            return 0

        match = re.search(
            r"(\d+(?:\.\d+)?|a|an)(\+?)\s*"
            r"(seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?|months?|years?)",
            text,
        )
        if not match or match.group(2):
            return None

        amount = 1.0 if match.group(1) in {"a", "an"} else float(match.group(1))
        unit = match.group(3)
        if unit.startswith(("second", "sec")):
            minutes = amount / 60
        elif unit.startswith(("minute", "min")):
            minutes = amount
        elif unit.startswith(("hour", "hr")):
            minutes = amount * 60
        elif unit.startswith("day"):
            minutes = amount * 24 * 60
        elif unit.startswith("week"):
            minutes = amount * 7 * 24 * 60
        elif unit.startswith("month"):
            minutes = amount * 30 * 24 * 60
        else:
            minutes = amount * 365 * 24 * 60
        return int(minutes) if minutes.is_integer() else int(minutes) + 1

    @classmethod
    def ordering_key(cls, posted: str) -> float:
        """Sort exact posting ages first; leave coarse or unknown ages last."""
        age = cls.age_minutes(posted)
        if age is not None:
            return age
        text = (posted or "").casefold()
        if "few minutes" in text:
            return 10**12
        if "few hours" in text:
            return 10**12 + 1
        if "today" in text:
            return 10**12 + 2
        return float("inf")

    def is_within_last_hours(
        self,
        posted: str,
        max_hours: int = 5
    ) -> bool:
        """Return whether the displayed posting age is within the limit.

        Default is 5 hours for fresh job filtering. Pass a different value
        if you want a wider window.
        """
        return self.best_window(posted, [max_hours]) is not None

    @staticmethod
    def age_hours(posted: str) -> int | None:
        """Return the posting age in hours, or None when unknown."""
        if not posted:
            return None
        text = posted.lower().strip()
        if any(label in text for label in ("just now", "today", "few hours")):
            return 0
        minutes = FreshnessMatcher.age_minutes(text)
        if minutes is None:
            match = re.search(
                r"(\d+)\+?\s*(hours?|hrs?|days?|weeks?|months?)",
                text,
            )
            if not match:
                return None
            amount = int(match.group(1))
            unit = match.group(2)
            if unit in ("hour", "hours", "hr", "hrs"):
                return amount
            if unit in ("day", "days"):
                return amount * 24
            return None
        return (minutes + 59) // 60

    @classmethod
    def best_window(
        cls,
        posted: str,
        windows: list[int],
    ) -> int | None:
        """Return the smallest freshness window (in hours) that the posting
        age fits, or None when it does not fit any window or is unknown.

        Windows are sorted ascending, so a job posted 3 hours ago matches the
        6-hour window rather than the 24-hour one.
        """
        if not posted or not windows:
            return None
        age = cls.age_hours(posted)
        if age is None:
            return None
        for window in sorted(set(int(w) for w in windows if int(w) > 0)):
            if age <= window:
                return window
        return None

    @classmethod
    def best_window_minutes(
        cls,
        posted: str,
        windows: list[int],
    ) -> int | None:
        """Return the smallest minute window that contains a reported age."""
        if not posted or not windows:
            return None
        age = cls.age_minutes(posted)
        if age is None:
            return None
        for window in sorted(set(int(w) for w in windows if int(w) > 0)):
            if age <= window:
                return window
        return None

    def get_match_result(self, posted: str) -> dict:
        if not posted or not posted.strip():
            return {
                "posted": posted,
                "score": None,
                "message": "Posting age is unavailable."
            }

        text = posted.lower().strip()

        if any(
            label in text
            for label in ("just now", "just posted", "posted now")
        ):
            score = 100.0
        elif "few hours" in text:
            score = 75.0
        elif "today" in text:
            score = 60.0
        else:
            if "few minutes" in text:
                score = 95.0
                match = None
            else:
                match = re.search(
                    r"(\d+(?:\.\d+)?|a|an)(\+?)\s*"
                r"(seconds?|secs?|minutes?|mins?|hours?|hrs?|days?|weeks?|months?|years?)",
                    text,
                )

            if match is None and "few minutes" not in text:
                return {
                    "posted": posted,
                    "score": None,
                    "message": "Could not determine posting age."
                }

            if "few minutes" not in text:
                age_minutes = self.age_minutes(text)
                if age_minutes is None:
                    score = 50.0
                elif age_minutes <= 10:
                    score = 100.0
                elif age_minutes <= 60:
                    score = 90.0
                elif age_minutes <= 6 * 60:
                    score = 75.0
                elif age_minutes <= 24 * 60:
                    score = 60.0
                elif age_minutes <= 3 * 24 * 60:
                    score = 40.0
                elif age_minutes <= 7 * 24 * 60:
                    score = 25.0
                else:
                    score = 0.0

        return {
            "posted": posted,
            "score": score,
            "message": "Freshness score calculated."
        }
