"""Switches for vendor-specific air conditioner functions."""

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api.models import AirConAppliance, TimeExtra, ToggleExtra
from .coordinator import NatureRemoConfigEntry, NatureRemoCoordinator, Snapshot
from .entity import async_add_for_new
from .extras import OFF, ON, ExtraEntity, stored_time

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NatureRemoConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create a switch for every on/off and time function."""
    coordinator = entry.runtime_data

    def make(snapshot: Snapshot) -> dict[str, Entity]:
        entities: dict[str, Entity] = {}
        for appliance in snapshot.appliances.values():
            if not isinstance(appliance, AirConAppliance):
                continue
            for extra in appliance.extras:
                if isinstance(extra, ToggleExtra):
                    entities[f"{appliance.id}_extra_{extra.id}"] = ToggleExtraSwitch(
                        coordinator, appliance.id, extra
                    )
                elif isinstance(extra, TimeExtra):
                    entities[f"{appliance.id}_extra_{extra.id}"] = TimeExtraSwitch(
                        coordinator, appliance.id, extra
                    )
        return entities

    entry.async_on_unload(async_add_for_new(coordinator, async_add_entities, make))


class ToggleExtraSwitch(ExtraEntity[ToggleExtra], SwitchEntity):
    """A function that is either off or on."""

    def __init__(
        self, coordinator: NatureRemoCoordinator, appliance_id: str, extra: ToggleExtra
    ) -> None:
        super().__init__(coordinator, appliance_id, extra, ToggleExtra)

    @property
    def is_on(self) -> bool:
        """Return the reported state, or the function's default when none is reported."""
        value = self.value
        if value is not None:
            return value == ON
        extra = self.extra
        return extra.default_on if extra else False

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the function on."""
        await self._send(lambda _appliance, _extra: ON)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the function off."""
        await self._send(lambda _appliance, _extra: OFF)

    async def async_toggle(self, **kwargs: Any) -> None:
        """Flip the function, decided from its state when the command is sent."""
        await self._send(
            lambda appliance, extra: (
                OFF
                if appliance.settings.extras.get(extra.id, ON if extra.default_on else OFF) == ON
                else ON
            )
        )


class TimeExtraSwitch(ExtraEntity[TimeExtra], SwitchEntity):
    """A function that runs towards a time of day, held by its time entity."""

    def __init__(
        self, coordinator: NatureRemoCoordinator, appliance_id: str, extra: TimeExtra
    ) -> None:
        super().__init__(coordinator, appliance_id, extra, TimeExtra)

    @property
    def is_on(self) -> bool:
        """Return whether the API reports a time for the function."""
        return self.value not in (None, OFF)

    def _time_value(self, extra: TimeExtra) -> str:
        return stored_time(self.coordinator, self._appliance_id, extra).strftime("%H:%M")

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the function on with the chosen time."""
        await self._send(lambda _appliance, extra: self._time_value(extra))

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the function off."""
        await self._send(lambda _appliance, _extra: OFF)

    async def async_toggle(self, **kwargs: Any) -> None:
        """Flip the function, decided from its state when the command is sent."""
        await self._send(
            lambda appliance, extra: (
                self._time_value(extra)
                if appliance.settings.extras.get(extra.id) in (None, OFF)
                else OFF
            )
        )
