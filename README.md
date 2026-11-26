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
confidence marks, never guess past [TBD]). Current milestone: **S0
reference-data pass**. No emulator code yet.

| Stage | Content |
|---|---|
| S0 | Reference data: close all design-spec [TBD]s (memory mirror law, ZX8302 port tables, interrupt wiring, IPC link grammar, MDV format, 68000 test suite) |
| S1 | 68008 CPU core + test suite |
| S2 | Memory map + ROM boot skeleton |
| S3 | Screen (MODE 4/8) + IPC keyboard → SuperBASIC prompt |
| S4 | ZX8302 interrupts, IPC link, RTC |
| S5 | Microdrive (FORMAT, LOAD/SAVE, DIR on .mdv images) |
| S6 | Serial, audio, timing calibration |
| S7 | v2 stubs: expansion RAM, QLAN loopback, mouse, Gold Card-class 68000 |

## Documents

- `docs/ql/design-spec.md` — the detailed design specification.
- `resources/ql.md` — curated source collection.
- `docs/ql/reference-data.md` — S0 TBD closure ledger (created during S0).

## ROMs

The repo ships no ROM (Sinclair copyright). Place a genuine 16 KB QL ROM
image at `roms/ql_jm.rom` and see `roms/ROM_README.md` (added during S0)
for expected md5sums. Minerva/SMSQ/E are welcome alternates subject to their
licences.
