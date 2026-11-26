"""Microdrive (MDV) subsystem: sector-level .mdv image model. [S]

QL microdrive cartridges hold 255 sectors of 737 bytes (686 user + overhead)
per track; each cartridge has two tracks. This module models a sector-level
image (.mdv file = raw chain of sectors) and a functional drive that the
ZX8302 reads through 0x18022/0x18023. GAP/preamble bit-level behaviour is
[TBD] pending the conformance ROM tests; see docs/ql/mdv-format.md.
"""

SECTORS_PER_TRACK = 255        # [S] verify against format docs
SECTOR_BYTES = 737
TRACKS = 2
PREAMBLE = b'\xFF\xFF'          # GAP preamble bytes the ZX8302 syncs on [C]


class MicrodriveCartridge:
    def __init__(self, data=None):
        size = SECTOR_BYTES * SECTORS_PER_TRACK * TRACKS
        if data is None:
            self.data = bytearray(size)
        else:
            if len(data) != size:
                raise ValueError(
                    '.mdv image must be %d bytes, got %d' % (size, len(data)))
            self.data = bytearray(data)
        # [TBD] sector header/flag layout inside each 737-byte sector

    def sector(self, track, n):
        off = ((track - 1) * SECTORS_PER_TRACK + n) * SECTOR_BYTES
        return self.data[off:off + SECTOR_BYTES]


class Microdrive:
    """One drive. control() receives the 0x18020 write; reads come from
    read_track(). The real drive is a serial bitstream: this functional
    model returns bytes from the current sector in order. [S]"""

    def __init__(self, cart=None, name='mdv1_'):
        self.cart = cart
        self.name = name
        self.motor = 0
        self.gap = 0
        self.track = 1
        self.sector = 0
        self.byte_pos = 0

    def control(self, val):
        """0x18020 write. Bit layout is [S]: b6/b7 = motor, gap seek etc."""
        self.motor = 1 if (val & 0xC0) else 0
        self.gap = 1 if (val & 0x10) else 0     # GAP level sense [S]

    def read_track(self, track):
        if self.cart is None or not self.motor:
            return 0xFF                          # idle line [S]
        sec = self.cart.sector(self.track, self.sector)
        v = sec[self.byte_pos]
        self.byte_pos += 1
        if self.byte_pos >= SECTOR_BYTES:
            self.byte_pos = 0
            self.sector = (self.sector + 1) % SECTORS_PER_TRACK
        return v
