"""Hardware test harness: talk to the printer through an ESPHome Bluetooth proxy.

Runs the project's real protocol code (custom_components/fichero/protocol.py and
imaging.py) without Home Assistant. Dev tool only, not part of the integration.

    python tools/hwtest.py services
    python tools/hwtest.py info
    python tools/hwtest.py text "Hello" [--paper label|continuous] [--density 0-2]
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import logging
import os
import sys
from pathlib import Path
from types import SimpleNamespace

from aioesphomeapi import APIClient

ROOT = Path(__file__).resolve().parent.parent / "custom_components" / "fichero"


def load(name: str):
    spec = importlib.util.spec_from_file_location(
        f"fichero_{name}", ROOT / f"{name}.py", submodule_search_locations=None
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules[f"fichero_{name}"] = mod
    if name == "imaging":  # imaging does `from .protocol import ...`
        spec.loader.exec_module(mod) if False else None
    return spec, mod


# Load protocol first, then patch imaging's relative import onto it.
_pspec, protocol = load("protocol")
_pspec.loader.exec_module(protocol)
src = (
    (ROOT / "imaging.py")
    .read_text()
    .replace("from .protocol import", "from fichero_protocol import")
)
imaging = type(sys)("fichero_imaging")
exec(compile(src, "imaging.py", "exec"), imaging.__dict__)

PROPS = {
    0x02: "read",
    0x04: "write-without-response",
    0x08: "write",
    0x10: "notify",
    0x20: "indicate",
}


class ProxyGatt:
    """bleak-like client over the ESPHome native API."""

    def __init__(self, cli: APIClient, address: int) -> None:
        self.cli, self.address = cli, address
        self.mtu_size = 23
        self.services: list = []
        self._handles: dict[str, int] = {}
        self._stops: list = []
        self._disconnect = None
        self._connected = asyncio.Event()

    async def connect(self) -> None:
        info = await self.cli.device_info()
        flags = info.bluetooth_proxy_feature_flags_compat(self.cli.api_version)
        self._adv_unsub = self.cli.subscribe_bluetooth_le_raw_advertisements(
            lambda r: None
        )  # keep proxy scanner active
        await asyncio.sleep(2)

        def on_state(connected: bool, mtu: int, error: int) -> None:
            print(f"  [proxy] connected={connected} mtu={mtu} error={error}")
            if connected:
                self.mtu_size = mtu
                self._connected.set()

        last = None
        for attempt in range(1, 7):
            try:
                self._disconnect = await self.cli.bluetooth_device_connect(
                    self.address,
                    on_state,
                    timeout=20.0,
                    disconnect_timeout=5.0,
                    feature_flags=flags,
                    has_cache=False,
                    address_type=0,
                )
                print(f"  connected on attempt {attempt}")
                raw = await self.cli.bluetooth_gatt_get_services(self.address)
                break
            except Exception as err:
                last = err
                print(f"  attempt {attempt} failed: {type(err).__name__}: {str(err)[:90]}")
                try:
                    await self.cli.bluetooth_device_disconnect(self.address, timeout=5.0)
                except Exception:
                    pass
                await asyncio.sleep(1)
        else:
            raise last
        for s in raw.services:
            chars = []
            for c in s.characteristics:
                props = [n for bit, n in PROPS.items() if c.properties & bit]
                chars.append(
                    SimpleNamespace(uuid=str(c.uuid).lower(), properties=props, handle=c.handle)
                )
                self._handles[str(c.uuid).lower()] = c.handle
            self.services.append(SimpleNamespace(uuid=str(s.uuid).lower(), characteristics=chars))

    async def start_notify(self, uuid: str, callback) -> None:
        handle = self._handles[uuid]
        stop, cancel = await self.cli.bluetooth_gatt_start_notify(
            self.address, handle, lambda _h, data: callback(None, bytearray(data))
        )
        self._stops.append((stop, cancel))

    async def stop_notify(self, uuid: str) -> None:
        for stop, cancel in self._stops:
            try:
                await stop()
            finally:
                cancel()
        self._stops.clear()

    async def write_gatt_char(self, uuid: str, data, response: bool = False) -> None:
        await self.cli.bluetooth_gatt_write(
            self.address, self._handles[uuid], bytes(data), response
        )

    async def disconnect(self) -> None:
        if self._disconnect:
            self._disconnect()


async def session(host: str, mac: str):
    cli = APIClient(host, 6053, None)
    await cli.connect(login=True)
    gatt = ProxyGatt(cli, int(mac.replace(":", ""), 16))
    await gatt.connect()
    return cli, gatt


def dump_services(gatt: ProxyGatt) -> None:
    print("GATT layout:")
    for s in gatt.services:
        print(" ", s.uuid)
        for c in s.characteristics:
            print("    ", c.uuid, c.properties)


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["services", "info", "text", "image", "raw"])
    ap.add_argument("arg", nargs="?")
    ap.add_argument(
        "--host",
        default=os.environ.get("FICHERO_PROXY_HOST"),
        help="ESPHome proxy IP (or env FICHERO_PROXY_HOST)",
    )
    ap.add_argument(
        "--mac",
        default=os.environ.get("FICHERO_MAC"),
        help="printer Bluetooth address (or env FICHERO_MAC)",
    )
    ap.add_argument("--paper", default="label", choices=["label", "continuous"])
    ap.add_argument("--density", type=int, default=1)
    ap.add_argument("--length-mm", type=int, default=30)
    ap.add_argument("--copies", type=int, default=1)
    ap.add_argument("--head", type=int, default=96)
    ap.add_argument(
        "--pitch-mm", type=float, default=None, help="pad each print to this label pitch"
    )
    ap.add_argument("--no-ff", action="store_true")
    ap.add_argument("--right", action="store_true", help="with --corner: use the top-right corner")
    ap.add_argument(
        "--corner", action="store_true", help="draw the text small in the top-left corner"
    )
    ap.add_argument("--dialect", default="aiyin", choices=["aiyin", "lujiang"])
    ap.add_argument("--blank", action="store_true", help="send an empty raster: feed paper only")
    ap.add_argument("--feed", type=int, default=None, help="extra feed dots after print")
    ap.add_argument("--orientation", default="landscape", choices=["landscape", "portrait"])
    args = ap.parse_args()
    if not args.host or not args.mac:
        ap.error("--host and --mac are required (or set FICHERO_PROXY_HOST and FICHERO_MAC)")
    logging.basicConfig(
        level=logging.DEBUG if __import__("os").environ.get("DEBUG") else logging.INFO
    )

    cli, gatt = await session(args.host, args.mac)
    try:
        dump_services(gatt)
        if args.cmd == "services":
            return 0
        chars = protocol.find_characteristics(gatt.services)
        print("chosen write/notify:", chars)
        if not chars:
            return 1
        proto = protocol.PrinterProtocol(
            gatt,
            chunk_size=min(200, gatt.mtu_size - 3),
            write_uuid=chars[0],
            notify_uuid=chars[1],
            enable_cmd=protocol.ENABLE_LUJIANG
            if args.dialect == "lujiang"
            else protocol.ENABLE_AIYIN,
            stop_cmd=protocol.STOP_LUJIANG if args.dialect == "lujiang" else protocol.STOP_AIYIN,
        )
        await proto.start()
        if args.cmd == "info":
            print(await proto.get_info())
            return 0
        if args.cmd == "raw":
            reply = await proto.send(bytes.fromhex(args.arg), wait=True, timeout=3)
            print("reply:", reply)
            return 0
        label = args.paper == "label"
        length_px = args.length_mm * 8 if label else None
        if args.cmd == "text":
            img = imaging.render_text(
                args.arg or "Hello",
                length_px=length_px,
                head_px=args.head,
                orientation=args.orientation,
            )
        else:
            from PIL import Image

            img = imaging.prepare_image(Image.open(args.arg), head_px=args.head, max_rows=length_px)
        if args.corner:
            from PIL import Image as _I
            from PIL import ImageDraw, ImageFont

            img = _I.new("L", (args.head, length_px), 255)
            font = ImageFont.load_default(size=40)
            draw = ImageDraw.Draw(img)
            x = (
                args.head - 2 - round(draw.textlength(args.arg or "1", font=font))
                if args.right
                else 2
            )
            draw.text((x, 0), args.arg or "1", fill=0, font=font)
        if args.pitch_mm:
            from PIL import Image as _I

            pitch = round(args.pitch_mm * 8)
            canvas = _I.new(img.mode, (img.width, pitch), 255)
            canvas.paste(img, (0, (pitch - img.height) // 2))
            img = canvas
        raster, rows = imaging.to_raster(img, head_px=args.head)
        if args.blank:
            raster = bytes(len(raster))
        print(f"printing {img.size} rows={rows} paper={args.paper}")
        await proto.print_raster(
            raster,
            rows,
            density=args.density,
            paper=protocol.PAPER_GAP if label else protocol.PAPER_CONTINUOUS,
            copies=args.copies,
            head_px=args.head,
            form_feed=not args.no_ff,
            feed_after=args.feed if args.feed is not None else (0 if label else 40),
        )
        print("print_raster finished; status:", await proto.get_status())
        return 0
    finally:
        try:
            await gatt.stop_notify(None)
        except Exception as err:
            print("stop_notify:", err)
        await gatt.disconnect()
        await cli.disconnect()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
