"""Async client for the Nature cloud API."""

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from http import HTTPStatus
from typing import Any
from urllib.parse import quote

import aiohttp
from yarl import URL

from .budget import RateLimitBudget
from .errors import (
    ApiError,
    AuthError,
    ConnectionFailedError,
    RateLimitError,
    RequestRejectedError,
)
from .models import (
    AirConAppliance,
    Appliance,
    RemoDevice,
    User,
    parse_appliance,
    parse_appliances,
    parse_devices,
    parse_user,
)

BASE_URL = "https://api.nature.global"
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=10)


@dataclass(frozen=True, slots=True)
class AirConChange:
    """The air conditioner fields one command changes. None leaves a field alone."""

    mode: str | None = None
    temperature: str | None = None
    volume: str | None = None
    direction: str | None = None
    direction_h: str | None = None
    power_on: bool | None = None
    extras: Mapping[str, str] = field(default_factory=dict)

    def form(self) -> dict[str, str]:
        """Return the form fields of this change."""
        fields = {
            "operation_mode": self.mode,
            "temperature": self.temperature,
            "air_volume": self.volume,
            "air_direction": self.direction,
            "air_direction_h": self.direction_h,
            "button": None if self.power_on is None else ("" if self.power_on else "power-off"),
        }
        form = {name: value for name, value in fields.items() if value is not None}
        form.update({f"extra.{extra_id}": value for extra_id, value in self.extras.items()})
        return form


class NatureRemoClient:
    """Talk to the Nature cloud API.

    Callers reserve requests on the budget before calling. The client only
    records what each response reports.
    """

    def __init__(self, session: aiohttp.ClientSession, token: str, budget: RateLimitBudget) -> None:
        self._session = session
        self._headers = {"Authorization": f"Bearer {token}"}
        self.budget = budget

    async def get_user(self) -> User:
        """Return the account the token belongs to."""
        return _parsed(parse_user, await self._request("GET", "/1/users/me"))

    async def get_devices(self) -> tuple[RemoDevice, ...]:
        """Return the Remo units of the account."""
        return _parsed(parse_devices, await self._request("GET", "/1/devices"))

    async def get_appliances(self) -> tuple[Appliance, ...]:
        """Return the appliances of the account."""
        return _parsed(parse_appliances, await self._request("GET", "/1/appliances"))

    async def update_aircon(self, appliance_id: str, change: AirConChange) -> AirConAppliance:
        """Send air conditioner settings and return the updated air conditioner.

        Unlike in a list, an answer that does not parse as this air conditioner
        is an error: publishing it would replace good state with a broken one.
        """
        body = await self._request(
            "POST", f"/2/appliances/{_segment(appliance_id)}/aircon_settings", change.form()
        )
        updated = _parsed(parse_appliance, body)
        if not isinstance(updated, AirConAppliance) or updated.id != appliance_id:
            raise ApiError("the response is not the updated air conditioner")
        return updated

    async def send_signal(self, signal_id: str) -> None:
        """Send a learned infrared signal."""
        await self._request("POST", f"/1/signals/{_segment(signal_id)}/send")

    async def send_light_button(self, appliance_id: str, button: str) -> bool | None:
        """Press a light button and return the power state the API reports, if any."""
        body = await self._request(
            "POST", f"/1/appliances/{_segment(appliance_id)}/light", {"button": button}
        )
        power = body.get("power") if isinstance(body, dict) else None
        return {"on": True, "off": False}.get(power) if isinstance(power, str) else None

    async def send_tv_button(self, appliance_id: str, button: str) -> None:
        """Press a TV button."""
        await self._request(
            "POST", f"/1/appliances/{_segment(appliance_id)}/tv", {"button": button}
        )

    async def _request(self, method: str, path: str, data: dict[str, str] | None = None) -> Any:
        try:
            response = await self._session.request(
                method,
                URL(f"{BASE_URL}{path}", encoded=True),
                headers=self._headers,
                data=data,
                timeout=REQUEST_TIMEOUT,
                # A redirect could turn an authenticated POST into a different operation.
                allow_redirects=False,
            )
            text = await response.text(errors="replace")
        except (TimeoutError, aiohttp.ClientError) as err:
            raise ConnectionFailedError(str(err) or type(err).__name__) from err

        reset_at = _reset_at(response.headers.get("X-Rate-Limit-Reset"))
        self.budget.record(_integer(response.headers.get("X-Rate-Limit-Remaining")), reset_at)

        status = response.status
        if status == HTTPStatus.UNAUTHORIZED:
            raise AuthError("the access token was rejected")
        if status == HTTPStatus.TOO_MANY_REQUESTS:
            self.budget.exhausted(reset_at)
            raise RateLimitError(self.budget.reset_at)
        if HTTPStatus.BAD_REQUEST <= status < HTTPStatus.INTERNAL_SERVER_ERROR:
            raise RequestRejectedError(f"request rejected with status {status}", status)
        if not HTTPStatus.OK <= status < HTTPStatus.MULTIPLE_CHOICES:
            raise ApiError(f"unexpected status {status}", status)
        try:
            return json.loads(text)
        except ValueError as err:
            raise ApiError("the response is not JSON", status) from err


def _parsed[T](parser: Callable[[object], T], body: object) -> T:
    try:
        return parser(body)
    except ValueError as err:
        raise ApiError(f"unexpected response shape: {err}") from err


def _segment(identifier: str) -> str:
    """Encode an id from the API so it stays a single path segment.

    Dot segments are refused: percent-encoding leaves them as they are, and a
    server may resolve them to a different path.
    """
    if identifier in ("", ".", ".."):
        raise ApiError("refusing to build a request path from an invalid id")
    return quote(identifier, safe="")


def _integer(value: str | None) -> int | None:
    try:
        return int(value) if value is not None else None
    except ValueError:
        return None


def _reset_at(value: str | None) -> datetime | None:
    seconds = _integer(value)
    if seconds is None:
        return None
    try:
        return datetime.fromtimestamp(seconds, UTC)
    except OverflowError, OSError, ValueError:
        return None
