"""Microdrive (MDV) subsystem: sector-level .mdv image model. [S]

QL microdrive cartridges hold 255 sectors of 737 bytes (686 user + overhead)
per track; each cartridge has two tracks. This module models a sector-level
image (.mdv file = raw chain of sectors) and a functional drive that the
ZX8302 reads through 0x18022/0x18023. The drive runs while selected via the
pc_mctrl select chain [C: Minerva md/sedes.asm]. GAP/preamble bit-level
behaviour is [TBD] pending the conformance ROM tests; see docs/ql/mdv-format.md.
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
        """Return a memoryview over sector n of track (1-2).

        memoryview avoids copying 737 bytes on every single-byte read by
        the drive stream (Microdrive.read_track hits this hot path).
        """
        if not 1 <= track <= TRACKS:
            raise IndexError('track %d out of 1..%d' % (track, TRACKS))
        if not 0 <= n < SECTORS_PER_TRACK:
            raise IndexError('sector %d out of 0..%d' % (n, SECTORS_PER_TRACK - 1))
        off = ((track - 1) * SECTORS_PER_TRACK + n) * SECTOR_BYTES
        return memoryview(self.data)[off:off + SECTOR_BYTES]


class Microdrive:
    """One drive. control() receives the 0x18020 write; reads come from
    read_track(). The real drive is a serial bitstream: this functional
    model returns bytes from the current sector in order. [S]"""

    def __init__(self, cart=None, name='mdv1_'):
        self.cart = cart
        self.name = name
        self.motor = 0                  # 1 when this drive is selected
        self.chain = 0x00               # drive-select shift chain [C]
        self._last_sclk = 0
        self.erase = 0
        self.write = 0
        self.track = 1
        self.sector = 0
        self.byte_pos = 0

    def control(self, val):
        """0x18020 write (pc_mctrl) [C: Minerva inc/pc + md/sedes.asm].

        Bit layout [C inc/pc]: b3 erase, b2 write, b1 select clock
        (pc..sclk, clocks on the high->low transition), b0 select bit
        (pc..sel). Drives are daisy-chained: the ROM clocks the select
        bit along the chain, one position per clock, and a drive's
        MOTOR RUNS WHILE IT IS SELECTED [C md/sedes.asm + md/slave.asm:
        md_slavn selects the drive, md_desel's eight zero clocks turn
        everything off]. Bits 7-4 are unused by the select logic
        [C inc/pc pc_mctrl].
        """
        sclk = (val >> 1) & 1
        sel = val & 1
        if self._last_sclk and not sclk:
            # falling edge: shift the current select bit into the chain;
            # bit 0 of the chain is drive 1 (the first clocked position).
            self.chain = ((self.chain << 1) & 0xFF) | sel
        self._last_sclk = sclk
        self.erase = 1 if (val & 0x08) else 0
        self.write = 1 if (val & 0x04) else 0
        self.motor = self.chain & 1     # drive 1 selected -> running

    def read_track(self, track):
        """Next byte from the current sector's byte stream.

        `track` selects the ZX8302 register (1 -> 0x18022, 2 -> 0x18023);
        the drive head position itself is internal state, so the argument
        is accepted but does not re-seek. [S]
        """
        if self.cart is None or not self.motor:
            return 0xFF                          # idle line [S]
        # Index straight into the cartridge: avoids re-slicing the sector.
        off = ((self.track - 1) * SECTORS_PER_TRACK + self.sector) \
            * SECTOR_BYTES + self.byte_pos
        v = self.cart.data[off]
        self.byte_pos += 1
        if self.byte_pos >= SECTOR_BYTES:
            self.byte_pos = 0
            self.sector = (self.sector + 1) % SECTORS_PER_TRACK
        return v
