# Sinclair QL Emulation

A from-scratch emulator of the Sinclair QL (1984): Motorola 68008 @ 7.5 MHz,
128 KB RAM, 16 KB QDOS ROM, ZX8301/ZX8302 ULAs, Intel 8049 IPC (keyboard,
serial, sound), and two Microdrive cartridges.

- **Language**: Python (stdlib-only core; `pygame` optional desktop frontend;
  PyPy supported for full speed).
- **Platforms**: macOS and Linux only.
- **Our own emulator**: no wrapping of MAME/qemu/other emulators.

## Status

Spec-first project (house convention: spec before code, [C]/[S]/[TBD]
confidence marks, never guess past [TBD]). Milestone **M-A (core) is
complete**: the full 68008 CPU core and the machine layer (memory map,
ZX8301/ZX8302, IPC keyboard, MDV sector model, headless front-end) are
implemented with **73 passing unit tests**. **M-B (ROM boot conformance)
is in progress**: booting the real ROMs from `resources/` has already
flushed out and fixed five 68008 core decode bugs; PM/AH ROMs now pass
the QDOS power-on memory test and reach the first QDOS TRAP #1 (I/O).

| Stage | Content | Status |
|---|---|---|
| S0 | Reference data: close all design-spec [TBD]s | done |
| M-A | 68008 CPU core + machine layer + tests | done |
| M-B | ROM boot conformance (ROMs in `resources/`) | in progress |
| S3 | Screen (MODE 4/8) + IPC keyboard → SuperBASIC prompt | with M-B |
| S4/S5/S6 | Interrupts/RTC calibration, Microdrive, serial/audio | pending |

See `ROADMAP.md` for the full milestone list.

## Run

```
# headless (stdlib only)
python3 -m ql.frontends.headless --rom resources/minerva197.rom --frames 100 --ppm boot.ppm

# interactive (optional pygame)
python3 -m ql.frontends.pygame_fe --rom resources/minerva197.rom

# tests (fast suite; no ROM needed, a fake ROM is used for boot smoke tests)
python3 -m unittest discover -s ql/tests -t .

# ROM conformance suite (Minerva 1.98a1 is bundled in roms/, GPL)
QL_SLOW_TESTS=1 python3 -m unittest discover -s ql/tests -t .
```

## Layout

```
ql/m68k/core.py       68008 CPU core (all major groups, exceptions, IPL)
ql/sys/memorymap.py   QL address decode (ROM mirrors, cart, I/O, RAM)
ql/chips/zx8302.py    RTC, status, interrupt control, IPC/MDV registers
ql/chips/zx8301.py    MODE 4 / MODE 8 display shifter + renderer
ql/ipc/ipc8049.py     functional 8049: keyboard FIFO, 2-wire link, speaker
ql/sys/keyboard.py    front-end keyboard glue
ql/sys/mdv.py         microdrive cartridge (sector-level .mdv model)
ql/sys/qlbus.py       glue + 50 Hz scheduler (150000 cycles/frame)
ql/frontends/         headless CLI; pygame (soft dependency)
ql/tools/             mdvtool (cartridge images), tracer
ql/tests/             73 unit tests, stdlib unittest
```

## Documents

- `docs/ql/design-spec.md` — the detailed design specification.
- `docs/ql/reference-data.md` — S0 confirmed port/opcode facts ([C]/[S]).
- `docs/ql/mdv-format.md` — .mdv image format working notes.
- `resources/ql.md` — curated source collection.
- `resources/jmromdis1`, `resources/jmromdis2` — JM ROM disassembly
  (conformance reference for QDOS internals).
- `ROADMAP.md` — milestones and status.

## ROMs

A copyright notice and geographic-use disclaimer for the ROM images in
`resources/` is in [resources/ROM_DISCLAIMER.md](resources/ROM_DISCLAIMER.md).
TL;DR: Sinclair ROMs (JS/JM/PM/AH) are cleared for use in Europe (North-American
use rights: Holmgren/Davis); **Minerva is licence-clear worldwide and is the
recommended ROM for this emulator**, especially outside Europe.
The fast test suite needs no ROM binaries; **Minerva 1.98a1 (GPL) is bundled
at `roms/Minerva_1.98a1.bin`**, so the slow ROM conformance suite
(`QL_SLOW_TESTS=1`) runs from a fresh clone.

## ROM and disk-image policy

The previous rule prohibiting storage of ROM and disk images (including
`.rom`, `.dsk` and similar) in this repository is **deprecated**. ROM and
disk images may now be committed and stored here. They are used **purely for
the purposes of development** of this emulator. Unless informed otherwise, all
ROM and disk images in this repository are **presumed to be abandonware**. If
you hold rights to an image and object to its presence, please open an issue
and it will be removed promptly.
