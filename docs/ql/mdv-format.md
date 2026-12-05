# Microdrive (.mdv) image format — pinned [C]

The QL microdrive cartridge is a single loop of quarter-inch tape
carrying 255 sectors. The `.mdv` image is a **raw byte stream with no
file header**; image order is **physical tape order**, and the sector
numbers stored in the headers are **scattered** (format assigns numbers
as the tape spins, so sector n is not at image position n).

```
.mdv file = SECTORS x SECTOR_BYTES = 255 x 686 = 174,930 bytes
```

Sources: [C] Minerva `md/write.asm`, `md/formt.asm`, `md/read.asm`,
`md/serve.asm`; cross-referenced with qlay.c (qlmdv) and sQLux `mdv.c`;
verified empirically on a real archive dump (`ABA245.mdv`, medium
"ABA_2.45", 215 used sectors).

## Sector layout (686 bytes)

| offset   | bytes | content                                        | mark |
|----------|-------|------------------------------------------------|------|
| 0-9      | 10    | header preamble: 10 x 0x00                     | [C]  |
| 10-11    | 2     | 0xFF 0xFF sync                                 | [C]  |
| 12-25    | 14    | sector header (below)                          | [C]  |
| 26-27    | 2     | header checksum, LSB first                     | [C]  |
| 28-37    | 10    | block write preamble: 10 x 0x00               | [C]  |
| 38-39    | 2     | 0xFF 0xFF sync                                 | [C]  |
| 40-41    | 2     | block header record: file number, block number | [C]  |
| 42-43    | 2     | block-header checksum, LSB first               | [C]  |
| 44-49    | 6     | data preamble: 6 x 0x00                        | [C]  |
| 50-51    | 2     | 0xFF 0xFF sync (wr_rec "preamble of 6+2")      | [C]  |
| 52-563   | 512   | data bytes                                     | [C]  |
| 564-565  | 2     | data checksum, LSB first                        | [C]  |
| 566-685  | 120   | inter-sector gap (0x5A filler in real dumps)    | [S]  |

Sector header (bytes 12-25) [C: `md/formt.asm` shbeg..shend]:

| off | content                                              |
|-----|------------------------------------------------------|
| 12  | flag byte, always 0xFF                                |
| 13  | sector number (scattered, see above)                 |
| 14-23 | medium name, 10 chars, space padded                 |
| 24-25 | 2 random bytes                                       |

## Checksum law

```
checksum = 0x0F0F + sum(bytes)      (16-bit, wraps)
```

Stored on tape **LSB first** (little-endian byte order). [C:
`md/write.asm` wdcs macro, `md/read.asm` md_cksum — the read path's two
`ror.w #8` operations reassemble the LSB-first word; verified on 215/215
used sectors of the real dump.]

The ROM's read path verifies the **sector-header checksum** inside
`md_sectr`'s `rblock` call before it inspects the flag byte, and also
verifies the **block-header checksum** and **data checksum** in
`md_read` [C: `md/read.asm`].

## Special file numbers [C: `md/formt.asm`]

| value | meaning                                    |
|-------|--------------------------------------------|
| 0xF8  | sector map (st_map)                        |
| 0x80  | alternate map copy [S: qlay.c]             |
| 0xFD  | verified free (st_free)                   |
| 0xFE  | grot: old map copy kept during format      |
| 0xFF  | bad sector (st_bad)                       |

Format's final map pass "make[s] bad sector ff, dodgy fe, good fd"
[C: `md/formt.asm` chk_bad]: every sector it could not verify is
st_bad, and so is every sector beyond the medium's capacity (never
seen). Image builders MUST mark map entries past the last physical
sector st_bad, not st_free — the ROM's allocator (`dd/mdvbu.asm`
new_sect) scans the map DOWN from entry 254 and would otherwise
allocate a phantom sector past the tape end (this was the milestone-43
'bad or changed medium' residual).

Format writes each sector header via `md_wblok` (14 bytes) followed by
a 610-byte "long block"; the file-block write path (gap server,
`md/serve.asm`) writes blocks via `md_write` with the sector's map
entry (file/block) as the 2-byte header record.

## Short tapes [C: sQLux `mdv.c`]

sQLux accepts any image up to 88,000 words (176,000 bytes) as a short
tape, read as a big-endian word stream — byte-compatible with
686-byte-sector images.

## The "Mdv*Dump" variant [TBD]

A second `.mdv` family exists: hardware dumps beginning with the magic
`Mdv*Dump` (e.g. `quill.mdv`, 163,836 bytes). Not decoded here; treat
as a distinct format until documented.

## FS-tool image caveat [S, empirical]

Archive dumps written by filesystem-level tools for trap-based
emulators (uQLx lineage) do **not** obey the ROM checksum law:

- header checksum = `0x0FFA + sum(header bytes 12-25)` (constant across
  all 215 used sectors of `ABA245.mdv`, vs the ROM's `0x0F0F` seed);
- rewritten file-data sectors keep **format-time** block-header
  checksums (e.g. 0x100C = 0x0F0F + 0xFD + 0x00, the st_free FD/00
  record) while bytes 40-41 hold the new file/block pair.

Such images FAIL the ROM's bitstream reads: all 215 structured headers
use the 0x0FFA seed, so `md_sectr` rejects them, and rewritten sectors
keep format-time block-header checksums. On `ABA245.mdv`, 40/255
sectors are blank tail. `repair_image()` normalises all three checksums
(header, block header and data) on load; `mdvtool info` flags the raw
values as `hdr_ck=BAD` / `blk_ck=BAD` / `data_ck=BAD`.

## Drive model: the byte-pair tape law [C: MAME + Minerva md/*]

The physical tape has two tracks read by two heads; the 686-byte
sector stream is split into byte pairs (left/right = even/odd image
bytes). One pair passes the heads every 80us (600 cycles at 7.5MHz,
40us per byte) [C: MAME `microdrv.cpp`, Minerva `md/read.asm`]. The
per-sector timeline is 378 pairs [C: MAME]:

- pairs 0-13: image bytes 0-27 (preamble, FF FF sync, 14-byte header,
  checksum)
- pairs 14-48: 35-pair erased inter-record gap (2.8ms)
- pairs 49-317: image bytes 28-565 (block preamble, FF FF, block
  header + checksum, data preamble, 512 data bytes, checksum)
- pairs 318-377: 60-pair erased sector gap (4.8ms)

Sync law [C: MAME `zx8302.cpp` MDV_SYNC_SEARCH]: any pc_mctrl write
with the clock bit (b1) set clears RX and ARMS a sync hunt; the
consumed preamble is discarded and delivery starts with the pair after
an (0xFF, 0xFF) pair. Track register 1 (0x18022) reads the left
byte, register 2 (0x18023) the right; reading register 2 clears
RX-full. Erased pairs drive the GAP level (status b3) high; a rising
edge raises the gap interrupt when its mask is enabled, and the
interrupt REGENERATES at every irq-acknowledge write while the level
stays high and the mask set ("Minerva relies on this") [C: MAME].

Timing scale [S]: the m68k core charges bus slots only (the optional
M-E accuracy knobs are off by default), so ROM timing loops consume about a
quarter of their real cycle budget (the `read_byt` poll measures 7
emulated cycles per iteration against ~22 on a 68008). The Minerva
driver is phase-locked to the tape clock, so the emulator's pair
clock is scaled by the same factor (`CORE_TIMING_FACTOR = 4` in
`ql/sys/mdv.py`) until the core models internal cycles; the real
600-cycle law above stays pinned.

## Directory entry endianness [C: inc/md + ut_cstr probe]

The md_denam name-length word (entry offset 14) is a BIG-endian
word, like every QDOS length-prefixed string: `ut_cstr` compares
the two length words word-wise, so a byte-swapped length word never
matches and every named open returns "not found" while DIR (which
never compares names) still lists entries. Caught by spying
ut_cstr's two operands during `load mdv1_prog`: channel name
`00 04 'prog'` vs entry `04 00 'prog'` [C: ROM-level probe,
milestone 38].

## Boot file law [C: Minerva sb/start.asm]

sb_start looks for a boot file AFTER the F1-F4 startup wait: it
tries to open plain `boot` first, then `mdv1_boot`; on success the
file channel becomes SuperBASIC's command channel (bv_comch), so
the file's text lines execute as commands — the QL boots FROM the
cartridge. With no boot file the open fails not-found and the
machine enters SuperBASIC from the console. A plain ASCII file of
SuperBASIC commands is sufficient (slow test TestMinervaMDVRead.
test_boot_file_executes: `print "mdv boot ok"` in a `boot` file
prints after the wait, nothing typed).

## Status

- Container model (686 x 255, single tape), header parsing, checksum
  helpers, scattered-number lookup: implemented (`ql/sys/mdv.py`).
- Byte-pair tape model (sync hunt, gap edges, pair delivery,
  gap-irq regeneration): implemented (`ql/sys/mdv.py`, wired through
  `ql/chips/zx8302.py`; status/track reads lazily advance the tape).
- `QLMachine.attach_mdv(data)` / `detach_mdv()` insert and remove a
  cartridge at machine level; `build_qdos_image()` synthesises a
  valid QDOS image (map sector 0, directory block, file blocks).
- ROM-level reads WORK: with a synthesized cartridge attached,
  Minerva's gap server (md_serve -> md_sectr -> md_read) reads the
  map and directory through the bitstream path, and
  `dir mdv1_` lists the files at the prompt (slow test
  `TestMinervaMDVRead`). Milestone 37 complete.
- ROM boots FROM MDV (milestone 38): sb_start's `boot` / `mdv1_boot`
  open now succeeds through the full fs.open path (io_fopen ->
  dd_mdvop directory search -> ut_cstr name match) and the boot
  file's command lines execute (slow test
  `test_boot_file_executes`).
- Loading a REAL dump (milestone 39, DONE): the bundled
  `resources/mdv/ABA245.mdv` (medium ABA_2.45, md5
  e87917e2b7d5a645335b01de389ed316, provenance in
  `resources/mdv/README.md`) loads via `QLMachine.attach_mdv()`.
  `repair_image()` (ql/sys/mdv.py) normalises FS-tool dumps on attach
  (default `repair=True`): rewrites the 0x0FFA sector-header seed and
  the block-header/data checksums to the ROM law, and formats the blank
  tail (positions without a header sync, which a real FORMAT never
  leaves) as free sectors carrying the medium's own name+random id
  [C: md/serve.asm chk_med compares both], assigned the unused sector
  numbers. After repair all 255 sectors are ROM-valid, and the slow
  ROM-level test `TestMinervaMDVRead.test_dir_real_dump_lists_files`
  lists `ABA_2.45`, `clone` and `Abacus` from the real cartridge.
  ROM-level SAVE works end to end since milestone 43: `save mdv1_x`
  drives the erase/write bitstream path and lands ROM-valid map, dir
  AND file-data sectors; the ROM's own in-command post-write verify
  passes and `DIR mdv1_` lists the new file (slow test
  TestMinervaMDVWrite). The former 'bad or changed medium' residual was
  an image-builder bug, not bit-level timing: build_qdos_image marked
  map entries beyond the tape st_free instead of st_bad, so the ROM's
  top-down sector allocator picked a nonexistent sector and the pended
  data write could never be serviced (see the special-file-numbers
  note above).
- ROM-level FORMAT works on a blank cartridge (milestone 44): the tape
  model carries a splice (`attach_mdv(..., splice=(first_pair,
  end_pair))` — those pairs stay erased forever, like the physical splice
  of a real loop; `md/formt.asm` fails a format whose map has no bad
  sector), `build_blank_image(n)` makes the factory-blank image, and
  write-on phase anchors toggle between sector boundary (md_wblok
  header) and block start pair 49 (md_wblok long block / md_write
  block), reset to block by every sector-header read. `format
  mdv1_name` then writes 256 headers + long blocks, verifies twice,
  writes map + empty directory and reports e.g. '249/253 sectors' (slow
  test TestMinervaMDVFormat). Note the format-time embedded
  block-header checksum on st_free blocks is 0x1000, not the
  0x0F0F+file+block law — that is what Minerva's own TX stream writes
  (wdcs macro quirk) and the ROM never checks it.
- `ql/tools/mdvtool.py` creates, inspects and repairs images and now
  extracts/injects sectors (logical or physical addressing, data-only
  or raw 686-byte payloads; inject rewrites the data checksum).
- Erase/write pulses commit byte pairs to the tape timeline and raw
  image, draining the ZX8302 TX buffer and firing the TX IRQ
  [C: MAME microdrv.cpp bit_timer]. The opt-in `bit_accurate=True`
  machine mode models one 100 kHz tick per dual-track bit and feeds
  the ZX8302 shifters [C/S: phase calibration is an approximation].

## Related

- ZX8302 MDV access: registers 0x18020 (control), 0x18022/0x18023
  (data, two register aliases of the same tape stream), status b3 GAP,
  see `reference-data.md`. The motor runs while the drive is selected
  via the pc_mctrl daisy chain [C: `md/sedes.asm`].
- Preamble sync: the ZX8302 arms on 0xFF 0xFF then delivers bytes. [C]
