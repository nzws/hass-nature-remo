"""Coordinator that owns all traffic with the Nature API."""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import time, timedelta
from enum import Enum, auto
from types import MappingProxyType

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api.budget import Priority
from .api.client import AirConChange, NatureRemoClient
from .api.errors import (
    ApiError,
    AuthError,
    ConnectionFailedError,
    RateLimitError,
    RequestRejectedError,
)
from .api.models import (
    AirConAppliance,
    Appliance,
    ChoiceExtra,
    LightAppliance,
    MalformedAppliance,
    RemoDevice,
    TvAppliance,
)
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

POLL_INTERVAL = timedelta(seconds=60)
POLL_REQUESTS = 2
STORAGE_VERSION = 1
OFF_VALUE = "off"


class ConnectionState(Enum):
    """Outcome of the last real exchange with the API."""

    OK = auto()
    UNREACHABLE = auto()
    AUTH_FAILED = auto()


@dataclass(frozen=True, slots=True)
class Snapshot:
    """Everything the API reported in one poll, keyed by id."""

    devices: Mapping[str, RemoDevice]
    appliances: Mapping[str, Appliance]


type ChoiceMemory = dict[str, dict[str, dict[str, str]]]
"""Choice extras last seen on, by appliance id, then mode, then extra id."""


def active_choices(appliance: AirConAppliance) -> dict[str, str]:
    """Return the multi-option functions that are on."""
    choice_ids = {extra.id for extra in appliance.extras if isinstance(extra, ChoiceExtra)}
    return {
        extra_id: value
        for extra_id, value in appliance.settings.extras.items()
        if value != OFF_VALUE and extra_id in choice_ids
    }


def extras_to_add(
    appliance: AirConAppliance, change: AirConChange, remembered: Mapping[str, Mapping[str, str]]
) -> tuple[dict[str, str], bool]:
    """Return the functions to name in a change, and whether they are a restore.

    The API turns off every vendor-specific function a write does not name,
    and forgets them when the unit stops or changes mode.

    - A change that keeps the unit running in the same mode carries the
      functions that are on, so adjusting the temperature does not end
      humidifying.
    - A change that starts the unit or enters another mode restores the
      multi-option functions last on in that mode. On/off and time functions
      are momentary boosts and timers, so they are not brought back.
    - Power-off adds nothing.
    """
    settings = appliance.settings
    if change.power_on is False:
        return {}, False
    target_mode = change.mode or settings.mode
    starting = not settings.power_on and change.power_on is True
    if starting or target_mode != settings.mode:
        return dict(remembered.get(target_mode, {})), True
    if not settings.power_on:
        return {}, False
    available = {extra.id for extra in appliance.extras if extra.available}
    return {
        extra_id: value
        for extra_id, value in settings.extras.items()
        if value != OFF_VALUE and extra_id in available
    }, False


type NatureRemoConfigEntry = ConfigEntry[NatureRemoCoordinator]


class NatureRemoCoordinator(DataUpdateCoordinator[Snapshot]):
    """Poll the API and send commands, one request at a time.

    A single lock covers each poll cycle and each command. A poll that started
    before a command can therefore not publish after it, the budget never sees
    two requests at once, and a command decides what to send from the snapshot
    as it is once the lock is held.
    """

    config_entry: NatureRemoConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: NatureRemoConfigEntry, client: NatureRemoClient
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=POLL_INTERVAL,
        )
        self.client = client
        self.connection_state = ConnectionState.OK
        self.skipped_polls = 0
        # Times chosen for time extras while they are off, keyed by appliance and extra id.
        self.extra_times: dict[tuple[str, str], time] = {}
        self._lock = asyncio.Lock()
        self._choices: ChoiceMemory = {}
        self._store: Store[ChoiceMemory] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}"
        )

    async def async_load_memory(self) -> None:
        """Load the remembered functions. Call once before the first refresh."""
        self._choices = await self._store.async_load() or {}

    async def _remember(self, appliances: Iterable[Appliance]) -> None:
        """Record the multi-option functions of every running air conditioner.

        A stopped unit reports none, so it is skipped and keeps what it had.
        """
        changed = False
        for appliance in appliances:
            if not isinstance(appliance, AirConAppliance) or not appliance.settings.power_on:
                continue
            modes = self._choices.setdefault(appliance.id, {})
            active = active_choices(appliance)
            if modes.get(appliance.settings.mode) != active:
                modes[appliance.settings.mode] = active
                changed = True
        if changed:
            await self._store.async_save(self._choices)

    async def _async_update_data(self) -> Snapshot:
        async with self._lock:
            if self.connection_state is ConnectionState.AUTH_FAILED:
                raise ConfigEntryAuthFailed
            # Entities that are unavailable cannot receive commands, so while
            # there is nothing to show the poll may use the command reserve.
            recovering = self.data is None or self.connection_state is ConnectionState.UNREACHABLE
            try:
                self.client.budget.reserve(
                    POLL_REQUESTS, Priority.COMMAND if recovering else Priority.POLL
                )
            except RateLimitError as err:
                if self.data is None:
                    raise UpdateFailed("request limit reached before the first poll") from err
                self.skipped_polls += 1
                _LOGGER.debug("Skipping poll to keep requests for commands")
                return self.data

            try:
                devices = await self.client.get_devices()
                appliances = await self.client.get_appliances()
            except AuthError as err:
                self._set_state(ConnectionState.AUTH_FAILED)
                raise ConfigEntryAuthFailed from err
            except (RateLimitError, ApiError, ConnectionFailedError) as err:
                self._set_state(ConnectionState.UNREACHABLE)
                raise UpdateFailed(str(err)) from err

            await self._remember(appliances)
            self.connection_state = ConnectionState.OK
            return Snapshot(
                devices=MappingProxyType({device.id: device for device in devices}),
                appliances=MappingProxyType({appliance.id: appliance for appliance in appliances}),
            )

    async def async_update_aircon(
        self, appliance_id: str, build: Callable[[AirConAppliance], AirConChange]
    ) -> None:
        """Send air conditioner settings built from the current state."""
        async with self._lock:
            appliance = self._appliance(appliance_id, AirConAppliance)
            requested = build(appliance)
            if not requested.form():
                return
            added, restoring = extras_to_add(
                appliance, requested, self._choices.get(appliance_id, {})
            )
            change = replace(requested, extras={**added, **requested.extras})
            try:
                updated = await self._send(lambda: self.client.update_aircon(appliance_id, change))
            except HomeAssistantError as err:
                # A restored function is a convenience. If the API refuses it,
                # the request the user actually made must still go through.
                if not (restoring and added and err.translation_key == "request_rejected"):
                    raise
                updated = await self._send(
                    lambda: self.client.update_aircon(appliance_id, requested)
                )
            self._publish(updated)
            await self._remember([updated])

    async def async_send_light(
        self, appliance_id: str, resolve: Callable[[LightAppliance], str]
    ) -> None:
        """Press the light button chosen from the current state."""
        async with self._lock:
            light = self._appliance(appliance_id, LightAppliance)
            button = resolve(light)
            reported = await self._send(lambda: self.client.send_light_button(appliance_id, button))
            if reported is None:
                reported = {"on": True, "off": False}.get(button, light.power_on)
            self._publish(replace(light, power_on=reported))

    async def async_send_tv(self, appliance_id: str, button: str) -> None:
        """Press a TV button."""
        async with self._lock:
            self._appliance(appliance_id, TvAppliance)
            await self._send(lambda: self.client.send_tv_button(appliance_id, button))
            self._set_state(ConnectionState.OK)

    async def async_send_signal(self, signal_id: str) -> None:
        """Send a learned infrared signal."""
        async with self._lock:
            await self._send(lambda: self.client.send_signal(signal_id))
            self._set_state(ConnectionState.OK)

    def _appliance[T: (AirConAppliance, LightAppliance, TvAppliance)](
        self, appliance_id: str, kind: type[T]
    ) -> T:
        appliance = self.data.appliances.get(appliance_id) if self.data else None
        if not isinstance(appliance, kind):
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="appliance_unavailable"
            )
        return appliance

    async def _send[T](self, request: Callable[[], Awaitable[T]]) -> T:
        try:
            self.client.budget.reserve(1, Priority.COMMAND)
        except RateLimitError as err:
            raise self._rate_limited(err) from err
        try:
            return await request()
        except AuthError as err:
            self._set_state(ConnectionState.AUTH_FAILED)
            self.config_entry.async_start_reauth(self.hass)
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="auth_failed"
            ) from err
        except RateLimitError as err:
            self._set_state(ConnectionState.UNREACHABLE)
            raise self._rate_limited(err) from err
        except RequestRejectedError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="request_rejected",
                translation_placeholders={"status": str(err.status)},
            ) from err
        except (ApiError, ConnectionFailedError) as err:
            self._set_state(ConnectionState.UNREACHABLE)
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="cannot_connect"
            ) from err

    def _publish(self, appliance: Appliance) -> None:
        """Put one appliance into the snapshot and tell listeners.

        async_set_updated_data is avoided on purpose: it restarts the polling
        timer, and a steady stream of commands would starve the sensors.
        """
        if not isinstance(appliance, MalformedAppliance) or appliance.id in self.data.appliances:
            self.data = replace(
                self.data,
                appliances=MappingProxyType({**self.data.appliances, appliance.id: appliance}),
            )
        self.connection_state = ConnectionState.OK
        self.async_update_listeners()

    def _set_state(self, state: ConnectionState) -> None:
        if self.connection_state is not state:
            self.connection_state = state
            self.async_update_listeners()

    def _rate_limited(self, err: RateLimitError) -> HomeAssistantError:
        reset_time = (
            dt_util.as_local(err.reset_at).strftime("%H:%M:%S") if err.reset_at else "unknown"
        )
        return HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="rate_limited",
            translation_placeholders={"reset_time": reset_time},
        )
