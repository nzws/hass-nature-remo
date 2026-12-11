"""Tests for the rate-limit budget."""

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.nature_remo_cloud.api.budget import Priority, RateLimitBudget
from custom_components.nature_remo_cloud.api.errors import RateLimitError

RESET = datetime(2026, 12, 11, 10, 5, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.now = RESET - timedelta(minutes=3)

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def budget(clock: Clock) -> RateLimitBudget:
    return RateLimitBudget(clock)


def test_unknown_budget_allows(budget: RateLimitBudget) -> None:
    budget.reserve(2, Priority.POLL)

    assert budget.remaining is None


def test_command_keeps_floor(budget: RateLimitBudget) -> None:
    budget.record(4, RESET)

    budget.reserve(1, Priority.COMMAND)
    assert budget.remaining == 3

    with pytest.raises(RateLimitError) as excinfo:
        budget.reserve(1, Priority.COMMAND)
    assert excinfo.value.reset_at == RESET


def test_poll_keeps_floor_and_command_reserve(budget: RateLimitBudget) -> None:
    budget.record(9, RESET)

    budget.reserve(1, Priority.POLL)

    assert budget.remaining == 8
    with pytest.raises(RateLimitError):
        budget.reserve(1, Priority.POLL)


def test_refused_reservation_spends_nothing(budget: RateLimitBudget) -> None:
    budget.record(9, RESET)

    with pytest.raises(RateLimitError):
        budget.reserve(2, Priority.POLL)

    assert budget.remaining == 9
    budget.reserve(1, Priority.COMMAND)
    assert budget.remaining == 8


def test_expires_at_reset(budget: RateLimitBudget, clock: Clock) -> None:
    budget.record(0, RESET)
    with pytest.raises(RateLimitError):
        budget.reserve(1, Priority.COMMAND)

    clock.now = RESET + timedelta(seconds=1)
    budget.reserve(1, Priority.COMMAND)

    assert budget.remaining is None
    assert budget.reset_at is None


def test_record_none_keeps_previous(budget: RateLimitBudget) -> None:
    budget.record(7, RESET)

    budget.record(None, None)

    assert (budget.remaining, budget.reset_at) == (7, RESET)


def test_remaining_without_reset_is_still_adopted(budget: RateLimitBudget, clock: Clock) -> None:
    budget.record(7, RESET)
    budget.record(4, None)
    assert (budget.remaining, budget.reset_at) == (4, RESET)

    fresh = RateLimitBudget(clock)
    fresh.record(4, None)
    assert fresh.remaining == 4
    assert fresh.reset_at == clock.now + timedelta(minutes=5)


def test_upcoming_requests_are_checked_but_not_spent(budget: RateLimitBudget) -> None:
    budget.record(10, RESET)

    budget.reserve(1, Priority.POLL, upcoming=1)

    assert budget.remaining == 9
    budget.record(9, RESET)
    with pytest.raises(RateLimitError):
        budget.reserve(1, Priority.POLL, upcoming=1)


def test_exhausted_without_reset_blocks_for_a_window(budget: RateLimitBudget, clock: Clock) -> None:
    budget.exhausted(None)

    assert budget.remaining == 0
    assert budget.reset_at == clock.now + timedelta(minutes=5)
    with pytest.raises(RateLimitError):
        budget.reserve(1, Priority.COMMAND)


def test_exhausted_with_reset_uses_it(budget: RateLimitBudget) -> None:
    budget.exhausted(RESET)

    assert (budget.remaining, budget.reset_at) == (0, RESET)


def test_expired_reset_is_not_reused_for_a_new_count(budget: RateLimitBudget, clock: Clock) -> None:
    budget.record(9, RESET)
    clock.now = RESET + timedelta(seconds=1)

    budget.record(3, None)

    assert budget.reset_at == clock.now + timedelta(minutes=5)
    with pytest.raises(RateLimitError):
        budget.reserve(1, Priority.COMMAND)
