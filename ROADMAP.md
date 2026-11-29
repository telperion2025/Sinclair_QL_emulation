# ROADMAP

## M-A — Core (DONE)
- [x] 68008 CPU core, all major instruction groups, exceptions,
      autovectored interrupts (48 unit tests green)
- [x] QL memory map, ZX8302 (RTC/status/IRQ/IPC/MDV regs), ZX8301
      (MODE 4/8 renderer), IPC 8049 functional model, keyboard glue,
      MDV sector model, headless front-end, tracer, mdvtool
- [x] 70 tests green (CPU + machine layers)

## M-B — ROM boot conformance (Phase A COMPLETE 2026-11-28)
- [x] Working ROM: Minerva 1.98a1 (user-supplied, md5 verified
      42b8fbd18b0efe5b6c6072929887b053, per `roms/ROM_README.md`);
      the original JS `roms/ql_jm.rom` is still unpinned [TBD]
- [x] Boot reaches the SuperBASIC prompt (34 boot frames + 528-frame
      F1-F4 wait + MDV not-found path), screen RAM echoes typed keys
- [x] ROM conformance regression suite: 7 opt-in slow tests
      (`QL_SLOW_TESTS=1`), all green: typed-key echo, ENTER executes a
      line, SHIFT typing, Ctrl+C queue-switch, CTRL+SPACE break event,
      EDIT recalls a program line (console capture via font reads),
      BEEP drives the IPC speaker (kiso/inso). Fast suite: 160 tests.
- Phase A acceptance run 2026-11-28: 160 fast + 7/7 slow green
      (checked out from HEAD, ~474 s of ROM boots).

## M-C — Interactive
- [x] pygame front-end display/keyboard loop smoke-tested (milestone
      40): the loop wiring (events -> keyboard mapping, run_frame ->
      surface blit pipeline) is regression-tested through the
      main() test seams under a stub pygame (fast tests); the
      pygame-gated dummy-driver boot smoke (TestPygameRealSmoke)
      runs where pygame is installed. Found + fixed: pygame
      reports cursor keys as 'left arrow' but the key map has
      'left' — arrows were dead in the front-end.
      Human interactive shakedown on real hardware: still to do.
- [x] IPC speaker: functional model verified at ROM level (SuperBASIC
      BEEP sends kiso_cmd/inso_cmd over the 2-wire link, status
      reports ipc..so) [C]; audible waveform generation [TBD]
- Headless `QLMachine.type_line` delivered (milestone 33).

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
