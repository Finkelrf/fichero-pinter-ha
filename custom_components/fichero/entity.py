"""Shared entity base."""

from __future__ import annotations

from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .printer import FicheroCoordinator


class FicheroEntity(CoordinatorEntity[FicheroCoordinator]):
    """Base for all Fichero entities."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: FicheroCoordinator, key: str) -> None:
        """Attach to the printer's device."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.address}_{key}"
        info = coordinator.data
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.address)},
            connections={(CONNECTION_BLUETOOTH, coordinator.address)},
            name=coordinator.device_name,
            manufacturer="Fichero / AiYin",
            model=info.model,
            sw_version=info.firmware,
            serial_number=info.serial,
        )

    @property
    def available(self) -> bool:
        """A sleeping printer is normal: stay available, show last known state."""
        return True
