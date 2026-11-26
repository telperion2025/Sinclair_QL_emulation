# ROM file: roms/ql_jm.rom (NOT in git)

The Sinclair QL boots from a 16KB QDOS ROM (the "JM" or "JS" image).
The ROM is copyrighted software and is **never committed to this
repository**. The loader refuses to run without it.

## What to do

1. Obtain your QL ROM image (e.g. from your own QL, or a ROM dump you are
   legally entitled to use). It must be exactly 0x4000 bytes.
2. Place it at `roms/ql_jm.rom`.
3. The file is gitignored. If it is not, stop and fix `.gitignore` first.
4. Boot:

```
python3 -m ql.frontends.headless --rom roms/ql_jm.rom --frames 100 --ppm boot.ppm
```

## MD5 verification [TBD]

`ql/sys/rom.py` can verify the image against a known MD5. The known
JM/JS ROM MD5 sums need to be confirmed from your copy and recorded here:

- JM ROM: `________________` (expected md5)
- JS ROM: `________________` (expected md5)

Supply the MD5 of your image (run `md5sum roms/ql_jm.rom`) so it can be
pinned in `KNOWN_ROMS` and enforced on load.
