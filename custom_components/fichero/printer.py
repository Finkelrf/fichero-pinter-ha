"""Home Assistant side of the printer: BLE connection, settings, coordinator."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, replace
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from bleak import BleakError
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection
from homeassistant.components import bluetooth
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from PIL import Image

from .const import (
    CONF_DENSITY,
    CONF_FEED_DOTS,
    CONF_HEAD_WIDTH_PX,
    CONF_LABEL_LENGTH_MM,
    CONF_PAPER_TYPE,
    CONF_POLL_MINUTES,
    CONTINUOUS_FEED_DOTS,
    DEFAULT_DENSITY,
    DEFAULT_HEAD_WIDTH_PX,
    DEFAULT_LABEL_FEED_DOTS,
    DEFAULT_LABEL_LENGTH_MM,
    DEFAULT_PAPER_TYPE,
    DEFAULT_POLL_MINUTES,
    DOMAIN,
    PAPER_LABEL,
    WIDE_HEAD_PX,
)
from .imaging import DOTS_PER_MM, prepare_image, render_text, to_raster
from .protocol import (
    DEFAULT_CHUNK,
    PAPER_CONTINUOUS,
    PAPER_GAP,
    PrinterError,
    PrinterInfo,
    PrinterNotFound,
    PrinterNotReady,
    PrinterProtocol,
    PrinterStatus,
    describe_services,
    find_characteristics,
)

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

_LOGGER = logging.getLogger(__name__)

BLE_ERRORS = (BleakError, PrinterError, TimeoutError, OSError)


@dataclass(frozen=True)
class PrintSettings:
    """Everything that shapes one print job."""

    paper_type: str = DEFAULT_PAPER_TYPE
    label_length_mm: int = DEFAULT_LABEL_LENGTH_MM
    density: int = DEFAULT_DENSITY
    head_px: int = DEFAULT_HEAD_WIDTH_PX
    feed_dots: int = DEFAULT_LABEL_FEED_DOTS

    @classmethod
    def from_mapping(cls, data: dict[str, Any]) -> PrintSettings:
        """Build from config-entry options (missing keys use defaults)."""
        return cls(
            paper_type=data.get(CONF_PAPER_TYPE, DEFAULT_PAPER_TYPE),
            label_length_mm=int(data.get(CONF_LABEL_LENGTH_MM, DEFAULT_LABEL_LENGTH_MM)),
            density=int(data.get(CONF_DENSITY, DEFAULT_DENSITY)),
            head_px=int(data.get(CONF_HEAD_WIDTH_PX, DEFAULT_HEAD_WIDTH_PX)),
            feed_dots=int(data.get(CONF_FEED_DOTS, DEFAULT_LABEL_FEED_DOTS)),
        )

    @property
    def is_label(self) -> bool:
        """Sticker-label paper (fixed length) rather than continuous."""
        return self.paper_type == PAPER_LABEL

    @property
    def length_px(self) -> int | None:
        """Fixed label length in dots, or ``None`` on continuous paper."""
        return self.label_length_mm * DOTS_PER_MM if self.is_label else None


class FicheroConnection:
    """Async context manager: connect to the printer, yield a protocol object."""

    def __init__(self, hass: HomeAssistant, address: str, name: str) -> None:
        """Remember the target."""
        self._hass = hass
        self._address = address
        self._name = name
        self._client: BleakClientWithServiceCache | None = None
        self._proto: PrinterProtocol | None = None

    def _device(self) -> Any:
        return bluetooth.async_ble_device_from_address(self._hass, self._address, connectable=True)

    async def __aenter__(self) -> PrinterProtocol:
        """Connect and subscribe."""
        if self._device() is None:
            raise PrinterNotFound(f"{self._address} is not in Bluetooth range")
        try:
            self._client = await establish_connection(
                BleakClientWithServiceCache,
                self._device(),
                self._name,
                max_attempts=3,
                ble_device_callback=self._device,
            )
        except BLE_ERRORS as err:
            seen = bluetooth.async_last_service_info(self._hass, self._address, connectable=True)
            _LOGGER.warning(
                "Connecting to %s failed (seen by %s at %s dBm): %r",
                self._address,
                seen.source if seen else "no scanner",
                seen.rssi if seen else "?",
                err,
            )
            raise
        try:
            chars = find_characteristics(self._client.services)
            if chars is None:
                raise PrinterError("Printer exposes no usable Bluetooth characteristics")
            mtu = getattr(self._client, "mtu_size", 23) or 23
            self._proto = PrinterProtocol(
                self._client,
                chunk_size=min(DEFAULT_CHUNK, mtu - 3),
                write_uuid=chars[0],
                notify_uuid=chars[1],
            )
            await self._proto.start()
        except BLE_ERRORS as err:
            _LOGGER.warning(
                "Setting up %s failed: %r. GATT layout: %s",
                self._address,
                err,
                describe_services(self._client.services),
            )
            self._proto = None
            await self._disconnect()
            raise
        _LOGGER.debug(
            "Connected to %s, write=%s notify=%s mtu=%s", self._address, chars[0], chars[1], mtu
        )
        return self._proto

    async def _disconnect(self) -> None:
        if self._client is not None:
            try:
                await self._client.disconnect()
            except BLE_ERRORS:
                _LOGGER.debug("disconnect failed", exc_info=True)

    async def __aexit__(self, *exc: object) -> None:
        """Always disconnect: the printer sleeps and BLE slots are scarce."""
        if self._proto is not None:
            await self._proto.stop()
        await self._disconnect()


async def async_probe_printer(hass: HomeAssistant, address: str, name: str) -> PrinterInfo:
    """Connect once and read model, firmware, battery and status."""
    async with FicheroConnection(hass, address, name) as proto:
        return await proto.get_info()


async def async_print_image(
    hass: HomeAssistant,
    address: str,
    name: str,
    img: Image.Image,
    settings: PrintSettings,
    copies: int = 1,
    *,
    fit: str = "width",
    rotate: int = 0,
    dither: bool = True,
    is_text: bool = False,
) -> PrinterInfo:
    """Prepare ``img`` for the head and print it. Returns fresh printer info."""

    def _prepare() -> tuple[bytes, int]:
        if is_text:
            ready = img  # already black/white from render_text
        else:
            ready = prepare_image(
                img,
                head_px=settings.head_px,
                max_rows=settings.length_px,
                rotate=rotate,
                dither=dither,
                fit=fit,  # type: ignore[arg-type]
            )
        return to_raster(ready, settings.head_px)

    raster, rows = await hass.async_add_executor_job(_prepare)
    paper = PAPER_GAP if settings.is_label else PAPER_CONTINUOUS
    async with FicheroConnection(hass, address, name) as proto:
        proto.use_model(await proto.get_model())
        await proto.print_raster(
            raster,
            rows,
            density=settings.density,
            paper=paper,
            copies=copies,
            head_px=settings.head_px,
            feed_after=settings.feed_dots if settings.is_label else CONTINUOUS_FEED_DOTS,
        )
        return await proto.get_info()


async def async_render_text(
    hass: HomeAssistant,
    text: str,
    settings: PrintSettings,
    *,
    font_size: int = 0,
    align: str = "center",
    orientation: str = "landscape",
) -> Image.Image:
    """Render text in the executor."""
    return await hass.async_add_executor_job(
        lambda: render_text(
            text,
            head_px=settings.head_px,
            font_size=font_size,
            align=align,  # type: ignore[arg-type]
            orientation=orientation,  # type: ignore[arg-type]
            length_px=settings.length_px,
        )
    )


class FicheroCoordinator(DataUpdateCoordinator[PrinterInfo]):
    """Holds printer state; connects only when asked (the printer sleeps)."""

    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Create the coordinator from a config entry."""
        minutes = int(entry.options.get(CONF_POLL_MINUTES, DEFAULT_POLL_MINUTES))
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN} {entry.title}",
            config_entry=entry,
            update_interval=timedelta(minutes=minutes) if minutes else None,
        )
        self.address: str = entry.data[CONF_ADDRESS]
        self.device_name: str = entry.data.get(CONF_NAME, entry.title)
        self.settings = PrintSettings.from_mapping({**entry.data, **entry.options})
        self.label_text = ""
        self.data = PrinterInfo(
            model=entry.data.get("model"),
            firmware=entry.data.get("firmware"),
            serial=entry.data.get("serial"),
        )
        self._lock = asyncio.Lock()
        self.printing = False

    async def _async_update_data(self) -> PrinterInfo:
        """Poll the printer; a printer that is off is normal, not an error."""
        try:
            async with self._lock:
                info = await async_probe_printer(self.hass, self.address, self.device_name)
        except BLE_ERRORS as err:
            _LOGGER.debug("Printer not reachable: %s", err)
            return self.data
        return self._merge(info)

    def _merge(self, info: PrinterInfo) -> PrinterInfo:
        """Keep old values for fields the printer did not answer."""
        old = self.data
        return PrinterInfo(
            model=info.model or old.model,
            firmware=info.firmware or old.firmware,
            serial=info.serial or old.serial,
            battery=info.battery if info.battery is not None else old.battery,
            status=info.status or old.status,
        )

    @property
    def status(self) -> PrinterStatus | None:
        """Last known status flags."""
        return self.data.status

    async def async_print_image(
        self,
        img: Image.Image,
        *,
        settings: PrintSettings | None = None,
        copies: int = 1,
        fit: str = "width",
        rotate: int = 0,
        dither: bool = True,
        is_text: bool = False,
    ) -> None:
        """Print one image; one job at a time per printer."""
        async with self._lock:
            self.printing = True
            self.async_update_listeners()
            try:
                info = await async_print_image(
                    self.hass,
                    self.address,
                    self.device_name,
                    img,
                    settings or self.settings,
                    copies,
                    fit=fit,
                    rotate=rotate,
                    dither=dither,
                    is_text=is_text,
                )
            except PrinterNotFound as err:
                raise HomeAssistantError(
                    "Printer not reachable. Turn it on and keep it near the "
                    "Bluetooth adapter or proxy."
                ) from err
            except PrinterNotReady as err:
                raise HomeAssistantError(f"Printer not ready: {err}") from err
            except BLE_ERRORS as err:
                raise HomeAssistantError(f"Printing failed: {err}") from err
            finally:
                self.printing = False
                self.async_update_listeners()
        self.async_set_updated_data(self._merge(info))

    async def async_print_text(
        self,
        text: str,
        *,
        settings: PrintSettings | None = None,
        copies: int = 1,
        font_size: int = 0,
        align: str = "center",
        orientation: str | None = None,
    ) -> None:
        """Render and print text.

        Without an explicit orientation, wide print heads print upright across
        the paper and narrow ones print along the roll.
        """
        cfg = settings or self.settings
        if orientation is None:
            orientation = "portrait" if cfg.head_px >= WIDE_HEAD_PX else "landscape"
        img = await async_render_text(
            self.hass, text, cfg, font_size=font_size, align=align, orientation=orientation
        )
        await self.async_print_image(img, settings=cfg, copies=copies, is_text=True)

    def with_overrides(self, **overrides: Any) -> PrintSettings:
        """Entry settings with per-call overrides (``None`` values ignored)."""
        clean = {k: v for k, v in overrides.items() if v is not None}
        return replace(self.settings, **clean)
