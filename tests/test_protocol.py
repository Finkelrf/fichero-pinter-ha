"""Protocol tests against a fake printer."""

import pytest

from custom_components.fichero.protocol import (
    PAPER_CONTINUOUS,
    PAPER_GAP,
    PrinterNotReady,
    PrinterProtocol,
    PrinterStatus,
    build_raster_header,
)

from .fake_printer import FakePrinter


async def make(status=0x00, chunk=200, silent_config=False):
    fake = FakePrinter(status, silent_config)
    proto = PrinterProtocol(fake, chunk_size=chunk)
    await proto.start()
    return fake, proto


def test_header_96px_240_rows():
    assert build_raster_header(96, 240) == bytes([0x1D, 0x76, 0x30, 0x00, 0x0C, 0x00, 0xF0, 0x00])


def test_header_rows_over_255():
    assert build_raster_header(96, 300)[6:8] == bytes([0x2C, 0x01])


@pytest.mark.parametrize(
    ("raw", "summary", "ok"),
    [
        (0x00, "ready", True),
        (0x04, "no_paper", False),
        (0x02, "cover_open", False),
        (0x40, "overheated", False),
        (0x08, "low_battery", True),
        (0x20, "charging", True),
        (0x01, "printing", True),
    ],
)
def test_status_decode(raw, summary, ok):
    status = PrinterStatus(raw)
    assert status.summary == summary
    assert status.ok is ok


async def test_info():
    _, proto = await make()
    info = await proto.get_info()
    assert (info.model, info.firmware, info.serial, info.battery) == (
        "D11s",
        "2.4.6",
        "SN12345",
        86,
    )
    assert info.status is not None
    assert info.status.summary == "ready"


async def test_print_sequence_label():
    fake, proto = await make()
    raster = bytes([0xFF]) * (12 * 5)
    await proto.print_raster(raster, 5, density=2, paper=PAPER_GAP)

    w = fake.writes
    assert w[0] == bytes([0x10, 0xFF, 0x10, 0x00, 0x02])  # density
    assert w[1] == bytes([0x10, 0xFF, 0x40])  # status
    assert w[2] == bytes([0x10, 0xFF, 0x84, 0x00])  # paper = gap
    assert w[3] == b"\x00" * 12  # wake up
    assert w[4] == bytes([0x10, 0xFF, 0xFE, 0x01])  # enable
    assert b"".join(w[5:-2]) == build_raster_header(96, 5) + raster
    assert w[-2] == bytes([0x1D, 0x0C])  # form feed
    assert w[-1] == bytes([0x10, 0xFF, 0xFE, 0x45])  # stop


async def test_print_continuous_feeds_and_sets_paper():
    fake, proto = await make()
    await proto.print_raster(bytes(12 * 2), 2, density=1, paper=PAPER_CONTINUOUS, feed_after=40)
    assert bytes([0x10, 0xFF, 0x84, 0x02]) in fake.writes
    assert bytes([0x1B, 0x4A, 40]) in fake.writes


async def test_chunking_respects_mtu():
    fake, proto = await make(chunk=50)
    await proto.print_raster(bytes(12 * 40), 40, density=1, paper=PAPER_GAP)
    raster_chunks = [w for w in fake.writes if len(w) > 12 and w[:3] != b"\x10\xff\xfe"]
    assert raster_chunks
    assert all(len(c) <= 50 for c in raster_chunks)


async def test_copies():
    fake, proto = await make()
    await proto.print_raster(bytes(12), 1, density=1, paper=PAPER_GAP, copies=3)
    assert fake.writes.count(bytes([0x1D, 0x0C])) == 3


@pytest.mark.parametrize("status", [0x04, 0x02, 0x40])
async def test_blocked_by_status(status):
    fake, proto = await make(status=status)
    with pytest.raises(PrinterNotReady):
        await proto.print_raster(bytes(12), 1, density=1, paper=PAPER_GAP)
    assert b"\x00" * 12 not in fake.writes  # nothing sent to the head


async def test_rejects_bad_raster():
    _, proto = await make()
    with pytest.raises(ValueError):
        await proto.print_raster(bytes(5), 1, density=1, paper=PAPER_GAP)
    with pytest.raises(ValueError):
        await proto.print_raster(b"", 0, density=1, paper=PAPER_GAP)


# --- GATT characteristic detection -------------------------------------


def svc(uuid, *chars):
    from types import SimpleNamespace

    return SimpleNamespace(
        uuid=uuid,
        characteristics=[SimpleNamespace(uuid=u, properties=p) for u, p in chars],
    )


def test_find_known_18f0_service():
    from custom_components.fichero.protocol import find_characteristics

    services = [
        svc("0000180a-0000-1000-8000-00805f9b34fb", ("2a29", ["read"])),
        svc(
            "000018f0-0000-1000-8000-00805f9b34fb",
            ("00002af1-0000-1000-8000-00805f9b34fb", ["write-without-response", "write"]),
            ("00002af0-0000-1000-8000-00805f9b34fb", ["notify"]),
        ),
    ]
    assert find_characteristics(services) == (
        "00002af1-0000-1000-8000-00805f9b34fb",
        "00002af0-0000-1000-8000-00805f9b34fb",
    )


def test_find_prefers_known_service_over_unknown():
    from custom_components.fichero.protocol import find_characteristics

    services = [
        svc("aaaa", ("w1", ["write"]), ("n1", ["notify"])),
        svc("0000ff00-0000-1000-8000-00805f9b34fb", ("ff02", ["write"]), ("ff01", ["notify"])),
    ]
    assert find_characteristics(services) == ("ff02", "ff01")


def test_find_single_characteristic_write_and_notify():
    from custom_components.fichero.protocol import find_characteristics

    services = [svc("e7810a71-73ae-499d-8c15-faa9aef0c3f2", ("bef8", ["write", "notify"]))]
    assert find_characteristics(services) == ("bef8", "bef8")


def test_find_returns_none_without_pair():
    from custom_components.fichero.protocol import find_characteristics

    assert find_characteristics([svc("aaaa", ("x", ["read"]))]) is None
    assert find_characteristics([]) is None


async def test_print_works_when_printer_never_acks_paper_type(monkeypatch):
    """Crafts&Co D11 does not answer the paper-type command."""
    from custom_components.fichero import protocol

    fake, proto = await make(silent_config=True)

    real_send = proto.send

    async def quick(data, wait=False, timeout=2.0):
        return await real_send(data, wait=wait, timeout=min(timeout, 0.05))

    monkeypatch.setattr(proto, "send", quick)
    await proto.print_raster(bytes(12), 1, density=1, paper=PAPER_GAP)
    assert bytes([0x10, 0xFF, 0x84, 0x00]) in fake.writes
    assert bytes([0x1D, 0x0C]) in fake.writes
    assert protocol.PrinterTimeout  # exported


def test_lujiang_models_use_their_own_start_stop():
    from custom_components.fichero.protocol import (
        ENABLE_AIYIN,
        ENABLE_LUJIANG,
        STOP_LUJIANG,
        PrinterProtocol,
        is_lujiang_model,
    )

    assert is_lujiang_model("D1_LJ20C_KS")
    assert not is_lujiang_model("D11s")
    assert not is_lujiang_model(None)

    proto = PrinterProtocol(client=None)  # type: ignore[arg-type]
    assert proto._enable_cmd == ENABLE_AIYIN
    proto.use_model("D1_LJ20C_KS")
    assert (proto._enable_cmd, proto._stop_cmd) == (ENABLE_LUJIANG, STOP_LUJIANG)


async def test_raster_uses_acknowledged_writes_and_falls_back():
    from custom_components.fichero.protocol import PrinterProtocol

    class Recorder(FakePrinter):
        def __init__(self, refuse_response: bool = False) -> None:
            super().__init__()
            self.responses: list[bool] = []
            self.refuse_response = refuse_response

        async def write_gatt_char(self, char, data, response=False):
            if response and self.refuse_response:
                raise RuntimeError("write with response not supported")
            self.responses.append(response)
            await super().write_gatt_char(char, data, response)

    ok = Recorder()
    await PrinterProtocol(ok, chunk_size=20).send_chunked(bytes(100))
    assert ok.responses == [True] * 5

    legacy = Recorder(refuse_response=True)
    await PrinterProtocol(legacy, chunk_size=20).send_chunked(bytes(100))
    assert legacy.responses == [False] * 5
