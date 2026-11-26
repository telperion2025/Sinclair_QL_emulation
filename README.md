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
implemented with **70 passing unit tests**. Boot conformance (M-B) is
blocked on a user-supplied ROM — see `roms/ROM_README.md`.

| Stage | Content | Status |
|---|---|---|
| S0 | Reference data: close all design-spec [TBD]s | done |
| M-A | 68008 CPU core + machine layer + tests | done |
| M-B | ROM boot conformance (needs `roms/ql_jm.rom` + its md5) | blocked |
| S3 | Screen (MODE 4/8) + IPC keyboard → SuperBASIC prompt | with M-B |
| S4/S5/S6 | Interrupts/RTC calibration, Microdrive, serial/audio | pending |

See `ROADMAP.md` for the full milestone list.

## Run

```
# headless (stdlib only)
python3 -m ql.frontends.headless --rom roms/ql_jm.rom --frames 100 --ppm boot.ppm

# interactive (optional pygame)
python3 -m ql.frontends.pygame_fe --rom roms/ql_jm.rom

# tests (no ROM needed; a fake ROM is used for boot smoke tests)
python3 -m unittest discover -s ql/tests -t .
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
ql/tests/             70 unit tests, stdlib unittest
```

## Documents

- `docs/ql/design-spec.md` — the detailed design specification.
- `docs/ql/reference-data.md` — S0 confirmed port/opcode facts ([C]/[S]).
- `docs/ql/mdv-format.md` — .mdv image format working notes.
- `resources/ql.md` — curated source collection.
- `ROADMAP.md` — milestones and status.

## ROMs

The repo ships no ROM (Sinclair copyright). Place a genuine 16 KB QL ROM
image at `roms/ql_jm.rom` and see `roms/ROM_README.md` for the md5 pinning
step. Minerva/SMSQ/E are welcome alternates subject to their licences.
