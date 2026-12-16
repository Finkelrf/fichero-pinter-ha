"""Binary sensor: is the printer switched on and in Bluetooth range."""

from __future__ import annotations

import logging
from datetime import timedelta
from time import monotonic

from homeassistant.components import bluetooth
from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_time_interval

from . import FicheroConfigEntry
from .entity import FicheroEntity
from .printer import FicheroCoordinator

_LOGGER = logging.getLogger(__name__)

# Home Assistant itself only notices a vanished connectable device after 3-5
# minutes, so the printer is declared off when it has been silent this long.
OFFLINE_AFTER = 60.0
CHECK_EVERY = timedelta(seconds=10)


async def async_setup_entry(
    hass: HomeAssistant, entry: FicheroConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Add the online sensor."""
    async_add_entities(
        [FicheroOnlineSensor(entry.runtime_data), FicheroPrintingSensor(entry.runtime_data)]
    )


class FicheroOnlineSensor(FicheroEntity, BinarySensorEntity):
    """On while the printer is advertising, i.e. switched on and within range."""

    _attr_translation_key = "online"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY

    def __init__(self, coordinator: FicheroCoordinator) -> None:
        """Init."""
        super().__init__(coordinator, "online")
        self._attr_is_on = False
        self._last_seen = 0.0

    async def async_added_to_hass(self) -> None:
        """Follow the printer's Bluetooth advertisements."""
        await super().async_added_to_hass()
        address = self.coordinator.address
        self._attr_is_on = bluetooth.async_address_present(self.hass, address, connectable=True)
        if self._attr_is_on:
            self._last_seen = monotonic()

        @callback
        def _seen(
            service_info: bluetooth.BluetoothServiceInfoBleak,
            change: bluetooth.BluetoothChange,
        ) -> None:
            self._last_seen = monotonic()
            self._set(True)

        @callback
        def _gone(service_info: bluetooth.BluetoothServiceInfoBleak) -> None:
            self._set(False)

        self.async_on_remove(
            bluetooth.async_register_callback(
                self.hass,
                _seen,
                bluetooth.BluetoothCallbackMatcher(address=address, connectable=True),
                bluetooth.BluetoothScanningMode.ACTIVE,
            )
        )

        @callback
        def _check(_now: object) -> None:
            info = bluetooth.async_last_service_info(self.hass, address, connectable=True)
            seen = max(self._last_seen, info.time if info else 0.0)
            if monotonic() - seen > OFFLINE_AFTER:
                self._set(False)

        self.async_on_remove(async_track_time_interval(self.hass, _check, CHECK_EVERY))
        self.async_on_remove(
            bluetooth.async_track_unavailable(self.hass, _gone, address, connectable=True)
        )

    @callback
    def _set(self, value: bool) -> None:
        if self._attr_is_on != value:
            _LOGGER.warning(
                "Printer %s is now %s", self.coordinator.address, "on" if value else "off"
            )
            self._attr_is_on = value
            self.async_write_ha_state()


class FicheroPrintingSensor(FicheroEntity, BinarySensorEntity):
    """On while a print job is running."""

    _attr_translation_key = "printing"
    _attr_device_class = BinarySensorDeviceClass.RUNNING

    def __init__(self, coordinator: FicheroCoordinator) -> None:
        """Init."""
        super().__init__(coordinator, "printing")

    @property
    def is_on(self) -> bool:
        """A print job is in progress."""
        return self.coordinator.printing
