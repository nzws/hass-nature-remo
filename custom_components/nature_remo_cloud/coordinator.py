"""Coordinator that owns all traffic with the Nature API."""

import asyncio
import copy
import logging
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import time, timedelta
from enum import Enum, auto
from types import MappingProxyType
from typing import TypedDict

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
    TimeExtra,
    TvAppliance,
)
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

POLL_INTERVAL = timedelta(seconds=60)
STORAGE_VERSION = 1
OFF_VALUE = "off"
TIME_FORMAT = "%H:%M"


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

    @classmethod
    def build(cls, devices: Iterable[RemoDevice], appliances: Iterable[Appliance]) -> Snapshot:
        """Build a snapshot in which every id identifies exactly one thing.

        Raises ValueError otherwise. Devices and appliances share one id space
        in the device registry, and a signal id decides which signal a button
        sends, so a collision would remove a device that is still listed or
        make a button on one appliance operate another.
        """
        device_map = {device.id: device for device in devices}
        appliance_map = {appliance.id: appliance for appliance in appliances}
        if device_map.keys() & appliance_map.keys():
            raise ValueError("a device and an appliance share an id")
        signal_ids = [
            signal_id
            for appliance in appliance_map.values()
            for signal_id in (
                appliance.signal_ids
                if isinstance(appliance, MalformedAppliance)
                else [signal.id for signal in appliance.signals]
            )
        ]
        if len(set(signal_ids)) != len(signal_ids):
            raise ValueError("two signals share an id")
        return cls(MappingProxyType(device_map), MappingProxyType(appliance_map))


class Memory(TypedDict):
    """What the API forgets and the integration keeps across stops and restarts."""

    choices: dict[str, dict[str, dict[str, str]]]
    """Multi-option extras last seen on, by appliance id, then mode, then extra id."""
    times: dict[str, dict[str, str]]
    """Time last chosen or reported for a time extra, by appliance id, then extra id."""


class _PollSkippedError(Exception):
    """The budget refused a poll request. Nothing is wrong."""


def parse_extra_time(value: str | None) -> time | None:
    """Parse the HH:MM the API reports for an active time extra."""
    if not value or value == OFF_VALUE:
        return None
    try:
        return time.fromisoformat(value)
    except ValueError:
        return None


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
        self._lock = asyncio.Lock()
        self._memory = Memory(choices={}, times={})
        self._store: Store[Memory] = Store(hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}")

    async def async_load_memory(self) -> None:
        """Load what was remembered before a restart. Call once before the first refresh."""
        stored = await self._store.async_load()
        if stored:
            self._memory = Memory(choices=stored.get("choices", {}), times=stored.get("times", {}))

    def extra_time(self, appliance_id: str, extra_id: str) -> time | None:
        """Return the time last chosen or reported for a time function."""
        return parse_extra_time(self._memory["times"].get(appliance_id, {}).get(extra_id))

    async def async_change_extra_time(
        self,
        appliance_id: str,
        extra_id: str,
        value: time,
        build: Callable[[AirConAppliance], AirConChange],
    ) -> None:
        """Remember a new time for a time function and send what build asks for.

        Reading the previous time, storing the new one, sending, and undoing on
        failure all happen under the lock, so a poll that learns a newer time
        while this command waits is not overwritten by the undo. The undo also
        runs when the command is cancelled.
        """
        async with self._lock:
            times = self._memory["times"].setdefault(appliance_id, {})
            previous = times.get(extra_id)
            times[extra_id] = value.strftime(TIME_FORMAT)
            try:
                await self._update_aircon(appliance_id, build)
            except BaseException:
                if previous is None:
                    times.pop(extra_id, None)
                else:
                    times[extra_id] = previous
                raise
            await self._store.async_save(self._memory)

    async def _remember(self, appliances: Iterable[Appliance]) -> None:
        """Record what every running air conditioner reports, for later restoring.

        Multi-option functions are recorded per mode, and the time of a time
        function whenever the API reports one, so a time set in another app is
        reused. A stopped unit reports neither, so it is skipped and keeps
        what it had.
        """
        before = copy.deepcopy(self._memory)
        for appliance in appliances:
            if not isinstance(appliance, AirConAppliance) or not appliance.settings.power_on:
                continue
            self._memory["choices"].setdefault(appliance.id, {})[appliance.settings.mode] = (
                active_choices(appliance)
            )
            for extra in appliance.extras:
                reported = appliance.settings.extras.get(extra.id)
                if isinstance(extra, TimeExtra) and parse_extra_time(reported):
                    self._memory["times"].setdefault(appliance.id, {})[extra.id] = str(reported)
        if self._memory != before:
            await self._store.async_save(self._memory)

    async def _async_update_data(self) -> Snapshot:
        async with self._lock:
            if self.connection_state is ConnectionState.AUTH_FAILED:
                raise ConfigEntryAuthFailed
            # Entities that are unavailable cannot receive commands, so while
            # there is nothing to show the poll may use the command reserve.
            recovering = self.data is None or self.connection_state is ConnectionState.UNREACHABLE
            priority = Priority.COMMAND if recovering else Priority.POLL
            try:
                devices = await self._poll(self.client.get_devices, priority, upcoming=1)
                # Checked again: another client may have spent requests meanwhile.
                appliances = await self._poll(self.client.get_appliances, priority, upcoming=0)
            except _PollSkippedError as err:
                if self.data is None:
                    raise UpdateFailed("request limit reached before the first poll") from err
                self.skipped_polls += 1
                _LOGGER.debug("Skipping poll to keep requests for commands and other clients")
                return self.data

            try:
                snapshot = Snapshot.build(devices, appliances)
            except ValueError as err:
                self._set_state(ConnectionState.UNREACHABLE)
                raise UpdateFailed(f"inconsistent response: {err}") from err
            await self._remember(appliances)
            self.connection_state = ConnectionState.OK
            return snapshot

    async def _poll[T](
        self, request: Callable[[], Awaitable[T]], priority: Priority, *, upcoming: int
    ) -> T:
        try:
            self.client.budget.reserve(1, priority, upcoming=upcoming)
        except RateLimitError as err:
            raise _PollSkippedError from err
        try:
            return await request()
        except AuthError as err:
            self._set_state(ConnectionState.AUTH_FAILED)
            raise ConfigEntryAuthFailed from err
        except (RateLimitError, ApiError, ConnectionFailedError) as err:
            self._set_state(ConnectionState.UNREACHABLE)
            raise UpdateFailed(str(err)) from err

    async def async_update_aircon(
        self, appliance_id: str, build: Callable[[AirConAppliance], AirConChange]
    ) -> None:
        """Send air conditioner settings built from the current state."""
        async with self._lock:
            await self._update_aircon(appliance_id, build)

    async def _update_aircon(
        self, appliance_id: str, build: Callable[[AirConAppliance], AirConChange]
    ) -> None:
        appliance = self._appliance(appliance_id, AirConAppliance)
        requested = build(appliance)
        if not requested.form():
            return
        added, restoring = extras_to_add(
            appliance, requested, self._memory["choices"].get(appliance_id, {})
        )
        change = replace(requested, extras={**added, **requested.extras})
        try:
            updated = await self._send(lambda: self.client.update_aircon(appliance_id, change))
        except HomeAssistantError as err:
            # A restored function is a convenience. If the API refuses it,
            # the request the user actually made must still go through.
            if not (restoring and added and err.translation_key == "request_rejected"):
                raise
            updated = await self._send(lambda: self.client.update_aircon(appliance_id, requested))
        self._publish(updated)
        await self._remember([updated])

    async def async_send_light(
        self, appliance_id: str, resolve: Callable[[LightAppliance], str]
    ) -> None:
        """Press the light button chosen from the current state."""
        async with self._lock:
            light = self._appliance(appliance_id, LightAppliance)
            button = resolve(light)
            self._require_preset(button, light.buttons)
            reported = await self._send(lambda: self.client.send_light_button(appliance_id, button))
            if reported is None:
                reported = {"on": True, "off": False}.get(button, light.power_on)
            self._publish(replace(light, power_on=reported))

    async def async_send_tv(self, appliance_id: str, button: str) -> None:
        """Press a TV button."""
        async with self._lock:
            self._require_preset(button, self._appliance(appliance_id, TvAppliance).buttons)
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

    @staticmethod
    def _require_preset(button: str, buttons: tuple[str, ...]) -> None:
        """Refuse a preset the appliance no longer lists.

        Checked under the lock: the entity's availability was evaluated before
        the command started waiting, and a poll may have changed the list since.
        """
        if button not in buttons:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="preset_not_available"
            )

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
        try:
            self.data = Snapshot.build(
                self.data.devices.values(),
                {**self.data.appliances, appliance.id: appliance}.values(),
            )
        except ValueError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="cannot_connect"
            ) from err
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
