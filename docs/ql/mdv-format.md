# Microdrive (.mdv) image format — working notes [S]

The QL microdrive cartridge: 2 tracks, nominally 255 sectors per track,
each sector 737 bytes on the medium (preamble + header + 686 user bytes
+ checksums). The emulator models a *sector-level* image:

```
.mdv file = TRACKS x SECTORS_PER_TRACK x SECTOR_BYTES raw bytes
          = 2 x 255 x 737 = 375,870 bytes
```

## Status

- Container size and drive streaming: implemented (`ql/sys/mdv.py`).
- Sector header/flag layout, GAP/preamble bitstream timing, erase/write
  pulses: **[TBD]** — to be confirmed from the Service Manual waveforms
  and a real cartridge dump before QDOS format/read is attempted.
- `ql/tools/mdvtool.py` creates and inspects images.

## Related

- ZX8302 MDV access: registers 0x18020 (control), 0x18022/0x18023
  (track 1/2 data), status b3 GAP, see `reference-data.md`.
- Preamble sync: the ZX8302 arms on 0xFF 0xFF then delivers bytes. [C]
