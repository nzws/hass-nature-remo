"""Buttons for learned signals and for TV and light presets."""

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api.models import ApplianceBase, LightAppliance, Signal, TvAppliance
from .coordinator import NatureRemoConfigEntry, NatureRemoCoordinator, Snapshot
from .entity import ApplianceEntity, async_add_for_new
from .light import POWER_BUTTONS, has_power_buttons

PARALLEL_UPDATES = 0


def button_label(name: str) -> str:
    """Turn a preset button name such as "vol-up" into "Vol up"."""
    return name.replace("-", " ").replace("_", " ").strip().capitalize() or name


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NatureRemoConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create buttons for signals and presets."""
    coordinator = entry.runtime_data

    def make(snapshot: Snapshot) -> dict[str, Entity]:
        entities: dict[str, Entity] = {}
        for appliance in snapshot.appliances.values():
            if not isinstance(appliance, ApplianceBase):
                continue
            for signal in appliance.signals:
                entities[f"{signal.id}_signal"] = SignalButton(coordinator, appliance.id, signal)
            if isinstance(appliance, TvAppliance):
                for name in appliance.buttons:
                    entities[f"{appliance.id}_button_{name}"] = TvButton(
                        coordinator, appliance.id, name
                    )
            elif isinstance(appliance, LightAppliance):
                # On and off are the light entity's job when the appliance has both.
                hidden = POWER_BUTTONS if has_power_buttons(appliance) else frozenset()
                for name in appliance.buttons:
                    if name not in hidden:
                        entities[f"{appliance.id}_button_{name}"] = LightButton(
                            coordinator, appliance.id, name
                        )
        return entities

    entry.async_on_unload(async_add_for_new(coordinator, async_add_entities, make))


class SignalButton(ApplianceEntity[ApplianceBase], ButtonEntity):
    """A learned infrared signal."""

    def __init__(
        self, coordinator: NatureRemoCoordinator, appliance_id: str, signal: Signal
    ) -> None:
        super().__init__(coordinator, appliance_id, "signal", ApplianceBase)
        self._signal_id = signal.id
        self._attr_unique_id = f"{signal.id}_signal"
        self._last_name = signal.name

    @property
    def _signal(self) -> Signal | None:
        appliance = self.appliance
        return next(
            (signal for signal in appliance.signals if signal.id == self._signal_id)
            if appliance
            else iter(()),
            None,
        )

    @property
    def name(self) -> str:
        """Return the signal's current name, so a rename in the app shows up."""
        signal = self._signal
        if signal is not None:
            self._last_name = signal.name
        return self._last_name or "Signal"

    @property
    def available(self) -> bool:
        """Return whether the appliance still has the signal."""
        return super().available and self._signal is not None

    async def async_press(self) -> None:
        """Send the signal."""
        await self.coordinator.async_send_signal(self._signal_id)


class TvButton(ApplianceEntity[TvAppliance], ButtonEntity):
    """A preset TV button."""

    def __init__(self, coordinator: NatureRemoCoordinator, appliance_id: str, name: str) -> None:
        super().__init__(coordinator, appliance_id, f"button_{name}", TvAppliance)
        self._button = name
        self._attr_name = button_label(name)

    @property
    def available(self) -> bool:
        """Return whether the appliance still has the preset."""
        appliance = self.appliance
        return super().available and appliance is not None and self._button in appliance.buttons

    async def async_press(self) -> None:
        """Press the button."""
        await self.coordinator.async_send_tv(self._appliance_id, self._button)


class LightButton(ApplianceEntity[LightAppliance], ButtonEntity):
    """A preset light button other than on and off."""

    def __init__(self, coordinator: NatureRemoCoordinator, appliance_id: str, name: str) -> None:
        super().__init__(coordinator, appliance_id, f"button_{name}", LightAppliance)
        self._button = name
        self._attr_name = button_label(name)

    @property
    def available(self) -> bool:
        """Return whether the appliance still has the preset."""
        appliance = self.appliance
        return super().available and appliance is not None and self._button in appliance.buttons

    async def async_press(self) -> None:
        """Press the button."""
        await self.coordinator.async_send_light(self._appliance_id, lambda _light: self._button)
