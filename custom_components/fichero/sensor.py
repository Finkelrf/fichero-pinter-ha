"""Sensors: battery and status."""

from __future__ import annotations

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.const import PERCENTAGE, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import FicheroConfigEntry
from .entity import FicheroEntity
from .printer import FicheroCoordinator

STATUS_OPTIONS = [
    "ready",
    "printing",
    "charging",
    "low_battery",
    "no_paper",
    "cover_open",
    "overheated",
]


async def async_setup_entry(
    hass: HomeAssistant, entry: FicheroConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Add the sensors."""
    coordinator = entry.runtime_data
    async_add_entities([FicheroBattery(coordinator), FicheroStatus(coordinator)])


class FicheroBattery(FicheroEntity, SensorEntity):
    """Battery level, as of the last connection."""

    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: FicheroCoordinator) -> None:
        """Init."""
        super().__init__(coordinator, "battery")

    @property
    def native_value(self) -> int | None:
        """Battery percent."""
        return self.coordinator.data.battery


class FicheroStatus(FicheroEntity, SensorEntity):
    """Printer status, as of the last connection."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = STATUS_OPTIONS
    _attr_translation_key = "status"

    def __init__(self, coordinator: FicheroCoordinator) -> None:
        """Init."""
        super().__init__(coordinator, "status")

    @property
    def native_value(self) -> str | None:
        """Most important status flag."""
        status = self.coordinator.data.status
        return status.summary if status else None
