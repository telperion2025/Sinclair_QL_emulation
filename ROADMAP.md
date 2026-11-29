# ROADMAP

## M-A — Core (DONE)
- [x] 68008 CPU core, all major instruction groups, exceptions,
      autovectored interrupts
- [x] QL memory map, ZX8302 (RTC/status/IRQ/IPC/MDV regs), ZX8301
      (MODE 4/8 renderer), IPC 8049 functional model, keyboard glue,
      MDV sector model, headless front-end, tracer, mdvtool
- [x] Stdlib unit suite in `ql/tests`

## M-B — ROM boot conformance (DONE)
- [x] Bundled Minerva 1.98a1 (`roms/Minerva_1.98a1.bin`, GPL freeware;
      md5 `42b8fbd18b0efe5b6c6072929887b053`, `roms/ROM_README.md`);
      original JS `roms/ql_jm.rom` remains unpinned [TBD]
- [x] Boot reaches the SuperBASIC prompt through the real IPC link;
      ROM-conformance slow tests (`QL_SLOW_TESTS=1`) cover typed-key
      echo, ENTER, SHIFT, Ctrl+C, CTRL+SPACE break, EDIT recall and
      BEEP/IPC-speaker commands
- [x] Frontends verify pinned ROM MD5s by default; `--allow-unknown-rom`
      opts out and an unknown image exits with status 2

## M-C — Interactive (DONE)
- [x] pygame front-end display/keyboard loop is factored into
      `pygame_fe.run_loop()` and covered by shim-based tests:
      F12/window-close quits, Escape sends QL ESC, printable keys are
      held until KEYUP so the IPC owns autorepeat, MODE 8 scaling
- [x] IPC speaker: ROM-level BEEP/kiso/inso command decode plus a
      deterministic 8-bit square-wave mixer (`ql/audio/mixer.py`,
      `QLMachine.audio_chunk`) played by pygame.mixer when available
      [C/S: pitch/duration law pinned; fuzz/random approximate]
- [x] `QLMachine.type_line()` host-side typing helper

## M-D — Storage (DONE)
- [x] Sector layout/container pinned; QDOS reads a synthesized .mdv
      through the real bitstream path (DIR, LOAD, boot-from-MDV)
- [x] Real archive dump `resources/mdv/ABA245.mdv` (md5-pinned) loads
      both at machine level and through the ROM: `repair_image()`
      normalises the 0x0FFA sector-header seed plus block/data checksums
      and formats the blank tail; slow-test DIR lists the real medium
- [x] `mdvtool info/create/repair/extract/inject`: logical or physical
      sector addressing, data-only or raw 686-byte transfers, automatic
      data-checksum repair on inject
- [x] MDV write path: erase/write pulses commit byte pairs to the tape
      timeline and raw image; ZX8302 TX buffer drains on the 100 kHz
      write head and fires TX IRQ [C: MAME microdrv.cpp/zx8302.cpp].
      Unit-tested at machine/chip level; ROM-level SAVE/FORMAT is not
      currently exercised by the slow suite [TBD]

## M-E — Accuracy (DONE)
- [x] Optional deterministic DRAM contention model
      (`QLMachine(ram_contention=0.5)`): RAM-only, display-gated
      wait states; default 0.0 keeps the original timing calibration
      [S: exact stolen ratio is a calibration factor]
- [x] Opt-in bit-accurate mode (`QLMachine(bit_accurate=True)`): BAUDX4
      IPC link clocking and 100 kHz dual-track MDV bit shifters
      [C: pin timings; S: exact phase/IRQ calibration]

## Conventions
- Python 3, stdlib-only core and tests; pygame optional.
- ROM/disk images may be committed for development (README policy;
  presumed abandonware); md5-verify all ROMs. Minerva 1.98a1 (GPL
  freeware) is bundled at `roms/Minerva_1.98a1.bin`
  (provenance in `roms/ROM_README.md`).
- No wrapping MAME/other emulators: they are used as port-semantics
  documentation sources only.
- [C]/[S]/[TBD] confidence marks in all docs; never guess past TBD.
