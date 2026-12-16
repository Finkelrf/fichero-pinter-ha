"""Text box on the dashboard: what to print next."""

from __future__ import annotations

from homeassistant.components.text import TextEntity, TextMode
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from . import FicheroConfigEntry
from .entity import FicheroEntity
from .printer import FicheroCoordinator


async def async_setup_entry(
    hass: HomeAssistant, entry: FicheroConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Add the label text entity."""
    async_add_entities([FicheroLabelText(entry.runtime_data)])


class FicheroLabelText(FicheroEntity, TextEntity, RestoreEntity):
    """Holds the text the Print button will print."""

    _attr_translation_key = "label_text"
    _attr_native_max = 255
    _attr_mode = TextMode.TEXT

    def __init__(self, coordinator: FicheroCoordinator) -> None:
        """Init."""
        super().__init__(coordinator, "label_text")

    async def async_added_to_hass(self) -> None:
        """Restore the last text after a restart."""
        await super().async_added_to_hass()
        if (last := await self.async_get_last_state()) and last.state not in (
            "unknown",
            "unavailable",
        ):
            self.coordinator.label_text = last.state

    @property
    def native_value(self) -> str:
        """Current text."""
        return self.coordinator.label_text

    async def async_set_value(self, value: str) -> None:
        """Store new text."""
        self.coordinator.label_text = value
        self.async_write_ha_state()
