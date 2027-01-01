# Copyright (c) 2026 Andrew Christison. MIT licence, see LICENSE.
"""SER1/SER2 host endpoints for the QL's RS232 ports. [S]

The ZX8302 serialises bytes written to $18022; the 8049 IPC receives the
other port's RXD line and delivers bytes to the CPU through IPCOM 6/7.
This module is the host side of that link: endpoints accept transmitted
bytes and stage received bytes for the IPC. It is intentionally tiny and
stdlib-only; baud timing lives in ZX8302.advance().
"""


class SerialEndpoint:
    """A byte sink/source with a small receive queue."""

    def __init__(self):
        self.tx_log = []
        self.rx = bytearray()
        self.open = False

    def write(self, value):
        self.tx_log.append(value & 0xFF)

    def feed(self, data):
        """Stage bytes for IPCOM 6/7 to deliver to the guest."""
        if isinstance(data, int):
            data = bytes([data & 0xFF])
        self.rx.extend(data)

    def read(self):
        if not self.rx:
            return 0
        return self.rx.pop(0)

    @property
    def rx_pending(self):
        return bool(self.rx)

    def reset(self):
        self.tx_log = []
        self.rx.clear()
        self.open = False


class LoopbackEndpoint(SerialEndpoint):
    """Transmitted bytes immediately become received bytes [S]."""

    def write(self, value):
        super().write(value)
        self.feed(value)


class FileEndpoint(SerialEndpoint):
    """Append transmitted bytes to a host file; feed() stages RX."""

    def __init__(self, path, mode='ab'):
        super().__init__()
        self.path = path
        self._file = open(path, mode)

    def write(self, value):
        super().write(value)
        self._file.write(bytes([value & 0xFF]))
        self._file.flush()

    def close(self):
        self._file.close()
