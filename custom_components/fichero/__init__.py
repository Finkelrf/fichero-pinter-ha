"""The Fichero Printer integration."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.typing import ConfigType

from .const import DOMAIN
from .printer import FicheroCoordinator
from .services import async_setup_services

PLATFORMS = [Platform.BINARY_SENSOR, Platform.BUTTON, Platform.SENSOR, Platform.TEXT]

type FicheroConfigEntry = ConfigEntry[FicheroCoordinator]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the services once, independent of config entries."""
    async_setup_services(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: FicheroConfigEntry) -> bool:
    """Set up a printer. Never fails when the printer is off or out of range."""
    coordinator = FicheroCoordinator(hass, entry)
    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))

    # Read battery/status in the background; the printer may be asleep.
    entry.async_create_background_task(
        hass, coordinator.async_refresh(), f"{DOMAIN}_initial_refresh"
    )
    return True


async def _async_options_updated(hass: HomeAssistant, entry: FicheroConfigEntry) -> None:
    """Reload so new paper/density/poll options take effect."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: FicheroConfigEntry) -> bool:
    """Unload a printer."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
