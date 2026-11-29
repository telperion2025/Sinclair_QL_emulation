# ROADMAP

## M-A — Core (DONE)
- [x] 68008 CPU core, all major instruction groups, exceptions,
      autovectored interrupts (48 unit tests green)
- [x] QL memory map, ZX8302 (RTC/status/IRQ/IPC/MDV regs), ZX8301
      (MODE 4/8 renderer), IPC 8049 functional model, keyboard glue,
      MDV sector model, headless front-end, tracer, mdvtool
- [x] 70 tests green (CPU + machine layers)

## M-B — ROM boot conformance (Phase A COMPLETE 2026-11-28)
- [x] Working ROM: Minerva 1.98a1 **bundled at `roms/Minerva_1.98a1.bin`**
      (GPL freeware; md5 verified 42b8fbd18b0efe5b6c6072929887b053,
      per `roms/ROM_README.md`); the original JS `roms/ql_jm.rom`
      is still unpinned [TBD]
- [x] Boot reaches the SuperBASIC prompt (34 boot frames + 528-frame
      F1-F4 wait + MDV not-found path), screen RAM echoes typed keys
- [x] ROM conformance regression suite: opt-in slow tests
      (`QL_SLOW_TESTS=1`, ROM bundled so they run from a fresh clone),
      all green: typed-key echo, ENTER executes a
      line, SHIFT typing, Ctrl+C queue-switch, CTRL+SPACE break event,
      EDIT recalls a program line (console capture via font reads),
      BEEP drives the IPC speaker (kiso/inso). Fast suite: 173 tests.
- Phase A acceptance run 2026-11-28: 160 fast + 7/7 slow green
      (checked out from HEAD, ~474 s of ROM boots).

## M-C — Interactive
- [ ] pygame front-end display/keyboard loop (code exists, untested
      interactively)
- [x] IPC speaker: functional model verified at ROM level (SuperBASIC
      BEEP sends kiso_cmd/inso_cmd over the 2-wire link, status
      reports ipc..so) [C]; audible waveform generation [TBD]
- Headless `QLMachine.type_line` delivered (milestone 33).

## M-D — Storage
- [x] Sector layout/container pinned (milestone 35); QDOS reads a
      synthesized .mdv through the real bitstream path (milestones
      37/38: DIR, LOAD, boot-from-MDV)
- [x] Machine-level load of a real archive dump (milestone 39):
      `resources/mdv/ABA245.mdv` bundled (md5-pinned);
      `repair_image()` normalises FS-tool dumps on `attach_mdv()`
      (checksums to the ROM law + blank-tail formatting with the
      medium's name/random id); `mdvtool repair`/`info`
- [ ] ROM-level read of a FULL real tape (DIR/LOAD on ABA245.mdv
      through the bitstream path): DEFERRED to milestone 40+. At 6000
      frames the ROM still does not settle on the 255-sector real
      image, although the tape model syncs all 255 sectors and gap
      edges fire - the remaining gap is the ROM serve's sector-accept
      logic on real scattered data, not the bitstream layer
      [S: docs/ql/mdv-format.md]
- [ ] mdvtool sector-level extract/inject (info/create/repair done)
- [ ] MDV write path: SAVE/FORMAT, erase/write pulses (milestones 40+)

## M-E — Accuracy
- [ ] Bus contention model (config knob exists: `QLMachine(contention=)`)
- [ ] Cycle-accurate ZX8302 (bit-clock IPC link, MDV bitstream)

## Conventions
- Python 3, stdlib-only core and tests; pygame optional.
- ROM/disk images may be committed for development (README policy;
  presumed abandonware); md5-verify all ROMs. Minerva 1.98a1 (GPL
  freeware) is bundled at `roms/Minerva_1.98a1.bin`
  (provenance in `roms/ROM_README.md`).
- No wrapping MAME/other emulators: they are used as port-semantics
  documentation sources only.
- [C]/[S]/[TBD] confidence marks in all docs; never guess past TBD.
