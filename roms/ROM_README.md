# ROM file: roms/ql_jm.rom (NOT in git)

The Sinclair QL boots from a 16KB QDOS ROM. The ROM is copyrighted
software and is **never committed to this repository**. The loader
refuses to run without it.

## Where to get a ROM [C]

The Sinclair QL Pages host a ROM versions page with all of them:
https://sinclairql.net/djw/qlrom/index.html

Licensing position stated on that page (checked 2026-11-27):
- **Sinclair ROMs (AH, JM, JS, MG, TB)**: "released for use in Europe".
  Rights for North America are held by Paul Holmgren and Frank Davis,
  who must be asked before use in/for North America. South African use
  falls under the released-for-Europe grant. [C]
- **Minerva 1.98**: "freely distributable" and explicitly OK for
  emulators worldwide - the cleanest choice if you want zero ambiguity.
  (Minerva expects a Gold Card-free plain QL, which is what we emulate.)

Recommended: **JM ROM v1.03** (the classic early QDOS; matches the
design spec's conformance target) or **Minerva 1.98**. The zips are
~33-39K and contain the 16KB .rom image. The site blocks automated
downloads, so fetch it with a browser.

## What to do

1. Download the ROM zip from the page above and extract the .rom file
   (exactly 0x4000 = 16KB; the JM/JS images are 16KB, Minerva 32KB
   spanning $0-$7FFF with a second half - use the loader as is [TBD
   confirm Minerva layout]).
2. Place it at `roms/ql_jm.rom`.
3. The file is gitignored. If it is not, stop and fix .gitignore first.
4. Boot:

```
python3 -m ql.frontends.headless --rom roms/ql_jm.rom --frames 100 --ppm boot.ppm
```

## MD5 verification [TBD]

`ql/sys/rom.py` verifies the image against a known MD5. Run
`md5sum roms/ql_jm.rom` and record the hash here:

- JM ROM: `________________` (expected md5)
- JS ROM: `________________` (expected md5)
- Minerva 1.98: `________________` (expected md5)

Once supplied, they get pinned in `KNOWN_ROMS` and enforced on load.

## Related resources on the same site [C]

- **ipc8049.zip** - a commented disassembly of the 8049 IPC chip
  software (Laurence Reeves). This is the primary source for closing
  our keyboard-matrix / key-code TBDs; grab it alongside the ROM.
- MESS_QL_Romset.zip (281K) - Phill Harvey-Smith's MESS ROM set with
  JS, Minerva and disk-interface ROMs.
