"""Coordinator that owns all traffic with the Nature API."""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, replace
from datetime import time, timedelta
from enum import Enum, auto
from types import MappingProxyType

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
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
    LightAppliance,
    MalformedAppliance,
    RemoDevice,
    TvAppliance,
)
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

POLL_INTERVAL = timedelta(seconds=60)
POLL_REQUESTS = 2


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


def carry_active_extras(appliance: AirConAppliance, change: AirConChange) -> AirConChange:
    """Name the functions that are on in a change that would otherwise clear them.

    The API turns off every vendor-specific function a write does not name.
    Without this, adjusting the temperature would silently end humidifying.
    A change to another mode or to power-off is left alone: the function may
    not exist there, and stopping the unit is meant to stop it.
    """
    settings = appliance.settings
    if not settings.power_on or change.power_on is False:
        return change
    if change.mode is not None and change.mode != settings.mode:
        return change
    available = {extra.id for extra in appliance.extras if extra.available}
    active = {
        extra_id: value
        for extra_id, value in settings.extras.items()
        if value != "off" and extra_id in available
    }
    return replace(change, extras={**active, **change.extras})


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
            change = build(appliance)
            if not change.form():
                return
            change = carry_active_extras(appliance, change)
            updated = await self._send(lambda: self.client.update_aircon(appliance_id, change))
            self._publish(updated)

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
