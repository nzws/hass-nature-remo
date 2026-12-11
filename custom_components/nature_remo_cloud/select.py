"""Selects for vendor-specific air conditioner functions with several options."""

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api.models import AirConAppliance, ChoiceExtra
from .const import DOMAIN
from .coordinator import NatureRemoConfigEntry, NatureRemoCoordinator, Snapshot
from .entity import async_add_for_new
from .extras import ExtraEntity

PARALLEL_UPDATES = 0


def option_values(extra: ChoiceExtra) -> dict[str, str]:
    """Map the label shown for each option to the value the API expects.

    The API's own text is the label. If two options share a text, values are
    shown instead so every option stays selectable.
    """
    labels = {option.text or option.value: option.value for option in extra.options}
    if len(labels) == len(extra.options):
        return labels
    return {option.value: option.value for option in extra.options}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NatureRemoConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create a select for every function with several options."""
    coordinator = entry.runtime_data

    def make(snapshot: Snapshot) -> dict[str, Entity]:
        return {
            f"{appliance.id}_extra_{extra.id}": ChoiceExtraSelect(coordinator, appliance.id, extra)
            for appliance in snapshot.appliances.values()
            if isinstance(appliance, AirConAppliance)
            for extra in appliance.extras
            if isinstance(extra, ChoiceExtra)
        }

    entry.async_on_unload(async_add_for_new(coordinator, async_add_entities, make))


class ChoiceExtraSelect(ExtraEntity[ChoiceExtra], SelectEntity):
    """A function with several options."""

    def __init__(
        self, coordinator: NatureRemoCoordinator, appliance_id: str, extra: ChoiceExtra
    ) -> None:
        super().__init__(coordinator, appliance_id, extra, ChoiceExtra)

    @property
    def options(self) -> list[str]:
        """Return the option labels."""
        extra = self.extra
        return list(option_values(extra)) if extra else []

    @property
    def current_option(self) -> str | None:
        """Return the reported option, or the default when the API reports none."""
        extra = self.extra
        if extra is None:
            return None
        value = self.value
        if value is None:
            value = next((option.value for option in extra.options if option.default), None)
        return next(
            (label for label, candidate in option_values(extra).items() if candidate == value),
            None,
        )

    async def async_select_option(self, option: str) -> None:
        """Send the value behind the chosen label."""

        def resolve(_appliance: AirConAppliance, extra: ChoiceExtra) -> str:
            values = option_values(extra)
            if option not in values:
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="option_not_available",
                    translation_placeholders={"option": option},
                )
            return values[option]

        await self._send(resolve)
