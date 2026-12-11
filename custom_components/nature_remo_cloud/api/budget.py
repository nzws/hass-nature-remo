"""Local view of the account's request limit.

The limit is shared with every other client of the account, so the server's
headers are the source of truth and this class only bridges the gap between
responses.
"""

from collections.abc import Callable
from datetime import datetime, timedelta
from enum import Enum, auto

from .errors import RateLimitError

OTHER_CLIENT_FLOOR = 3
COMMAND_RESERVE = 5
WINDOW = timedelta(minutes=5)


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

    def reserve(self, count: int, priority: Priority, *, upcoming: int = 0) -> None:
        """Take count requests out of the budget, or raise RateLimitError.

        upcoming is the number of further requests the caller will reserve
        right after this one. They are checked now and spent later, against
        whatever the next response reports, so a multi-request poll neither
        starts when it cannot finish nor trusts a stale count for its tail.

        Synchronous on purpose: checking and spending must not be interleaved
        with another caller.
        """
        if self.reset_at is not None and self._now() >= self.reset_at:
            self.remaining = None
            self.reset_at = None
        if self.remaining is None:
            return
        if self.remaining - count - upcoming < _FLOORS[priority]:
            raise RateLimitError(self.reset_at)
        self.remaining -= count

    def record(self, remaining: int | None, reset_at: datetime | None) -> None:
        """Adopt the limit state reported by a response."""
        if remaining is None:
            return
        self.remaining = remaining
        if reset_at is None:
            # A count without a reset time still has to expire some day. An
            # earlier reset time is kept only while it lies ahead: paired with
            # a past one, the new count would be thrown away at once.
            now = self._now()
            reset_at = self.reset_at if self.reset_at and self.reset_at > now else now + WINDOW
        self.reset_at = reset_at

    def exhausted(self, reset_at: datetime | None) -> None:
        """Record that the server refused a request for the limit.

        Without a reset time from the server a full window is assumed, so
        polling does not keep hitting the limit every minute.
        """
        self.remaining = 0
        self.reset_at = reset_at or self._now() + WINDOW
