"""A fake GATT client that behaves like a D11s."""

import asyncio

REPLIES = {
    bytes([0x10, 0xFF, 0x20, 0xF0]): b"D11s",
    bytes([0x10, 0xFF, 0x20, 0xF1]): b"2.4.6",
    bytes([0x10, 0xFF, 0x20, 0xF2]): b"SN12345",
    bytes([0x10, 0xFF, 0x50, 0xF1]): bytes([0x00, 0x56]),
    bytes([0x10, 0xFF, 0xFE, 0x45]): b"\xaa",
}


class FakePrinter:
    """Records writes and answers like the real printer."""

    mtu_size = 247

    def __init__(self, status: int = 0x00, silent_config: bool = False) -> None:
        self.status = status
        self.silent_config = silent_config
        self.writes: list[bytes] = []
        self._callback = None
        self.disconnected = False

    async def start_notify(self, char, callback):
        self._callback = callback

    async def stop_notify(self, char):
        self._callback = None

    async def disconnect(self):
        self.disconnected = True

    async def write_gatt_char(self, char, data, response=False):
        data = bytes(data)
        self.writes.append(data)
        reply = self._reply(data)
        if reply is not None and self._callback:
            asyncio.get_running_loop().call_soon(self._callback, None, bytearray(reply))

    def _reply(self, data: bytes) -> bytes | None:
        if data in REPLIES:
            return REPLIES[data]
        if data == bytes([0x10, 0xFF, 0x40]):
            return bytes([self.status])
        if self.silent_config and data.startswith(bytes([0x10, 0xFF, 0x84])):
            return None
        if data.startswith(bytes([0x10, 0xFF, 0x10, 0x00])) or data.startswith(
            bytes([0x10, 0xFF, 0x84])
        ):
            return b"OK"
        return None
