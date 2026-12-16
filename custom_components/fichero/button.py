"""Buttons: print the text box, refresh status."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import FicheroConfigEntry
from .entity import FicheroEntity
from .printer import FicheroCoordinator


async def async_setup_entry(
    hass: HomeAssistant, entry: FicheroConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Add the buttons."""
    coordinator = entry.runtime_data
    async_add_entities(
        [
            FicheroPrintButton(coordinator),
            FicheroRefreshButton(coordinator),
        ]
    )


class FicheroPrintButton(FicheroEntity, ButtonEntity):
    """Print what is in the label text box."""

    _attr_translation_key = "print_label"

    def __init__(self, coordinator: FicheroCoordinator) -> None:
        """Init."""
        super().__init__(coordinator, "print_label")

    async def async_press(self) -> None:
        """Print the text entity's content."""
        text = self.coordinator.label_text.strip()
        if not text:
            raise ServiceValidationError("The label text is empty")
        await self.coordinator.async_print_text(text)


class FicheroRefreshButton(FicheroEntity, ButtonEntity):
    """Connect and re-read battery and status."""

    _attr_translation_key = "refresh"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: FicheroCoordinator) -> None:
        """Init."""
        super().__init__(coordinator, "refresh")

    async def async_press(self) -> None:
        """Refresh now."""
        await self.coordinator.async_request_refresh()
