"""Shared base of the entities for vendor-specific air conditioner functions."""

from collections.abc import Callable
from datetime import time

from homeassistant.exceptions import ServiceValidationError

from .api.client import AirConChange
from .api.models import AirConAppliance, AirConExtra, TimeExtra
from .const import DOMAIN
from .coordinator import NatureRemoCoordinator
from .entity import ApplianceEntity

OFF = "off"
ON = "on"
FALLBACK_TIME = time(7, 0)

# Ids with a translated name. Any other id is named with the text the API gives.
KNOWN_EXTRA_IDS = frozenset({"powerful", "hotwind", "autoclean", "new_sleep", "humid", "dehumid"})


def find_extra[T: AirConExtra](
    appliance: AirConAppliance, extra_id: str, kind: type[T]
) -> T | None:
    """Return the extra of the given id and kind, if the appliance has it."""
    for extra in appliance.extras:
        if extra.id == extra_id and isinstance(extra, kind):
            return extra
    return None


def usable(appliance: AirConAppliance, extra: AirConExtra | None) -> bool:
    """Return whether an extra can be changed right now.

    The API marks an extra unavailable when the mode does not offer it or when
    it conflicts with one that is active. Extras are also not offered while the
    unit is off, because changing one would not be a request to start it.
    """
    return extra is not None and extra.available and appliance.settings.power_on


def stored_time(coordinator: NatureRemoCoordinator, appliance_id: str, extra: TimeExtra) -> time:
    """Return the time to use when a time extra is switched on."""
    chosen = coordinator.extra_times.get((appliance_id, extra.id))
    return chosen or extra.default_time or FALLBACK_TIME


def parse_time(value: str | None) -> time | None:
    """Parse the HH:MM the API reports for an active time extra."""
    if not value or value == OFF:
        return None
    try:
        return time.fromisoformat(value)
    except ValueError:
        return None


class ExtraEntity[T: AirConExtra](ApplianceEntity[AirConAppliance]):
    """An entity for one vendor-specific function."""

    def __init__(
        self,
        coordinator: NatureRemoCoordinator,
        appliance_id: str,
        extra: T,
        kind: type[T],
        key_suffix: str = "",
    ) -> None:
        super().__init__(
            coordinator, appliance_id, f"extra_{extra.id}{key_suffix}", AirConAppliance
        )
        self._extra_id = extra.id
        self._extra_kind = kind
        if extra.id in KNOWN_EXTRA_IDS:
            self._attr_translation_key = f"extra_{extra.id}{key_suffix}"
        else:
            self._attr_name = extra.text or extra.id

    @property
    def extra(self) -> T | None:
        """Return the function as of the latest snapshot."""
        appliance = self.appliance
        return find_extra(appliance, self._extra_id, self._extra_kind) if appliance else None

    @property
    def value(self) -> str | None:
        """Return the value the API reports. None means the function is at its default."""
        appliance = self.appliance
        return appliance.settings.extras.get(self._extra_id) if appliance else None

    @property
    def available(self) -> bool:
        """Return whether the function can be changed right now."""
        appliance = self.appliance
        return super().available and appliance is not None and usable(appliance, self.extra)

    async def _send(self, resolve: Callable[[AirConAppliance, T], str | None]) -> None:
        """Send the value resolve chooses once the command holds the lock.

        resolve returns None to send nothing.
        """

        def build(appliance: AirConAppliance) -> AirConChange:
            extra = find_extra(appliance, self._extra_id, self._extra_kind)
            if extra is None or not usable(appliance, extra):
                raise ServiceValidationError(
                    translation_domain=DOMAIN, translation_key="extra_not_available"
                )
            value = resolve(appliance, extra)
            return AirConChange(extras={} if value is None else {extra.id: value})

        await self.coordinator.async_update_aircon(self._appliance_id, build)
