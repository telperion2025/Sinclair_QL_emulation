# ROADMAP

## M-A — Core (DONE)
- [x] 68008 CPU core, all major instruction groups, exceptions,
      autovectored interrupts (48 unit tests green)
- [x] QL memory map, ZX8302 (RTC/status/IRQ/IPC/MDV regs), ZX8301
      (MODE 4/8 renderer), IPC 8049 functional model, keyboard glue,
      MDV sector model, headless front-end, tracer, mdvtool
- [x] 70 tests green (CPU + machine layers)

## M-B — ROM boot conformance (BLOCKED: needs user-supplied ROM)
- [ ] User places `roms/ql_jm.rom` (see `roms/ROM_README.md`); supply
      its MD5 so `KNOWN_ROMS` can pin it
- [ ] Boot reaches the F1/F2 "Q" prompt; Screenshot matches a real QL
- [ ] Fix whatever the boot actually exercises (RTC set path, IPC bit
      protocol, exact keyboard codes — all marked TBD today)

## M-C — Interactive
- [ ] pygame front-end display/keyboard loop (code exists, untested
      interactively)
- [ ] IPC speaker / buzzer audio [TBD]

## M-D — Storage
- [ ] Confirm sector layout; QDOS reads a real .mdv dump
- [ ] mdvtool sector-level extract/inject

## M-E — Accuracy
- [ ] Bus contention model (config knob exists: `QLMachine(contention=)`)
- [ ] Cycle-accurate ZX8302 (bit-clock IPC link, MDV bitstream)

## Conventions
- Python 3, stdlib-only core and tests; pygame optional.
- Never commit ROM or cartridge images; md5-verify user ROMs.
- No wrapping MAME/other emulators: they are used as port-semantics
  documentation sources only.
- [C]/[S]/[TBD] confidence marks in all docs; never guess past TBD.
