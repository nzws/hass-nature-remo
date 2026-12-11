"""Time entities for vendor-specific air conditioner functions that take a time."""

from datetime import time

from homeassistant.components.time import TimeEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api.client import AirConChange
from .api.models import AirConAppliance, TimeExtra
from .const import DOMAIN
from .coordinator import NatureRemoConfigEntry, NatureRemoCoordinator, Snapshot, parse_extra_time
from .entity import async_add_for_new
from .extras import OFF, ExtraEntity, find_extra, stored_time, usable

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NatureRemoConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create a time entity for every function that takes a time."""
    coordinator = entry.runtime_data

    def make(snapshot: Snapshot) -> dict[str, Entity]:
        return {
            f"{appliance.id}_extra_{extra.id}_time": TimeExtraTime(coordinator, appliance.id, extra)
            for appliance in snapshot.appliances.values()
            if isinstance(appliance, AirConAppliance)
            for extra in appliance.extras
            if isinstance(extra, TimeExtra)
        }

    entry.async_on_unload(async_add_for_new(coordinator, async_add_entities, make))


class TimeExtraTime(ExtraEntity[TimeExtra], TimeEntity):
    """The time a function runs towards.

    While the function is on, this is the time the API reports. While it is
    off the API reports nothing, so the coordinator keeps the chosen time,
    ready for the next time the switch is turned on.
    """

    def __init__(
        self, coordinator: NatureRemoCoordinator, appliance_id: str, extra: TimeExtra
    ) -> None:
        super().__init__(coordinator, appliance_id, extra, TimeExtra, "_time")

    @property
    def native_value(self) -> time | None:
        """Return the reported time, or the chosen one while the function is off."""
        extra = self.extra
        if extra is None:
            return None
        return parse_extra_time(self.value) or stored_time(
            self.coordinator, self._appliance_id, extra
        )

    async def async_set_value(self, value: time) -> None:
        """Remember the time, and send it if the function is on."""

        def build(appliance: AirConAppliance) -> AirConChange:
            extra = find_extra(appliance, self._extra_id, TimeExtra)
            if extra is None or not usable(appliance, extra):
                raise ServiceValidationError(
                    translation_domain=DOMAIN, translation_key="extra_not_available"
                )
            if appliance.settings.extras.get(extra.id) in (None, OFF):
                return AirConChange()
            return AirConChange(extras={extra.id: value.strftime("%H:%M")})

        await self.coordinator.async_change_extra_time(
            self._appliance_id, self._extra_id, value, build
        )
        self.async_write_ha_state()
