"""Microdrive (MDV) subsystem: sector-level .mdv image model. [C]

A .mdv image is a RAW byte stream with NO file header [C: sQLux
src/qlmdv.c mdv_next_sector, verified on a real archive dump]. The
standard image is 255 sectors x 686 bytes = 174,930 bytes; image order
is physical tape order, and the sector numbers stored in the headers
are SCATTERED (a format assigns numbers as the tape spins, so sector
n is not at image position n) [C: Minerva md/formt.asm shbeg..shend,
verified on dump]. sQLux reads any image up to 88,000 words as a short
tape (big-endian word stream, byte-compatible with 686-byte-sector
images) [C: sQLux mdv.c].

Per-sector layout (686 bytes) [C: Minerva md/write.asm preambles +
md/formt.asm header layout, verified on dump; cross-ref qlay.c]:

    0-11    header preamble: 10x 0x00, then FF FF sync
    12-25   sector header: 0xFF flag, sector number, 10-char medium
            name (space padded), 2 random bytes
    26-27   header checksum (LSB first)
    28-37   block write preamble: 10x 0x00
    38-39   FF FF sync
    40-41   block header record: file number, block number
    42-43   block-header checksum (LSB first)
    44-51   data preamble: 6x 0x00, then FF FF sync
    52-563  512 data bytes
    564-565 data checksum (LSB first)
    566-685 gap (0x5A filler in real dumps) [S]

Checksum law [C: md/write.asm wdcs macro + md/read.asm md_cksum]:
checksum = 0x0F0F + sum(bytes) (16-bit), stored on tape LSB FIRST.

Special file numbers [C: formt.asm st_*]: 0xF8 map, 0xFD free,
0xFE grot (bad map copy), 0xFF bad; 0x80 marks the alternate map
[S: qlay.c]. The ROM verifies the data checksum and block-header
checksum on read but NEVER the sector-header checksum (md_sectr
checks only that the flag byte is 0xFF) [C: md/read.asm].

Caveat [S, empirical on archive dumps]: some real images (written by
FS-level tools for trap-based emulators such as uQLx) carry a header
checksum of 0x0FFA + sum(header bytes 12-25) and rewritten file sectors
keep FORMAT-TIME block-header checksums (e.g. 0x100C for the st_free
FD/00 record) while bytes 40-41 hold the new file/block. Such images
fail the ROM's checksum law; bitstream readers treat them as
unreadable or fix them up. See docs/ql/mdv-format.md.
"""

SECTOR_BYTES = 686              # [C] 686-byte sectors on tape
SECTORS = 255                   # [C] 255 sectors, single loop of tape
IMAGE_BYTES = SECTOR_BYTES * SECTORS   # 174,930 [C]
MAX_WORDS = 88000                # [C: sQLux mdv.c] short-tape limit
                                # 88,000 words = 176,000 bytes

# Sector byte offsets [C: md/write.asm, md/formt.asm, qlay.c]
HDR_PREAMBLE = 0        # 10 x 0x00
HDR_SYNC = 10           # FF FF
HEADER = 12             # 14-byte sector header
H_FLAG = 12             # always 0xFF
H_SECTOR = 13           # sector number (scattered) [C]
H_NAME = 14             # 10-char medium name, space padded [C]
H_RANDOM = 24           # 2 random bytes [C: formt.asm]
HDR_CK = 26             # header checksum, LSB first
BLK_PREAMBLE = 28       # 10 x 0x00
BLK_SYNC = 38           # FF FF
BLK_HEADER = 40         # file number, block number [C: serve.asm]
BLK_CK = 42             # block-header checksum, LSB first
DAT_PREAMBLE = 44       # 6 x 0x00
DAT_SYNC = 50           # FF FF [C: write.asm wr_rec "preamble of 6+2"]
DATA = 52                # 512 data bytes
DAT_CK = 564             # data checksum, LSB first
GAP = 566                # 120-byte inter-sector gap [S]

CK_SEED = 0x0F0F         # [C: md/read.asm md_cksum, write.asm wdcs]
HDR_TOOL_CK_SEED = 0x0FFA  # [S] FS-tool images only, see module docstring


def checksum(data, seed=CK_SEED):
    """QL tape checksum: seed + sum(bytes), 16-bit [C]."""
    return (seed + sum(data)) & 0xFFFF


def build_sector(number=0, name='mdv1_', data=b'', file_no=0xFD,
                 block=0x00, random_id=b'\x12\x34'):
    """Build one fully valid 686-byte sector (tape order position)
    [C: layout + checksum laws above]. Used by tests, mdvtool and the
    synthetic-image builders; also documents the format in code."""
    data = bytes(data)[:512].ljust(512, b'\x00')
    sec = bytearray(SECTOR_BYTES)
    sec[10] = sec[11] = 0xFF                    # header sync
    sec[H_FLAG] = 0xFF
    sec[H_SECTOR] = number
    sec[H_NAME:H_NAME + 10] = name.encode('ascii')[:10].ljust(10)
    sec[H_RANDOM:H_RANDOM + 2] = bytes(random_id)[:2]
    store_le16(sec, HDR_CK, checksum(sec[HEADER:HDR_CK]))
    sec[38] = sec[39] = 0xFF                   # block sync
    sec[BLK_HEADER] = file_no
    sec[BLK_HEADER + 1] = block
    store_le16(sec, BLK_CK, checksum(sec[BLK_HEADER:BLK_CK]))
    sec[50] = sec[51] = 0xFF                   # data sync
    sec[DATA:DATA + 512] = data
    store_le16(sec, DAT_CK, checksum(sec[DATA:DAT_CK]))
    sec[GAP:SECTOR_BYTES] = b'\x5A' * (SECTOR_BYTES - GAP)   # [S]
    return bytes(sec)


def read_le16(data, off):
    """Read a little-endian (LSB-first) 16-bit tape word [C]."""
    return data[off] | (data[off + 1] << 8)


def store_le16(data, off, value):
    data[off] = value & 0xFF
    data[off + 1] = (value >> 8) & 0xFF


class MicrodriveCartridge:
    """One 255-sector cartridge. Image order is physical tape order
    (sector headers hold scattered numbers; use sector_at() to find a
    numbered sector) [C]."""

    def __init__(self, data=None):
        if data is None:
            self.data = bytearray(IMAGE_BYTES)
        else:
            data = bytes(data)
            if len(data) > MAX_WORDS * 2:
                raise ValueError('.mdv image too large: %d bytes'
                                 % len(data))
            if len(data) != IMAGE_BYTES:
                raise ValueError(
                    '.mdv image must be %d bytes, got %d'
                    % (IMAGE_BYTES, len(data)))
            self.data = bytearray(data)

    # -- sector access ------------------------------------------------

    def raw_sector(self, n):
        """memoryview of image position n (tape order)."""
        if not 0 <= n < SECTORS:
            raise IndexError('sector %d out of 0..%d'
                             % (n, SECTORS - 1))
        off = n * SECTOR_BYTES
        return memoryview(self.data)[off:off + SECTOR_BYTES]

    def sector(self, track, n):
        """Compatibility shim for the old two-track API: the .mdv
        image is a single tape loop [C], so `track` is ignored except
        for the 1..2 range the ZX8302 register model uses."""
        if not 1 <= track <= 2:
            raise IndexError('track %d out of 1..2' % track)
        return self.raw_sector(n)

    def sector_number(self, n):
        """Number stored in image position n's header [C]."""
        return self.raw_sector(n)[H_SECTOR]

    def medium_name(self, n):
        """10-char medium name of image position n's header [C]."""
        return bytes(self.raw_sector(n)[H_NAME:H_NAME + 10]).decode(
            'ascii', 'replace').rstrip(' ')

    def sector_at(self, number):
        """Image index whose header names sector `number`, or None.
        Sector numbers are scattered, so this scans the tape [C]."""
        for n in range(SECTORS):
            if self.raw_sector(n)[H_SECTOR] == number:
                return n
        return None

    def data_block(self, n):
        """The 512 data bytes of image position n."""
        mv = self.raw_sector(n)
        return bytes(mv[DATA:DATA + 512])

    def data_ck_ok(self, n):
        """True if position n's data checksum matches the ROM's law
        0x0F0F + sum(data) [C: md/read.asm]."""
        mv = self.raw_sector(n)
        want = checksum(mv[DATA:DAT_CK])
        return read_le16(self.data, n * SECTOR_BYTES + DAT_CK) == want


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
        the tape is a single loop [C], so the argument is accepted but
        does not re-seek. [S]
        """
        if self.cart is None or not self.motor:
            return 0xFF                          # idle line [S]
        # Index straight into the cartridge: avoids re-slicing the sector.
        off = self.sector * SECTOR_BYTES + self.byte_pos
        v = self.cart.data[off]
        self.byte_pos += 1
        if self.byte_pos >= SECTOR_BYTES:
            self.byte_pos = 0
            self.sector = (self.sector + 1) % SECTORS
        return v
