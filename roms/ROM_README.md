# ROM files

The Sinclair QL boots from a 16KB QDOS ROM. Sinclair ROMs are
copyrighted software; per the [ROM and disk-image policy](../README.md#rom-and-disk-image-policy)
images may be committed for development (the Sinclair images live in
`resources/`), and the loader also accepts a user-supplied
`roms/ql_jm.rom` (see below).

**Exception: Minerva 1.98a1 is bundled at `roms/Minerva_1.98a1.bin`.**
Minerva 1.98+ is freeware, open-sourced by Laurence Reeves under the
GNU GPL (maintained by Marcel Kilgus as 1.98a1), and explicitly cleared
for free distribution and use in emulators worldwide, including North
America [C: sinclairql.net/djw/qlrom; github.com/MarcelKilgus/Minerva
LICENSE = GPL]. Provenance of the bundled binary:

- Source: https://github.com/MarcelKilgus/Minerva (GPL v2 or later)
- Binary: https://github.com/SinclairQL/sQLux `roms/Minerva_1.98a1.bin`
  (git blob sha `b1d40c542c8addc805c18604ab45d3dd912467d6`)
- Size 0xC000 (48KB), md5 `42b8fbd18b0efe5b6c6072929887b053`, pinned in
  `ql/sys/rom.py` KNOWN_ROMS and enforced by the slow test suite
  (`QL_SLOW_TESTS=1`).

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

## MD5 verification [C]

`ql/sys/rom.py` verifies images against `KNOWN_ROMS`; the headless and
pygame frontends do this by default and exit with status 2 on an unknown
hash. `--allow-unknown-rom` opts out for development. Known images:

- Minerva 1.98a1 (bundled): `42b8fbd18b0efe5b6c6072929887b053`
- JM ROM: `[TBD]` (not bundled; supply and pin before use)
- JS ROM: `[TBD]` (not bundled; supply and pin before use)

## Related resources on the same site [C]

- **ipc8049.zip** - a commented disassembly of the 8049 IPC chip
  software (Laurence Reeves). This is the primary source for closing
  our keyboard-matrix / key-code TBDs; grab it alongside the ROM.
- MESS_QL_Romset.zip (281K) - Phill Harvey-Smith's MESS ROM set with
  JS, Minerva and disk-interface ROMs.
