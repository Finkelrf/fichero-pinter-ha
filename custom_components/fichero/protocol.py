"""BLE protocol for Fichero / AiYin D11-family thermal printers.

Pure Python, no Home Assistant imports, so it can be tested on its own.

The command set was documented by the open-source reverse-engineering effort
at https://github.com/0xMH/fichero-printer (MIT). This module is an
independent implementation of that documented protocol.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any, Protocol

_LOGGER = logging.getLogger(__name__)

# One of the four identical BLE UART services the printer exposes (0x18F0).
WRITE_UUID = "00002af1-0000-1000-8000-00805f9b34fb"
NOTIFY_UUID = "00002af0-0000-1000-8000-00805f9b34fb"

# Service UUID prefixes of the UART-style services these printers expose,
# in order of preference. Any other service with a write + notify pair works too.
PREFERRED_SERVICES = ("000018f0", "0000ff00", "49535343", "e7810a71")

DEFAULT_HEAD_PX = 96  # D11s printhead: 96 dots = 12 mm at 203 DPI
DEFAULT_CHUNK = 200  # max BLE write size; lowered to MTU-3 on constrained links

PAPER_GAP = 0x00  # sticker labels with gaps between them
PAPER_BLACK_MARK = 0x01
PAPER_CONTINUOUS = 0x02  # plain paper roll, no markings

# Print job start/stop commands differ between device families.
ENABLE_AIYIN = bytes([0x10, 0xFF, 0xFE, 0x01])
STOP_AIYIN = bytes([0x10, 0xFF, 0xFE, 0x45])
ENABLE_LUJIANG = bytes([0x10, 0xFF, 0xF1, 0x03])
STOP_LUJIANG = bytes([0x10, 0xFF, 0xF1, 0x45])


def is_lujiang_model(model: str | None) -> bool:
    """Models of the Lujiang family (``D1_LJ...``) use their own start/stop bytes."""
    name = (model or "").upper()
    return "_LJ" in name or name.startswith("D1_")


MAX_ROWS = 4000  # hard safety cap on one print (about 50 cm)

# Timing (seconds), tuned against D11s firmware 2.4.6 by the reference project.
DELAY_AFTER_DENSITY = 0.10
DELAY_COMMAND_GAP = 0.05
DELAY_CHUNK_GAP = 0.02
DELAY_RASTER_SETTLE = 0.50
DELAY_AFTER_FEED = 0.30
DELAY_NOTIFY_EXTRA = 0.05


def find_characteristics(services: Any) -> tuple[str, str] | None:
    """Pick (write_uuid, notify_uuid) from a client's GATT services.

    Tries the known UART services first, then any service that has a
    characteristic to write to and one to listen on (they may be the same).
    """

    def rank(service: Any) -> int:
        uuid = str(service.uuid).lower()
        for i, prefix in enumerate(PREFERRED_SERVICES):
            if uuid.startswith(prefix):
                return i
        return len(PREFERRED_SERVICES)

    for service in sorted(services, key=rank):
        write = notify = None
        for char in service.characteristics:
            props = set(char.properties)
            if write is None and props & {"write-without-response", "write"}:
                write = char.uuid
            if notify is None and "notify" in props:
                notify = char.uuid
        if write and notify:
            return write, notify
    return None


def describe_services(services: Any) -> str:
    """One-line GATT layout for log messages."""
    return "; ".join(
        f"{s.uuid}: " + ", ".join(f"{c.uuid}[{'/'.join(c.properties)}]" for c in s.characteristics)
        for s in services
    )


class PrinterError(Exception):
    """Base error for printer operations."""


class PrinterNotFound(PrinterError):
    """The printer is not in Bluetooth range / not advertising."""


class PrinterTimeout(PrinterError):
    """The printer did not answer in time."""


class PrinterNotReady(PrinterError):
    """The printer reports a condition that blocks printing."""


class GattClient(Protocol):
    """The subset of a bleak client this module uses."""

    async def write_gatt_char(self, char: str, data: Any, response: bool = ...) -> None:
        """Write to a characteristic."""

    async def start_notify(self, char: str, callback: Any) -> None:
        """Subscribe to notifications."""

    async def stop_notify(self, char: str) -> None:
        """Unsubscribe from notifications."""


@dataclass(frozen=True)
class PrinterStatus:
    """Decoded status byte (command ``10 FF 40``)."""

    raw: int

    @property
    def printing(self) -> bool:
        """Printer is currently printing."""
        return bool(self.raw & 0x01)

    @property
    def cover_open(self) -> bool:
        """Cover is open."""
        return bool(self.raw & 0x02)

    @property
    def no_paper(self) -> bool:
        """Out of paper."""
        return bool(self.raw & 0x04)

    @property
    def low_battery(self) -> bool:
        """Battery is low."""
        return bool(self.raw & 0x08)

    @property
    def overheated(self) -> bool:
        """Printhead is too hot."""
        return bool(self.raw & 0x10 or self.raw & 0x40)

    @property
    def charging(self) -> bool:
        """USB charger connected."""
        return bool(self.raw & 0x20)

    @property
    def ok(self) -> bool:
        """True when nothing blocks printing."""
        return not (self.cover_open or self.no_paper or self.overheated)

    @property
    def summary(self) -> str:
        """Single most important state, as a stable key."""
        for name in ("overheated", "cover_open", "no_paper", "low_battery"):
            if getattr(self, name):
                return name
        if self.printing:
            return "printing"
        if self.charging:
            return "charging"
        return "ready"


@dataclass(frozen=True)
class PrinterInfo:
    """Static and live printer information."""

    model: str | None = None
    firmware: str | None = None
    serial: str | None = None
    battery: int | None = None
    status: PrinterStatus | None = None


def build_raster_header(head_px: int, rows: int) -> bytes:
    """ESC/POS ``GS v 0`` raster header for ``rows`` rows of ``head_px`` dots."""
    bytes_per_row = head_px // 8
    return bytes(
        [
            0x1D,
            0x76,
            0x30,
            0x00,
            bytes_per_row & 0xFF,
            (bytes_per_row >> 8) & 0xFF,
            rows & 0xFF,
            (rows >> 8) & 0xFF,
        ]
    )


class PrinterProtocol:
    """Talk to one connected printer."""

    def __init__(
        self,
        client: GattClient,
        chunk_size: int = DEFAULT_CHUNK,
        write_uuid: str = WRITE_UUID,
        notify_uuid: str = NOTIFY_UUID,
        enable_cmd: bytes = ENABLE_AIYIN,
        stop_cmd: bytes = STOP_AIYIN,
    ) -> None:
        """Wrap an already connected GATT client."""
        self._client = client
        self._write_uuid = write_uuid
        self._notify_uuid = notify_uuid
        self._enable_cmd = enable_cmd
        self._stop_cmd = stop_cmd
        self._reliable_writes = True
        self._chunk = max(20, chunk_size)
        self._buf = bytearray()
        self._event = asyncio.Event()
        self._lock = asyncio.Lock()

    def _on_notify(self, _char: Any, data: bytearray) -> None:
        self._buf.extend(data)
        self._event.set()

    async def start(self) -> None:
        """Subscribe to printer replies."""
        await self._client.start_notify(self._notify_uuid, self._on_notify)

    async def stop(self) -> None:
        """Unsubscribe; ignore errors on an already dropped link."""
        try:
            await self._client.stop_notify(self._notify_uuid)
        except Exception:
            _LOGGER.debug("stop_notify failed", exc_info=True)

    async def send(self, data: bytes, wait: bool = False, timeout: float = 2.0) -> bytes:
        """Write a command; optionally wait for the reply."""
        async with self._lock:
            if wait:
                self._buf.clear()
                self._event.clear()
            await self._client.write_gatt_char(self._write_uuid, data, response=False)
            if wait:
                try:
                    await asyncio.wait_for(self._event.wait(), timeout=timeout)
                except TimeoutError as err:
                    raise PrinterTimeout(
                        f"No reply to command {data[:4].hex()} within {timeout}s"
                    ) from err
                await asyncio.sleep(DELAY_NOTIFY_EXTRA)
            return bytes(self._buf)

    async def send_chunked(self, data: bytes) -> None:
        """Write a large payload in MTU-sized pieces.

        Pieces go out as acknowledged writes, so a packet lost on a congested
        Bluetooth proxy link fails the print instead of leaving the printer with
        half an image. If the characteristic refuses acknowledged writes the
        payload falls back to fire-and-forget writes.
        """
        async with self._lock:
            reliable = self._reliable_writes
            for i in range(0, len(data), self._chunk):
                piece = data[i : i + self._chunk]
                if reliable:
                    try:
                        await self._client.write_gatt_char(self._write_uuid, piece, response=True)
                    except Exception as err:
                        if i:  # worked before: a real link error, not "unsupported"
                            raise
                        _LOGGER.debug("Acknowledged writes unsupported (%r), falling back", err)
                        self._reliable_writes = reliable = False
                        await self._client.write_gatt_char(self._write_uuid, piece, response=False)
                else:
                    await self._client.write_gatt_char(self._write_uuid, piece, response=False)
                    await asyncio.sleep(DELAY_CHUNK_GAP)

    # --- info -------------------------------------------------------------

    async def _text(self, command: bytes) -> str | None:
        reply = await self.send(command, wait=True)
        return reply.decode(errors="replace").strip() or None

    async def get_model(self) -> str | None:
        """Model string, e.g. ``D11s``."""
        return await self._text(bytes([0x10, 0xFF, 0x20, 0xF0]))

    def use_model(self, model: str | None) -> None:
        """Pick the start/stop commands that match the printer family."""
        if is_lujiang_model(model):
            self._enable_cmd, self._stop_cmd = ENABLE_LUJIANG, STOP_LUJIANG
        else:
            self._enable_cmd, self._stop_cmd = ENABLE_AIYIN, STOP_AIYIN

    async def get_firmware(self) -> str | None:
        """Firmware version."""
        return await self._text(bytes([0x10, 0xFF, 0x20, 0xF1]))

    async def get_serial(self) -> str | None:
        """Serial number."""
        return await self._text(bytes([0x10, 0xFF, 0x20, 0xF2]))

    async def get_battery(self) -> int | None:
        """Battery percent."""
        reply = await self.send(bytes([0x10, 0xFF, 0x50, 0xF1]), wait=True)
        if len(reply) >= 2:
            return min(reply[-1], 100)
        return None

    async def get_status(self) -> PrinterStatus:
        """Current status flags."""
        reply = await self.send(bytes([0x10, 0xFF, 0x40]), wait=True)
        if not reply:
            raise PrinterError("Empty status reply")
        return PrinterStatus(reply[-1])

    async def get_info(self) -> PrinterInfo:
        """Query everything; a failed single query becomes ``None``."""

        async def safe(coro: Any) -> Any:
            try:
                return await coro
            except PrinterError:
                return None

        return PrinterInfo(
            model=await safe(self.get_model()),
            firmware=await safe(self.get_firmware()),
            serial=await safe(self.get_serial()),
            battery=await safe(self.get_battery()),
            status=await safe(self.get_status()),
        )

    # --- config -----------------------------------------------------------

    async def _config(self, command: bytes) -> bool:
        """Send a setting; some models never acknowledge it, so no reply is not fatal."""
        try:
            return await self.send(command, wait=True) == b"OK"
        except PrinterTimeout:
            _LOGGER.debug("No acknowledgement for %s, continuing", command.hex())
            return False

    async def set_density(self, level: int) -> bool:
        """0 light, 1 medium, 2 dark."""
        return await self._config(bytes([0x10, 0xFF, 0x10, 0x00, level]))

    async def set_paper_type(self, paper: int) -> bool:
        """0 gap labels, 1 black mark, 2 continuous."""
        return await self._config(bytes([0x10, 0xFF, 0x84, paper]))

    # --- printing ---------------------------------------------------------

    async def wait_idle(self, timeout: float = 20.0) -> PrinterStatus:
        """Poll status until the printer answers and is no longer printing.

        A printer that is still feeding paper does not answer status queries.
        """
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            try:
                status = await self.get_status()
                if not status.printing:
                    return status
            except PrinterTimeout:
                if loop.time() >= deadline:
                    raise
            if loop.time() >= deadline:
                return status
            await asyncio.sleep(0.5)

    async def stop_print(self) -> bool:
        """AiYin 'stop print' (``10 FF FE 45``); waits for 0xAA or OK."""
        try:
            reply = await self.send(self._stop_cmd, wait=True, timeout=30.0)
        except PrinterTimeout:
            return False
        return bool(reply) and (reply[0] == 0xAA or reply.startswith(b"OK"))

    async def print_raster(
        self,
        raster: bytes,
        rows: int,
        *,
        density: int,
        paper: int,
        copies: int = 1,
        head_px: int = DEFAULT_HEAD_PX,
        feed_after: int = 0,
        form_feed: bool = True,
    ) -> None:
        """Print ``copies`` of a packed 1-bit raster (1 = black, MSB first)."""
        if not 0 < rows <= MAX_ROWS:
            raise ValueError(f"rows must be 1..{MAX_ROWS}, got {rows}")
        if len(raster) != (head_px // 8) * rows:
            raise ValueError("raster size does not match head width x rows")

        await self.set_density(density)
        await asyncio.sleep(DELAY_AFTER_DENSITY)

        for _ in range(copies):
            status = await self.wait_idle()
            if not status.ok:
                raise PrinterNotReady(f"{status.summary} (status 0x{status.raw:02X})")

            await self.set_paper_type(paper)
            await asyncio.sleep(DELAY_COMMAND_GAP)
            await self.send(b"\x00" * 12)  # wake up
            await asyncio.sleep(DELAY_COMMAND_GAP)
            await self.send(self._enable_cmd)
            await asyncio.sleep(DELAY_COMMAND_GAP)

            await self.send_chunked(build_raster_header(head_px, rows) + raster)
            await asyncio.sleep(DELAY_RASTER_SETTLE)

            if form_feed:
                await self.send(bytes([0x1D, 0x0C]))  # form feed: next label
                await asyncio.sleep(DELAY_AFTER_FEED)
            if feed_after:
                await self.send(bytes([0x1B, 0x4A, feed_after & 0xFF]))
                await asyncio.sleep(DELAY_COMMAND_GAP)

            if not await self.stop_print():
                _LOGGER.warning("No OK/0xAA from printer after stop command")
