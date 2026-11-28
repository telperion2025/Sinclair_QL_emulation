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

The ROM's read path verifies the **data checksum** and the
**block-header checksum**, but **never the sector-header checksum**
(`md_sectr` checks only that the flag byte is 0xFF). [C]

## Special file numbers [C: `md/formt.asm`]

| value | meaning                                    |
|-------|--------------------------------------------|
| 0xF8  | sector map (st_map)                        |
| 0x80  | alternate map copy [S: qlay.c]             |
| 0xFD  | verified free (st_free)                   |
| 0xFE  | grot: old map copy kept during format      |
| 0xFF  | bad sector (st_bad)                       |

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

Such images would FAIL the ROM's bitstream read of the block-header
checksum. On `ABA245.mdv`, 40/255 sectors have bad data checksums (the
FS-rewritten ones). Our drive model must fix these up or report them
unreadable when milestone 36/37 loads real cartridges; `mdvtool info`
flags them `data_ck=BAD`.

## Status

- Container model (686 x 255, single tape), header parsing, checksum
  helpers, scattered-number lookup: implemented (`ql/sys/mdv.py`).
- `QLMachine.attach_mdv(data)` / `detach_mdv()` insert and remove a
  cartridge at machine level; headless `--mdv` loads a real dump
  (verified with `ABA245.mdv`). Opt-in test: `QL_MDV_DUMP=<path>`.
- ROM-level reads (md_serve/md_sectr through the gap server) are the
  next milestone; with a cartridge attached the gap-interrupt model is
  still the empty-drive one, so a boot-time mdv1_ open will stall until
  the cartridge-present gap law is implemented. [TBD]
- `ql/tools/mdvtool.py` creates and inspects images (per-sector
  header fields + data-checksum validation).
- Bit-level GAP/preamble timing, erase/write pulses, MDV bitstream
  conformance: [TBD] (milestones 40+).

## Related

- ZX8302 MDV access: registers 0x18020 (control), 0x18022/0x18023
  (data, two register aliases of the same tape stream), status b3 GAP,
  see `reference-data.md`. The motor runs while the drive is selected
  via the pc_mctrl daisy chain [C: `md/sedes.asm`].
- Preamble sync: the ZX8302 arms on 0xFF 0xFF then delivers bytes. [C]
