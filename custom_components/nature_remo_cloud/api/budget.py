"""Local view of the account's request limit.

The limit is shared with every other client of the account, so the server's
headers are the source of truth and this class only bridges the gap between
responses.
"""

from collections.abc import Callable
from datetime import datetime
from enum import Enum, auto

from .errors import RateLimitError

OTHER_CLIENT_FLOOR = 3
COMMAND_RESERVE = 5


class Priority(Enum):
    """Who is asking for requests."""

    COMMAND = auto()
    POLL = auto()


_FLOORS = {
    Priority.COMMAND: OTHER_CLIENT_FLOOR,
    Priority.POLL: OTHER_CLIENT_FLOOR + COMMAND_RESERVE,
}


class RateLimitBudget:
    """Track remaining requests and refuse reservations that would overspend."""

    def __init__(self, now: Callable[[], datetime]) -> None:
        self._now = now
        self.remaining: int | None = None
        self.reset_at: datetime | None = None

    def reserve(self, count: int, priority: Priority) -> None:
        """Take count requests out of the budget, or raise RateLimitError.

        Synchronous on purpose: checking and spending must not be interleaved
        with another caller.
        """
        if self.reset_at is not None and self._now() >= self.reset_at:
            self.remaining = None
            self.reset_at = None
        if self.remaining is None:
            return
        if self.remaining - count < _FLOORS[priority]:
            raise RateLimitError(self.reset_at)
        self.remaining -= count

    def record(self, remaining: int | None, reset_at: datetime | None) -> None:
        """Adopt the limit state reported by a response."""
        if remaining is None or reset_at is None:
            return
        self.remaining = remaining
        self.reset_at = reset_at
