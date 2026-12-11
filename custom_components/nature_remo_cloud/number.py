"""Number entity for the temperature offset of relative modes."""

from homeassistant.components.number import NumberDeviceClass, NumberEntity
from homeassistant.const import UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api.client import AirConChange
from .api.models import AirConAppliance, RelativeTemperatures, TemperatureValue, nearest
from .const import DOMAIN
from .coordinator import NatureRemoConfigEntry, NatureRemoCoordinator, Snapshot
from .entity import ApplianceEntity, async_add_for_new

PARALLEL_UPDATES = 0


def relative_values(appliance: AirConAppliance) -> tuple[TemperatureValue, ...] | None:
    """Return the offsets of the current mode, if it works with offsets."""
    mode = appliance.modes.get(appliance.settings.mode)
    if mode and isinstance(mode.temperature, RelativeTemperatures):
        return mode.temperature.values
    return None


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NatureRemoConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create an offset entity for every air conditioner with a relative mode."""
    coordinator = entry.runtime_data

    def make(snapshot: Snapshot) -> dict[str, Entity]:
        return {
            f"{appliance.id}_auto_temperature_offset": AutoTemperatureOffset(
                coordinator, appliance.id
            )
            for appliance in snapshot.appliances.values()
            if isinstance(appliance, AirConAppliance)
            and any(
                isinstance(mode.temperature, RelativeTemperatures)
                for mode in appliance.modes.values()
            )
        }

    entry.async_on_unload(async_add_for_new(coordinator, async_add_entities, make))


class AutoTemperatureOffset(ApplianceEntity[AirConAppliance], NumberEntity):
    """How far above or below its own target the unit should aim.

    This is a temperature difference, so it is kept out of the climate entity,
    whose target temperature Home Assistant converts as an absolute value.
    """

    _attr_translation_key = "auto_temperature_offset"
    _attr_device_class = NumberDeviceClass.TEMPERATURE_DELTA

    def __init__(self, coordinator: NatureRemoCoordinator, appliance_id: str) -> None:
        super().__init__(coordinator, appliance_id, "auto_temperature_offset", AirConAppliance)

    @property
    def _range(self) -> tuple[TemperatureValue, ...] | None:
        """Return the offsets of the current mode, or of any relative mode while not in one.

        The fallback keeps the range meaningful while the entity is unavailable.
        """
        appliance = self.appliance
        if appliance is None:
            return None
        return relative_values(appliance) or next(
            (
                mode.temperature.values
                for mode in appliance.modes.values()
                if isinstance(mode.temperature, RelativeTemperatures)
            ),
            None,
        )

    @property
    def _active(self) -> bool:
        appliance = self.appliance
        return (
            appliance is not None
            and appliance.settings.power_on
            and relative_values(appliance) is not None
        )

    @property
    def available(self) -> bool:
        """Return whether the unit is running in a mode that takes an offset."""
        return super().available and self._active

    @property
    def native_unit_of_measurement(self) -> str:
        """Return the unit the appliance works in."""
        appliance = self.appliance
        if appliance and appliance.temperature_unit == "f":
            return UnitOfTemperature.FAHRENHEIT
        return UnitOfTemperature.CELSIUS

    @property
    def native_min_value(self) -> float:
        """Return the lowest offset."""
        values = self._range
        return values[0].value if values else 0

    @property
    def native_max_value(self) -> float:
        """Return the highest offset."""
        values = self._range
        return values[-1].value if values else 0

    @property
    def native_step(self) -> float | None:
        """Return the distance between two offsets."""
        values = self._range
        return values[1].value - values[0].value if values and len(values) > 1 else None

    @property
    def native_value(self) -> float | None:
        """Return the current offset."""
        appliance = self.appliance
        if appliance is None or not self._active:
            return None
        try:
            return float(appliance.settings.temperature)
        except ValueError:
            return None

    async def async_set_native_value(self, value: float) -> None:
        """Send the nearest offered offset."""

        def build(appliance: AirConAppliance) -> AirConChange:
            values = relative_values(appliance)
            if values is None or not appliance.settings.power_on:
                raise ServiceValidationError(
                    translation_domain=DOMAIN, translation_key="offset_not_settable"
                )
            return AirConChange(temperature=nearest(values, value).raw)

        await self.coordinator.async_update_aircon(self._appliance_id, build)
