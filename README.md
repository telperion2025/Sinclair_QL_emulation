# Sinclair QL Emulation

A from-scratch emulator of the Sinclair QL (1984): Motorola 68008 @ 7.5 MHz,
128 KB RAM, 16 KB QDOS ROM, ZX8301/ZX8302 ULAs, Intel 8049 IPC (keyboard,
serial, sound), and two Microdrive cartridges.

- **Language**: Python (stdlib-only core; `pygame` optional desktop frontend;
  PyPy supported for full speed).
- **Platforms**: macOS and Linux only.
- **Our own emulator**: no wrapping of MAME/qemu/other emulators.
- **Source licence**: MIT (`LICENSE`). Bundled ROM/disk images keep their
  own terms (see "ROMs" and "ROM and disk-image policy" below).

## Status

Spec-first project (house convention: spec before code, [C]/[S]/[TBD]
confidence marks, never guess past [TBD]). Milestones **M-A through M-E are
complete**; see `ROADMAP.md` for details and accuracy caveats. The fast suite
has 256 tests (15 optional/pygame/slow-only skips); the opt-in slow suite runs
the same binary ROM-conformance scenarios with Minerva 1.98a1.

| Milestone | Content | Status |
|---|---|---|
| M-A | 68008 CPU core + machine layer | done |
| M-B | ROM boot conformance + ROM MD5 pinning | done |
| M-C | pygame frontend + audible IPC buzzer | done |
| M-D | Microdrive read/write + mdvtool extract/inject | done |
| M-E | Optional bus contention + bit-accurate clocks | done |

## Run

```
# headless (stdlib only); bundled Minerva ROM is MD5-verified by default
python3 -m ql.frontends.headless --rom roms/Minerva_1.98a1.bin --frames 100 --ppm boot.ppm

# interactive (optional pygame); F12 or window-close quits, ESC sends QL ESC
python3 -m ql.frontends.pygame_fe --rom roms/Minerva_1.98a1.bin --scale 2
# add --no-audio to skip pygame.mixer, --allow-unknown-rom to boot an unpinned image

# fast tests (stdlib unittest; no ROM binary required)
python3 -B -m unittest discover -s ql/tests -t .

# ROM conformance suite (Minerva 1.98a1 is bundled in roms/, GPL)
QL_SLOW_TESTS=1 python3 -B -m unittest discover -s ql/tests -t .
```

Speed/accuracy knobs in `QLMachine`: `QLMachine(realtime=True)` pins the
real-hardware time base (37500 bus slots/frame) plus the hardware-derived
ZX8301 contention factor `STOLEN_FRACTION_PAL` (~0.693) [S: MiSTer
`ql_timing.sv`, cross-validated on real hardware by sQLux];
`QLMachine(ram_contention=f)` sets the display-gated DRAM wait-state model
directly, `bit_accurate=True` enables BAUDX4 IPC link timing and 100 kHz
dual-track MDV bit shifters [C/S]. Both default off to preserve the
original fast conformance calibration.

Pygame controls: F12 or the window close button quits; Escape is the QL ESC
key; printable keys are held until key-up so the IPC generates autorepeat.

## Shakedown checklist (human pygame run)

Automation covers the headless path (`SDL_VIDEODRIVER=dummy` smoke test in
`ql/tests/test_machine.py`); this is the manual pass a human does once on a
real display. Run:

```bash
pip install pygame
python3 -m ql.frontends.pygame_fe --rom roms/Minerva_1.98a1.bin --scale 2
```

- [ ] Window opens at 512x256 (x2 scale) and Minerva boots to the `>` prompt
- [ ] `MODE 8` re-sizes the window live
- [ ] Typing reaches the ROM (try `PRINT 6*7`, EDIT recall); no doubled
      characters when holding a key (host auto-repeat is disabled)
- [ ] Cursor keys work; ESC sends QL ESC (does not quit); F12 / window
      close quits
- [ ] `BEEP` is audible and clean (44100 Hz 8-bit mono mixer); `--no-audio`
      runs silently without errors
- [ ] Speed feels right at realtime; attach `resources/mdv/SPACEINV.MDV`
      and play a minute with real keys (M-D criterion)
- [ ] Report anything odd as an issue; otherwise mark the shakedown done in
      ROADMAP.md

## Layout

```
ql/m68k/core.py       68008 CPU core (all major groups, exceptions, IPL)
ql/sys/memorymap.py   QL address decode (ROM mirrors, cart, I/O, RAM)
ql/chips/zx8302.py    RTC, status, interrupt control, IPC/MDV registers,
                      serial TX, optional bit-clock link/MDV
ql/chips/zx8301.py    MODE 4 / MODE 8 display shifter + renderer
ql/ipc/ipc8049.py     functional 8049: keyboard FIFO, 2-wire link, speaker
ql/sys/keyboard.py    front-end keyboard glue
ql/sys/mdv.py         microdrive tape/bitstream + erase/write pulses
ql/sys/serial.py      SER1/SER2 endpoints (loopback/file/stdlib)
ql/sys/contention.py  optional ZX8301/CPU DRAM contention [S]
ql/audio/mixer.py     IPC piezo square-wave renderer [C/S]
ql/sys/qlbus.py       glue + 50 Hz scheduler (150000 cycles/frame)
ql/frontends/         headless CLI; pygame (soft dependency)
ql/tools/             mdvtool (cartridge images), tracer
ql/tests/             stdlib unit + slow ROM-conformance tests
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
(`QL_SLOW_TESTS=1`) runs from a fresh clone. Frontends verify bundled images
against pinned MD5s; `--allow-unknown-rom` opts out (failure exits 2).

## ROM and disk-image policy

The previous rule prohibiting storage of ROM and disk images (including
`.rom`, `.dsk` and similar) in this repository is **deprecated**. ROM and
disk images may now be committed and stored here. They are used **purely for
the purposes of development** of this emulator. Unless informed otherwise, all
ROM and disk images in this repository are **presumed to be abandonware**. If
you hold rights to an image and object to its presence, please open an issue
and it will be removed promptly.
