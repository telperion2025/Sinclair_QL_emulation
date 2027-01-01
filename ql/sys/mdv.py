# Copyright (c) 2026 Andrew Christison. MIT licence, see LICENSE.
"""Microdrive (MDV) subsystem: sector-level .mdv image model + the
functional byte-pair tape/drive model the ZX8302 reads. [C]

A .mdv image is a RAW byte stream with NO file header [C: sQLux
src/qlay.c, verified on a real archive dump]. The standard image is
255 sectors x 686 bytes = 174,930 bytes; short tapes (any whole number
of 686-byte sectors up to 255) are also accepted, per the sQLux
short-tape law [C: sQLux mdv.c reads any image <= 88,000 words]. Image
order is physical tape order; sector numbers in headers are SCATTERED.

Drive model [C: MAME src/devices/imagedev/microdrv.cpp +
src/mame/sinclair/zx8302.cpp, cross-verified against Minerva md/*]:

The physical tape is two tracks read by two heads; the 686-byte sector
stream is split into BYTE PAIRS (left/right track = even/odd bytes of
the image stream). One pair passes the heads every 80us (600 cycles at
7.5MHz, 40us per byte [C: Minerva md/read.asm preamble + MAME 100kHz
per track]); in this emulator the pair clock is scaled by
CORE_TIMING_FACTOR while the core lacks internal-cycle timing [S]. The ZX8302 delivers bytes to the CPU only after a sync
hunt: writing pc_mctrl with the select-clock bit (b1) set ARMS the hunt;
the consumed preamble is discarded and delivery starts with the byte
pair AFTER an 0xFF/0xFF pair [C: MAME zx8302 MDV_SYNC_SEARCH on FF FF,
matching Minerva's 10x00+FFFF / 6+2 preambles]. Track register 1
(0x18022) reads the left byte, track register 2 (0x18023) the right
byte; reading register 2 clears RX-full [C: MAME mdv_track_r].

The tape timeline per image sector is 378 pairs [C: MAME]:
  pairs 0-13   : image bytes 0-27   (preamble, FF FF sync, 14-byte
                sector header, checksum)
  pairs 14-48  : 35-pair erased inter-record gap (2.8ms)
  pairs 49-317 : image bytes 28-565 (block preamble, FF FF, 2-byte
                block header + checksum, data preamble, 512 data,
                checksum)
  pairs 318-377: 60-pair erased sector gap (4.8ms)  [the image bytes
                566-685 filler map onto this erased region]
Erased pairs drive the GAP level (status b3) high; a rising gap level
raises the gap interrupt when its mask is enabled, and the interrupt
REGENERATES at interrupt-acknowledge time while the level stays high
[C: MAME gap_w + irq_acknowledge_w "Minerva relies on this"]. A blank
sector (no FF FF at image bytes 10-11) is fully erased; a sector with
a header but no block sync (bytes 38-39) is header-only [C: MAME
tape_from_image].

Per-sector layout (686 bytes) [C: Minerva md/write.asm preambles +
md/formt.asm; see docs/ql/mdv-format.md for the full table].

Checksum law [C: md/write.asm wdcs + md/read.asm]: checksum =
0x0F0F + sum(bytes) (16-bit), stored LSB first. The ROM verifies the
sector-header checksum inside `rblock`, then md_sectr checks the flag
byte 0xFF; data and block-header checksums are verified the same way
[C: md/read.asm rblock/rvcomm].

FS-tool image caveat [S, empirical]: some archive images carry a
0x0FFA header-checksum law and format-time block-header checksums on
rewritten sectors; those fail the ROM's read law (see docs).

Special file numbers [C formt.asm]: 0xF8 map, 0x80 alternate map
[S qlay.c], 0xFD free, 0xFE grot, 0xFF bad.
"""

SECTOR_BYTES = 686              # [C] 686-byte sectors on tape
SECTORS = 255                   # [C] full-tape sector count
IMAGE_BYTES = SECTOR_BYTES * SECTORS   # 174,930 [C]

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
GAP = 566                # 120-byte inter-sector filler [S]

CK_SEED = 0x0F0F         # [C: md/read.asm md_cksum, write.asm wdcs]
HDR_TOOL_CK_SEED = 0x0FFA  # [S] FS-tool images only, see module docstring

# Special file numbers [C: formt.asm st_*]
ST_MAP = 0xF8
ST_FREE = 0xFD
ST_GROT = 0xFE
ST_BAD = 0xFF

# Byte-pair tape timeline [C: MAME microdrv.cpp]
PAIR_CYCLES_REAL = 600        # [C] 80us per pair at 7.5MHz (40us/byte)
# The m68k core charges bus slots only and does not yet model
# per-instruction internal cycles (design-spec S6 accuracy pass), so a
# ROM timing loop consumes roughly a quarter of its real cycle budget:
# the MDV poll loop measures 7 emulated cycles per iteration against
# ~22 on a real 68008 [S: measured on the Minerva read_byt poll].
# The Minerva md driver is phase-locked to the tape clock, so until
# the core timing pass the tape clock is scaled by the same factor:
# the ROM's poll loops then see the same number of pair-times as on
# hardware (256-iteration first-byte budget ~= 1ms covers ~12 pairs,
# as designed [C: read.asm "wait for up to 1 ms"]).
# The core counts 4-clock bus slots (one per byte access), pinned in
# ql/sys/contention.py as SLOT_CYCLES (spec S6, 2026-12-05), so the tape
# clock in core units is the real 600 clocks per pair divided by 4.
CORE_TIMING_FACTOR = 4       # = SLOT_CYCLES [C: 68008 bus cycle = 4 clocks]
PAIR_CYCLES = PAIR_CYCLES_REAL // CORE_TIMING_FACTOR   # 150
PAIRS_HEADER = 14             # image bytes 0-27
PAIRS_REC_GAP = 35            # erased gap between header and block (2.8ms)
PAIRS_BLOCK = 269             # image bytes 28-565
PAIRS_SECTOR_GAP = 60         # erased sector gap (4.8ms)
PAIRS_PER_SECTOR = PAIRS_HEADER + PAIRS_REC_GAP + PAIRS_BLOCK \
    + PAIRS_SECTOR_GAP        # 378


def checksum(data, seed=CK_SEED):
    """QL tape checksum: seed + sum(bytes), 16-bit [C]."""
    return (seed + sum(data)) & 0xFFFF


def read_le16(data, off):
    """Read a little-endian (LSB-first) 16-bit tape word [C]."""
    return data[off] | (data[off + 1] << 8)


def store_le16(data, off, value):
    data[off] = value & 0xFF
    data[off + 1] = (value >> 8) & 0xFF


def repair_image(data):
    """Normalise a raw archive dump into a ROM-readable image [S:
    docs/ql/mdv-format.md FS-tool caveat, verified on ABA245.mdv]:

    1. Sectors with no header sync (blank tail left by FS-level tools,
       which a real FORMAT never leaves - every sector on a formatted
       cartridge has a header) are formatted as free sectors (st_free
       block, valid checksums), assigned the unused sector numbers so
       the scattered-number map stays consistent. Without this the
       tape model presents one long erased gap (up to 40 x 378 pairs)
       that the ROM's sector search cannot cross within its timeout.
    2. Sector-header, block-header and data checksums of all
       structured sectors are rewritten to the ROM law (seed 0x0F0F,
       LSB first) [C: md/read.asm rblock]. FS-tool images use a 0x0FFA
       header seed and keep format-time block-header checksums on
       rewritten sectors; both fail the ROM's bitstream read.

    Returns (bytes, n_sectors_touched). Idempotent on images that
    already obey the ROM law."""
    data = bytearray(data)
    n = len(data) // SECTOR_BYTES
    used = set()
    blanks = []
    name = 'mdv1_'
    random_id = b'\x12\x34'
    for p in range(n):
        off = p * SECTOR_BYTES
        if data[off + HDR_SYNC] == 0xFF and data[off + HDR_SYNC + 1] == 0xFF:
            used.add(data[off + H_SECTOR])
            if p == 0 or name == 'mdv1_':
                name = bytes(data[off + H_NAME:off + H_NAME + 10]).decode(
                    'ascii', 'replace').rstrip(' ') or name
                random_id = bytes(data[off + H_RANDOM:off + H_RANDOM + 2])
        else:
            blanks.append(p)
    fixed = 0
    if blanks:
        missing = [s for s in range(256) if s not in used]
        for p in blanks:
            secno = missing[fixed % len(missing)] if missing else 0
            # the serve's medium check compares name AND the 2 random
            # bytes [C: md/serve.asm chk_med], so blank sectors must
            # carry the medium's own name+random id
            data[p * SECTOR_BYTES:(p + 1) * SECTOR_BYTES] = build_sector(
                number=secno, name=name, file_no=ST_FREE, block=0,
                data=b'\xAA' * 512, random_id=random_id)
            fixed += 1
    for p in range(n):
        off = p * SECTOR_BYTES
        if data[off + HDR_SYNC] != 0xFF or data[off + HDR_SYNC + 1] != 0xFF:
            continue                      # still unformatted: fully erased
        # md_sectr reads the 14-byte header through rblock, which verifies
        # its checksum before the 0xFF flag is even inspected [C].
        store_le16(data, off + HDR_CK,
                   checksum(data[off + HEADER:off + HDR_CK]))
        if data[off + BLK_SYNC] == 0xFF and data[off + BLK_SYNC + 1] == 0xFF:
            store_le16(data, off + BLK_CK,
                       checksum(data[off + BLK_HEADER:off + BLK_CK]))
            store_le16(data, off + DAT_CK,
                       checksum(data[off + DATA:off + DAT_CK]))
            fixed += 1
    return bytes(data), fixed


def build_sector(number=0, name='mdv1_', data=b'', file_no=ST_FREE,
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


class MicrodriveCartridge:
    """A tape image: 1..255 sectors x 686 bytes, tape order. Standard
    images are 255 sectors (174,930 bytes); short tapes of any whole
    sector count are accepted [C: sQLux short-tape law]."""

    def __init__(self, data=None, sectors=SECTORS):
        if data is None:
            self.n_sectors = sectors
            self.data = bytearray(sectors * SECTOR_BYTES)
        else:
            data = bytes(data)
            if not len(data) % SECTOR_BYTES == 0 \
                    or not SECTOR_BYTES <= len(data) <= IMAGE_BYTES:
                raise ValueError(
                    '.mdv image must be n x %d bytes (n=1..%d, full tape '
                    'is %d), got %d'
                    % (SECTOR_BYTES, SECTORS, IMAGE_BYTES, len(data)))
            self.n_sectors = len(data) // SECTOR_BYTES
            self.data = bytearray(data)

    # -- sector access ------------------------------------------------

    def raw_sector(self, n):
        """memoryview of image position n (tape order)."""
        if not 0 <= n < self.n_sectors:
            raise IndexError('sector %d out of 0..%d'
                             % (n, self.n_sectors - 1))
        off = n * SECTOR_BYTES
        return memoryview(self.data)[off:off + SECTOR_BYTES]

    def sector(self, track, n):
        """Compatibility shim for the old two-track API: the .mdv image
        is a single tape loop [C], so `track` is accepted for the ZX8302
        register model but ignored."""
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
        for n in range(self.n_sectors):
            if self.raw_sector(n)[H_SECTOR] == number:
                return n
        return None

    def data_block(self, n):
        """The 512 data bytes of image position n."""
        mv = self.raw_sector(n)
        return bytes(mv[DATA:DATA + 512])

    def hdr_ck_ok(self, n):
        """True if position n's sector-header checksum matches the ROM's
        law 0x0F0F + sum(header) [C: md/read.asm rblock]. Unformatted
        sectors have no header and are reported invalid."""
        mv = self.raw_sector(n)
        if mv[H_FLAG] != 0xFF:
            return False
        want = checksum(mv[HEADER:HDR_CK])
        return read_le16(self.data, n * SECTOR_BYTES + HDR_CK) == want

    def data_ck_ok(self, n):
        """True if position n's data checksum matches the ROM's law
        0x0F0F + sum(data) [C: md/read.asm]."""
        mv = self.raw_sector(n)
        want = checksum(mv[DATA:DAT_CK])
        return read_le16(self.data, n * SECTOR_BYTES + DAT_CK) == want

    def blk_ck_ok(self, n):
        """True if position n's block-header checksum matches the ROM's
        law 0x0F0F + file + block [C: md/read.asm]."""
        mv = self.raw_sector(n)
        want = checksum(mv[BLK_HEADER:BLK_CK])
        return read_le16(self.data, n * SECTOR_BYTES + BLK_CK) == want


# QDOS filesystem structures on an MDV medium [C: Minerva inc/md,
# dd/mdvop.asm, dd/mdvbu.asm, md/formt.asm]:
#   - the medium map is 512 bytes of WORDS indexed by sector number:
#     word[s] = (file_no << 8) | block_no; free = (ST_FREE, 0),
#     the map sector itself is (ST_MAP, 0)
#   - file 0 is the DIRECTORY: a chain of 512-byte blocks whose byte
#     stream is a sequence of 64-byte entries (entry 0 = the
#     directory's own header, length = total directory size; entry k
#     = the header of file k) [C: dd/mdvop.asm read_dir/setentry:
#     file number = directory position / 64]
#   - a file's block 0 starts with its own 64-byte header
#   - directory entry layout [C: inc/md]: md_delen long = file length
#     in BYTES, md_deacs byte, md_detyp byte, md_deinf 2 longs,
#     md_denam = word length + up to 36 name chars, md_deupd long,
#     2 words unit/version, md_debkd long (= 64 bytes)
DIR_ENTRY = 64
DIR_NAME_OFF = 14                 # length-prefixed name inside an entry
MAP_DIR_SLOT = 255                # format writes the dir sector tuck here


def _dir_entry(length, name='', access=0, typ=0):
    e = bytearray(DIR_ENTRY)
    e[0:4] = length.to_bytes(4, 'big')          # md_delen [C]
    e[4] = access                                # md_deacs
    e[5] = typ                                   # md_detyp
    nb = name.encode('ascii')[:36]
    # md_denam length word is BIG-endian like every QDOS string
    # (ut_cstr compares it word-wise; a byte-swapped word never
    # matches, caught via ROM-level probe on io_fopen/dd_mdvop)
    e[DIR_NAME_OFF:DIR_NAME_OFF + 2] = len(nb).to_bytes(2, 'big')
    e[DIR_NAME_OFF + 2:DIR_NAME_OFF + 2 + len(nb)] = nb
    return bytes(e)


def build_qdos_image(name='testmdv', files=(('prog', b''),),
                     n_sectors=12, random_id=b'\x12\x34'):
    """Build a small, fully valid QDOS filesystem image (short tape:
    n_sectors x 686 bytes) readable by the ROM through the real
    bitstream path. Sector 0 = map, sector 1 = directory block 0
    (file 0), sectors 2+ = one block per file (each file <= 448 bytes
    of content so it fits one block behind its 64-byte header).
    [C: structures per Minerva inc/md + dd/mdvop.asm + formt.asm]"""
    if len(name) > 10:
        raise ValueError('medium name too long')
    # map: sector 0 = map itself, 1 = directory, 2+ = files [C formt].
    # Sectors beyond the medium's capacity are st_bad, NEVER st_free:
    # a real FORMAT marks every unseen sector $ff ("make bad sector ff,
    # dodgy fe, good fd" [C md/formt.asm chk_bad]). Marking them free
    # made the ROM's new_sect (dd/mdvbu.asm look_top/loop_fd scans down
    # from map entry 254) allocate a phantom sector beyond the tape, so
    # SAVE pended a data-block write the gap server could never service
    # and the map fail counter ran to err_fe ("bad or changed medium").
    map_w = [(ST_BAD, 0)] * 256
    map_w[0] = (ST_MAP, 0)
    map_w[1] = (0, 0)
    for s in range(2 + len(files), n_sectors):
        map_w[s] = (ST_FREE, 0)
    sectors = {}
    # directory data: entry 0 = directory itself, then one entry per
    # file; file numbers are 1..n (entry index = file number) [C]
    entries = [_dir_entry(DIR_ENTRY * (1 + len(files)))]
    for i, (fname, content) in enumerate(files):
        if len(content) > 512 - DIR_ENTRY:
            raise ValueError('file %r too long for one block' % fname)
        fno = i + 1
        sno = 2 + i
        map_w[sno] = (fno, 0)
        entries.append(_dir_entry(DIR_ENTRY + len(content), fname))
        sectors[sno] = (fno, 0, _dir_entry(DIR_ENTRY + len(content),
                                          fname) + content)
    sectors[1] = (0, 0, b''.join(entries).ljust(512, b'\x00'))
    sectors[0] = (ST_MAP, 0, b''.join(
        bytes(w) for w in map_w)[:512])
    if n_sectors < len(sectors):
        raise ValueError('n_sectors too small')
    img = bytearray()
    for pos in range(n_sectors):
        if pos in sectors:
            fno, blk, data = sectors[pos]
        else:
            fno, blk, data = ST_FREE, 0, b'\xAA' * 512   # format filler
        img += build_sector(number=pos, name=name, data=data,
                            file_no=fno, block=blk,
                            random_id=random_id)
    return bytes(img)


def build_blank_image(n_sectors=255):
    """A factory-blank cartridge image: n_sectors x 686 bytes with no
    header sync anywhere, which the tape model presents as one fully
    erased loop [C: _tape_from_image] - the state a real unformatted
    cartridge is in. Attach with repair=False so repair_image does not
    format the tail."""
    return b'\x00' * (n_sectors * SECTOR_BYTES)


def _tape_from_image(cart):
    """Build the byte-pair tape timeline (left/right track bytes plus
    erased flags) from a cartridge image [C: MAME microdrv.cpp
    tape_from_image]. Returns (left, right, erased) bytearrays of
    n_sectors * PAIRS_PER_SECTOR pairs."""
    n = cart.n_sectors
    total = n * PAIRS_PER_SECTOR
    left = bytearray(total)
    right = bytearray(total)
    erased = bytearray(b'\x01') * total          # blank tape = all erased
    for s in range(n):
        mv = cart.raw_sector(s)
        base = s * PAIRS_PER_SECTOR
        # Unformatted sector (no FF FF header sync): stays fully erased
        if mv[10] != 0xFF or mv[11] != 0xFF:
            continue
        pos = base
        for i in range(PAIRS_HEADER):            # image bytes 0-27
            left[pos] = mv[2 * i]
            right[pos] = mv[2 * i + 1]
            erased[pos] = 0
            pos += 1
        pos += PAIRS_REC_GAP                    # erased inter-record gap
        # Header-only sector (no FF FF block sync at bytes 38-39)
        if mv[38] != 0xFF or mv[39] != 0xFF:
            continue
        for i in range(PAIRS_BLOCK):            # image bytes 28-565
            left[pos] = mv[28 + 2 * i]
            right[pos] = mv[28 + 2 * i + 1]
            erased[pos] = 0
            pos += 1
        # remaining PAIRS_SECTOR_GAP pairs stay erased
    return left, right, erased


class Microdrive:
    """One drive, modelled at byte-pair level [C: MAME microdrv.cpp +
    zx8302.cpp; see module docstring for the full law].

    control() receives the 0x18020 write; read_track(1/2) read the
    0x18022/0x18023 track registers; sync() advances the tape against
    the CPU cycle count (via cycles_fn, wired by QLMachine); gap_level
    feeds status b3; on_gap fires on gap rising edges.
    """

    def __init__(self, cart=None, name='mdv1_', pair_cycles=PAIR_CYCLES,
                 bit_accurate=False, splice=None):
        self.cart = cart
        self.name = name
        self.pair_cycles = pair_cycles
        self.bit_accurate = bit_accurate
        # Physical splice of the tape loop: pair range [a, b) that no
        # write can ever cover (stays erased forever) [C: real cartridges
        # have one; md/formt.asm fails a format whose map has no bad
        # sector, i.e. without a seen splice]. Applied in _build_tape.
        self.splice = tuple(splice) if splice is not None else None
        self.motor = 0                  # 1 when this drive is selected
        self.chain = 0x00               # drive-select shift chain [C]
        self._last_sclk = 0
        self.erase = 0
        self.write = 0
        self.tx_pairs = []              # byte pairs from the ZX8302 TX buffer
        self._drain = False             # flush queued pairs before write-off
        self._tx_partial = False        # odd trailing byte in the TX buffer
        self.dirty = False              # image changed by a write pulse [C]
        self.on_write = None            # callback when a pair is consumed
        # tape model state
        self.pair_pos = 0
        self._phase = 0
        self._last_cycles = 0
        self.cycles_fn = None           # set by QLMachine: () -> cpu cycles
        self.on_gap = None              # set by ZX8302 wiring: rising edge
        self.on_bits = None             # bit-accurate track callbacks [C]
        self._bit_index = 0             # next bit (MSB first) of the pair
        self._bit_pair = (0x00, 0x00)   # pair currently under the heads
        self.gap_level = 1              # gap line idles high [C inc/pc]
        self._armed = False             # MDSELCK sync hunt armed [C MAME]
        self._synced = False
        self._latch = [0x00, 0x00]      # last delivered pair
        self.rxrd = False               # RX buffer full (status b2)
        self._write_anchor = PAIRS_HEADER + PAIRS_REC_GAP   # next write-on target
        self._build_tape()

    def set_splice(self, a, b):
        """Mark tape pairs [a, b) as the permanent splice (always erased;
        writes landing there are discarded, like the real gap)."""
        total = (self.cart.n_sectors if self.cart is not None else SECTORS) \
            * PAIRS_PER_SECTOR
        a %= total
        b = min(b, total)
        self.splice = (a, b) if b > a else (a, total) if a else None
        if self.splice is not None:
            s, e = self.splice
            for i in range(s, e):
                self.tape_erased[i] = 1

    def _in_splice(self, i):
        return self.splice is not None and self.splice[0] <= i < self.splice[1]

    def _build_tape(self):
        if self.cart is None:
            n = SECTORS
            total = n * PAIRS_PER_SECTOR
            self.tape_left = bytearray(total)
            self.tape_right = bytearray(total)
            self.tape_erased = bytearray(b'\x01') * total
        else:
            (self.tape_left, self.tape_right,
             self.tape_erased) = _tape_from_image(self.cart)
        if self.splice is not None:
            s, e = self.splice
            for i in range(s, min(e, len(self.tape_erased))):
                self.tape_erased[i] = 1

    def insert(self, cart):
        """Swap the cartridge and rebuild the tape timeline."""
        self.cart = cart
        self._build_tape()
        self.pair_pos = 0
        self._phase = 0
        self._armed = False
        self._synced = False
        self.rxrd = False
        self.tx_pairs = []
        self.dirty = False
        self._write_anchor = PAIRS_HEADER + PAIRS_REC_GAP

    # ------------------------------------------------------------- time
    def sync(self):
        """Advance the tape to the current CPU cycle count [C: pair
        every 80us while the motor runs]. Safe to call any number of
        times; without cycles_fn (unit tests) use advance()."""
        if self.cycles_fn is None:
            return
        self.advance(self.cycles_fn() - self._last_cycles)

    def advance(self, cycles):
        """Advance the tape by `cycles` CPU cycles (test/infra hook)."""
        if self.motor and self.cart is not None and cycles > 0:
            self._phase += cycles
            if self.bit_accurate:
                # Two tracks shift one bit per 100 kHz tick; eight ticks
                # deliver one byte pair [C: MAME microdrv.cpp bit_timer].
                bit_cycles = self.pair_cycles / 8.0
                while self._phase >= bit_cycles:
                    self._phase -= bit_cycles
                    self._step_bit()
            else:
                while self._phase >= self.pair_cycles:
                    self._phase -= self.pair_cycles
                    self._step_pair()
        self._last_cycles += max(cycles, 0)

    def _step_bit(self):
        """One 100 kHz bit tick on both tracks [C: MAME bit_timer]."""
        i = self.pair_pos
        shift = 7 - self._bit_index
        off = self._image_offset(i)
        if self.write:
            if self._bit_index == 0:
                self._bit_pair = (self.tx_pairs.pop(0)
                                  if self.tx_pairs else (0x00, 0x00))
            lbit = (self._bit_pair[0] >> shift) & 1
            rbit = (self._bit_pair[1] >> shift) & 1
            self.tape_erased[i] = 0
            if off is not None:
                self.cart.data[off] = (self.cart.data[off]
                                       & ~(1 << shift)) | (lbit << shift)
                self.cart.data[off + 1] = (self.cart.data[off + 1]
                                           & ~(1 << shift)) | (rbit << shift)
            self.dirty = True
        elif self.erase:
            lbit = rbit = 0
            self.tape_erased[i] = 1
            self.gap_level = 1
            if off is not None:
                self.cart.data[off] &= ~(1 << shift)
                self.cart.data[off + 1] &= ~(1 << shift)
            self.dirty = True
        else:
            erased = self.tape_erased[i]
            self.gap_level = erased
            lbit = (self.tape_left[i] >> shift) & 1
            rbit = (self.tape_right[i] >> shift) & 1
            if self.on_bits is not None:
                self.on_bits(erased, lbit, rbit)

        self._bit_index += 1
        if self._bit_index >= 8:
            self._bit_index = 0
            if self.write:
                # `_image_offset` may be None in an erased gap; the tape
                # timeline still needs the new pair for readback.
                self.tape_left[i] = self._bit_pair[0]
                self.tape_right[i] = self._bit_pair[1]
                if self.on_write is not None:
                    self.on_write()
            self.pair_pos = (self.pair_pos + 1) % len(self.tape_erased)

    def _image_offset(self, pair_index):
        """Map a tape pair index to its image byte offset, or None for
        the erased inter-record/sector gaps [C: MAME tape_to_image]."""
        if self.cart is None:
            return None
        sec, pos = divmod(pair_index, PAIRS_PER_SECTOR)
        off = sec * SECTOR_BYTES
        if pos < PAIRS_HEADER:
            return off + 2 * pos
        if PAIRS_HEADER + PAIRS_REC_GAP <= pos < \
                PAIRS_HEADER + PAIRS_REC_GAP + PAIRS_BLOCK:
            return off + 28 + 2 * (pos - PAIRS_HEADER - PAIRS_REC_GAP)
        return None                      # erased gap: no image bytes [C]

    def write_pair(self, left, right):
        """Queue a byte pair from the ZX8302 transmit buffer [C: MAME
        microdrv.cpp bit_timer: every 8 bits the drive takes a pair]."""
        if len(self.tx_pairs) < 8:        # two-byte hardware buffer [C]
            self.tx_pairs.append((left & 0xFF, right & 0xFF))
            return True
        return False

    def _step_pair(self):
        i = self.pair_pos
        if self.write:
            # Write head: erase head is physically ahead of it, so a
            # written pair is always on erased media [C: MAME bit_timer
            # "technically erase + write"]. The CPU's two-byte TX buffer
            # feeds one pair per 80us.
            left, right = self.tx_pairs.pop(0) if self.tx_pairs else (0, 0)
            if self._in_splice(i):
                # Splice of the tape loop: nothing can be written here
                # [C: real cartridges], the pair is consumed and the
                # media stays erased.
                self.tape_erased[i] = 1
                if self._drain and not self.tx_pairs:
                    self.write = 0
                    self._drain = False
                if self.on_write is not None:
                    self.on_write()
                self.pair_pos = (self.pair_pos + 1) % len(self.tape_erased)
                return
            in_sec = i % PAIRS_PER_SECTOR
            if PAIRS_HEADER <= in_sec < PAIRS_HEADER + PAIRS_REC_GAP:
                # Stray pair written while the head was still in the
                # inter-record gap (phase slop before the write-on snap):
                # consume it but leave the gap erased, or the gap-ended
                # edge the ROM's md_endgp waits for would move early.
                if self.on_write is not None:
                    self.on_write()
                self.pair_pos = (self.pair_pos + 1) % len(self.tape_erased)
                return
            self.tape_left[i] = left
            self.tape_right[i] = right
            self.tape_erased[i] = 0
            off = self._image_offset(i)
            if off is not None:
                self.cart.data[off] = left
                self.cart.data[off + 1] = right
            self.dirty = True
            if self._drain and not self.tx_pairs:
                # buffer fully flushed after MDRDW drop: write head off
                self.write = 0
                self._drain = False
            if self.on_write is not None:
                self.on_write()           # TX buffer drained -> TX IRQ [C]
        elif self.erase:
            # Erase-only pulse: gap line high, track bytes zero [C MAME]
            self.tape_left[i] = 0
            self.tape_right[i] = 0
            self.tape_erased[i] = 1
            off = self._image_offset(i)
            if off is not None:
                self.cart.data[off] = 0
                self.cart.data[off + 1] = 0
            self.dirty = True
        else:
            erased = self.tape_erased[i]
            # Gap level: erased pairs present a gap; changes propagate to
            # the ZX8302 (status b3 + interrupt on the rising edge) [C MAME]
            if bool(erased) != bool(self.gap_level):
                self.gap_level = erased
                if erased and self.on_gap is not None:
                    self.on_gap()
            if not erased:
                l = self.tape_left[i]
                r = self.tape_right[i]
                if self._armed:
                    # Sync hunt: preamble consumed, delivery starts after
                    # an FF/FF pair [C: MAME MDV_SYNC_SEARCH on FF FF]
                    if l == 0xFF and r == 0xFF:
                        self._armed = False
                        self._synced = True
                elif self._synced:
                    self._latch[0] = l
                    self._latch[1] = r
                    self.rxrd = True
                    if i % PAIRS_PER_SECTOR == 6 and l == 0xFF:
                        # sector-header flag byte (image byte 12) read
                        # back: the next write is a block write
                        # (md_write after md_sectr), reset the toggle
                        self._write_anchor = PAIRS_HEADER + PAIRS_REC_GAP
        self.pair_pos = (self.pair_pos + 1) % len(self.tape_erased)

    # ------------------------------------------------------------- regs
    def control(self, val):
        """0x18020 write (pc_mctrl) [C: Minerva inc/pc + md/sedes.asm;
        MAME zx8302 mdv_control_w].

        Bit layout [C inc/pc]: b3 erase, b2 write, b1 select clock
        (pc..sclk, clocks on the high->low transition), b0 select bit
        (pc..sel). A write with b1 SET clears the RX buffer and ARMS
        the preamble sync hunt [C: MAME]; the drive's motor runs
        while it is selected via the daisy chain [C md/sedes.asm].
        """
        sclk = (val >> 1) & 1
        sel = val & 1
        if self._last_sclk and not sclk:
            # falling edge: shift the current select bit into the chain;
            # bit 0 of the chain is drive 1 (the first clocked position).
            self.chain = ((self.chain << 1) & 0xFF) | sel
        self._last_sclk = sclk
        if sclk:
            # MDSELCK high: arm sync search, drop pending RX byte [C MAME]
            self._armed = True
            self._synced = False
            self.rxrd = False
            self._bit_index = 0              # restart on the next byte [C]
        was_write = self.write
        if (val & 0x04) and not was_write:
            # Advance the tape in READ mode BEFORE enabling the write
            # head: syncing with write already set would commit one pair
            # at the pre-snap position [S: found via format trace].
            self.sync()
        self.erase = 1 if (val & 0x08) else 0
        self.write = 1 if (val & 0x04) else 0
        if self.write and not was_write:
            # Phase anchor: the ROM writes blind after tuned delays
            # (md/write.asm md_write erase+delay, md/formt.asm write_lp),
            # so the head phase at write-on depends on our approximate
            # core timing. Snap to the record boundary the ROM assumes,
            # tracked as a toggle: FORMAT writes a sector header (from
            # the sector start) then the long block (pair 49) with no
            # reads in between, so write-ons alternate boundary/49;
            # SAVE's md_write does one block write per sector, always
            # preceded by a sector-header read (flag byte 0xFF delivered
            # at pair 6), which resets the toggle to the block anchor.
            # A long erased run behind the head (format starts on a fully
            # erased tape) forces header mode for the first write.
            total = len(self.tape_erased)
            i = self.pair_pos
            sec, in_sec = divmod(i, PAIRS_PER_SECTOR)
            n = total // PAIRS_PER_SECTOR
            run = 0
            j = i
            while run < PAIRS_PER_SECTOR + 64 and self.tape_erased[j % total]:
                run += 1
                j -= 1
            anchor = self._write_anchor
            if run >= 100:
                anchor = 0
            blk = PAIRS_HEADER + PAIRS_REC_GAP
            if anchor == 0:
                # sector-header write (FORMAT md_wblok): snap to the
                # NEAREST sector boundary (the write-on can land a few
                # pairs past it through sync jitter)
                target = ((i + PAIRS_PER_SECTOR // 2) // PAIRS_PER_SECTOR
                          * PAIRS_PER_SECTOR) % total
                self.pair_pos = target
                self._phase = 0
                self._write_anchor = blk
            else:
                # block write (FORMAT's second md_wblok / SAVE md_write)
                self._write_anchor = 0
                if in_sec >= PAIRS_HEADER:
                    # snap to the nearest block start (pair 49); in the
                    # header slot (in-sec < 14) leave the head alone so
                    # raw writes at a sector start stay there
                    target = ((i - blk + PAIRS_PER_SECTOR // 2)
                              // PAIRS_PER_SECTOR * PAIRS_PER_SECTOR
                              + blk) % total
                    self.pair_pos = target
                    self._phase = 0
        if was_write and not self.write:
            # MDRDW dropped: the head keeps writing until the TX buffer has
            # drained (the ROM's exit delay exists for exactly this) [C:
            # MAME microdrv bit_timer keeps clocking out the buffer;
            # Minerva md/write.asm exit delays 120us]. Only an unfinished
            # single byte (odd count) is ever discarded.
            if self.tx_pairs:
                self._drain = True
                self.write = 1          # stay in write mode until drained
            elif self._tx_partial:
                self.tx_pairs = []
        self.motor = self.chain & 1     # drive 1 selected -> running

    def read_track(self, track):
        """Read a byte from track register 1 or 2 (0x18022 / 0x18023)
        [C: MAME mdv_track_r]. Register 1 returns the left byte of the
        last delivered pair, register 2 the right byte and releases
        the RX buffer. Reading does not advance the tape: time does."""
        self.sync()
        if self.cart is None or not self.motor:
            return 0xFF                          # idle line [S]
        v = self._latch[track - 1]
        if track == 2:
            self.rxrd = False
        return v

    def status_bits(self):
        """(gap_level, rxrd) for the ZX8302 status register. With no
        cartridge or the motor off, the read line presents a
        continuous gap [C: Minerva inc/pc "gap: set normally"]."""
        if self.cart is None or not self.motor:
            return 1, False
        return (1 if self.gap_level else 0), self.rxrd
