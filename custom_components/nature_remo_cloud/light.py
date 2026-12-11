"""Light entity for lights that have separate on and off buttons."""

from typing import Any

from homeassistant.components.light import LightEntity
from homeassistant.components.light.const import ColorMode
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api.models import LightAppliance
from .coordinator import NatureRemoConfigEntry, NatureRemoCoordinator, Snapshot
from .entity import ApplianceEntity, async_add_for_new

PARALLEL_UPDATES = 0

ON_BUTTON = "on"
OFF_BUTTON = "off"
POWER_BUTTONS = frozenset({ON_BUTTON, OFF_BUTTON})


def has_power_buttons(light: LightAppliance) -> bool:
    """Return whether the light can be switched on and off deterministically.

    A light that only has a toggle button cannot, so it gets buttons alone.
    """
    return set(light.buttons) >= POWER_BUTTONS


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NatureRemoConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create a light entity for every light with on and off buttons."""
    coordinator = entry.runtime_data

    def make(snapshot: Snapshot) -> dict[str, Entity]:
        return {
            f"{appliance.id}_light": NatureRemoLight(coordinator, appliance.id)
            for appliance in snapshot.appliances.values()
            if isinstance(appliance, LightAppliance) and has_power_buttons(appliance)
        }

    entry.async_on_unload(async_add_for_new(coordinator, async_add_entities, make))


class NatureRemoLight(ApplianceEntity[LightAppliance], LightEntity):
    """A light controlled over infrared.

    The state is what the API last recorded, not a reading from the light.
    """

    _attr_name = None
    _attr_assumed_state = True
    _attr_color_mode = ColorMode.ONOFF
    _attr_supported_color_modes = {ColorMode.ONOFF}  # noqa: RUF012

    def __init__(self, coordinator: NatureRemoCoordinator, appliance_id: str) -> None:
        super().__init__(coordinator, appliance_id, "light", LightAppliance)

    @property
    def available(self) -> bool:
        """Return whether the light still has both power buttons."""
        light = self.appliance
        return super().available and light is not None and has_power_buttons(light)

    @property
    def is_on(self) -> bool | None:
        """Return the recorded power state."""
        light = self.appliance
        return light.power_on if light else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Switch the light on."""
        await self.coordinator.async_send_light(self._appliance_id, lambda _light: ON_BUTTON)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Switch the light off."""
        await self.coordinator.async_send_light(self._appliance_id, lambda _light: OFF_BUTTON)

    async def async_toggle(self, **kwargs: Any) -> None:
        """Flip the light, decided from its state when the command is sent."""
        await self.coordinator.async_send_light(
            self._appliance_id, lambda light: OFF_BUTTON if light.power_on else ON_BUTTON
        )
