# ROADMAP

> Status sync 2026-12-01: M-A through M-E are COMPLETE, matching the
> README status table. Fast suite: 231 tests green (11 skips = opt-in
> slow/pygame); ROM conformance suite runs with `QL_SLOW_TESTS=1`
> (nightly CI via `.github/workflows/slow-tests.yml`, PR #3). Remaining
> open items are the remaining accuracy residual (per-instruction
> internal cycles) and the human pygame shakedown (checklist in
> README.md "Shakedown checklist"), noted under M-C/M-E below.

## M-A — Core (DONE)
- [x] 68008 CPU core, all major instruction groups, exceptions,
      autovectored interrupts (48 unit tests green)
- [x] QL memory map, ZX8302 (RTC/status/IRQ/IPC/MDV regs), ZX8301
      (MODE 4/8 renderer), IPC 8049 functional model, keyboard glue,
      MDV sector model, headless front-end, tracer, mdvtool
- [x] 70 tests green (CPU + machine layers)

## M-B — ROM boot conformance (Phase A COMPLETE 2026-11-28)
- [x] Working ROM: Minerva 1.98a1 (GPL freeware) **bundled at
      `roms/Minerva_1.98a1.bin`**, md5 verified
      42b8fbd18b0efe5b6c6072929887b053, pinned in `ql/sys/rom.py`
      KNOWN_ROMS (PR #1, per `roms/ROM_README.md`); the original JS
      `roms/ql_jm.rom` is still unpinned [TBD]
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
      reports ipc..so) [C]; audible waveform generation DONE
      (milestone 41): ql.audio/mixer.py renders the IPCOM sound
      parameters as a deterministic square wave (8-bit unsigned mono
      at 44100 Hz, one chunk per 50 Hz frame), the pygame front-end
      queues each frame to pygame.mixer (missing/failing mixer runs
      silent), and a slow ROM test proves BEEP 100,60 sounds the
      speaker and bare BEEP kills it [C]
- Headless `QLMachine.type_line` delivered (milestone 33).

## M-D — Storage (DONE)
- [x] Sector layout/container pinned (milestone 35); QDOS reads a
      synthesized .mdv through the real bitstream path — md_serve →
      md_sectr → md_read — `dir mdv1_` lists files (milestone 37, slow
      test `TestMinervaMDVRead`) and the ROM boots FROM MDV (milestone
      38, `test_boot_file_executes`)
- [x] Real archive dump bundled (`resources/mdv/ABA245.mdv`, md5-pinned,
      provenance in `resources/mdv/README.md`); `repair_image()`
      normalises FS-tool dumps on `attach_mdv()` (0x0FFA header seed +
      block/data checksums to the ROM law, blank tail formatted with the
      medium's own name+random id) — after repair all 255 sectors are
      ROM-valid and the slow test
      `TestMinervaMDVRead.test_dir_real_dump_lists_files` lists
      `ABA_2.45`, `clone`, `Abacus` at the prompt (milestone 39 + the
      2026-11-29 completeness pass; the earlier "ROM does not settle"
      deferral is RESOLVED — see docs/ql/mdv-format.md and
      screenshots/04-mdv-dir.png)
- [x] MDV write path: erase/write pulses commit byte pairs to the tape
      timeline (`MicrodriveCartridge.write_pair`); `mdvtool` does
      create/inspect/repair plus sector-level extract/inject (logical or
      physical addressing, data-only or raw; inject rewrites the data
      checksum), covered by `test_mdvtool.py`
- [x] ROM-level SAVE exercised end to end (milestone 43): map + dir +
      file-data sectors all land ROM-valid, the ROM's own post-write
      verify passes (no 'bad or changed medium'), DIR lists the file

## Milestone 43 — ROM-level MDV write path (DONE 2026-12-05)
- [x] QDOS `SAVE mdv1_x` drives the real bitstream write path (erase
      pulse, TX byte pairs -> tape -> image); rewritten map/dir/data
      sectors carry ROM-valid checksums, the ROM's in-command verify
      passes and `DIR mdv1_` lists the new file
      (slow test `TestMinervaMDVWrite.test_save_writes_valid_dir_and_lists_file`)
- [x] Write-phase fixes in ql/sys/mdv.py + ql/chips/zx8302.py: write-on
      phase snap to the block boundary (core timing is approximate, so the
      ROM's tuned erase delay lands the head early), TX queue drain on
      write-off (no dropped tail pair), no dropped pairs on a full drive
      buffer, no stray writes into the inter-record gap. Traced at pair
      level: each sector write is exactly 269 pairs at sector pairs
      49-317, block preamble/sync/header/checksum land on the image
      bytes the ROM's reader expects, and the read-back verify passes.
- [x] Root cause of the 'bad or changed medium' residual [C: Minerva
      dd/mdvbu.asm new_sect + md/serve.asm]: build_qdos_image marked
      map entries beyond the medium's capacity st_free instead of
      st_bad (a real FORMAT marks unseen sectors $ff, md/formt.asm
      chk_bad). The ROM's allocator scans the map DOWN from entry 254,
      so it picked a phantom sector past the tape end; the pended
      data-block write could never be serviced and each sector-0 pass
      incremented the map fail counter until err_fe. Fixed in
      build_qdos_image (map tail now st_bad; regression tests in
      TestBuildQdosImage). The real-tape-rate (S6) variant was tested
      and ruled out — it changed nothing.

## Milestone 44 — ROM-level FORMAT (DONE 2026-12-05)
- [x] Tape-loop splice model: `Microdrive(splice=(a,b))` /
      `QLMachine.attach_mdv(..., splice=...)` keeps the pair range
      erased forever; md/formt.asm fails a format whose map has no bad
      sector, so a blank tape needs one [C: real cartridges have a
      splice]
- [x] `build_blank_image(n_sectors)` factory-blank cartridge (attach
      with repair=False)
- [x] Write-on phase anchors generalised for FORMAT: write-ons toggle
      between sector-boundary (md_wblok header) and block-start pair 49
      (md_wblok long block / md_write), because FORMAT writes header+block
      per sector with no reads in between; a sector-header read back
      (flag 0xFF delivered at pair 6) resets the anchor to block for
      SAVE-style writes. First write after a long erase (whole tape
      erased) is anchored to a sector boundary
- [x] `format mdv1_testfmt` on a blank 254-sector cartridge succeeds
      through md/formt.asm: 256 headers + long blocks written, verified
      twice (md_veril), map + empty directory written; ROM reports
      '249/253 sectors' (slow test TestMinervaMDVFormat, 415 s, also
      checks the image: >=200 valid headers, splice grids blank, map
      sector with st_map entry + >=200 st_free + >=1 st_bad, DIR lists
      the medium). SAVE regression test still green alongside it.
- Note: format-time embedded block-header checksums on st_free blocks
      are 0x1000, not the 0x0F0F+file+block law — verified against the
      ROM's own TX byte stream (Minerva wdcs macro quirk); the ROM never
      checks them (free sectors are only read via md_veril's long block)
- [x] Freeware game boots and plays from a real .mdv (milestone 45):
      `resources/mdv/SPACEINV.MDV` (PD Space Invaders, md5-pinned,
      provenance in `resources/mdv/README.md`) autoboots via
      `mdv1_boot` at reset; slow test `TestMinervaMDVGame` asserts the
      game screen appears, animates and responds to injected keys
      (SPACE to fire, score rises), artifact screenshots/05-spaceinv.png

## Milestone 45 — Boot a freeware game from MDV (DONE 2026-12-05)
- [x] Bundled `resources/mdv/SPACEINV.MDV` (255 x 686, md5
      `219c900ca3efaec77d51a39f881cd797`): PD Space Invaders from
      Neal Card's vDrive freeware collection on the Sinclair QL
      Homepage (archive.org item `SinclairQLHomepage`,
      `vdrive/SPACEINV.MDV`); files `boot`, `obj_heyYOU`,
      `instruct_doc`
- [x] Minerva autoboots `mdv1_boot` at reset when present [C:
      sb/start.asm mdv1_boot open]: attach + boot starts the game
      through the real bitstream read path — no emulator changes
      needed beyond the milestone 39 read path
- [x] Slow test `TestMinervaMDVGame.test_spaceinv_autoboots_and_plays`:
      polls until the 256x256 play field is on screen (nonblack pixel
      count in the field range, not the boot banner/title flash),
      responds to SPACE (render digest changes; observed in experiments
      SCORE 00000 -> 240), keeps animating mid-run without hanging;
      screenshot artifact `screenshots/05-spaceinv.png`
- [x] "correct speed" calibration DONE 2026-12-05 (spec S6): contention
      factor pinned to `STOLEN_FRACTION_PAL = 1 - 11520/37500 (~0.6928)`
      from the ZX8301 line model (see M-E); `QLMachine(realtime=True)`
      pins the full real-time base (37500 bus slots/frame)

## Milestone 42 — 68000 core conformance suite (DONE 2026-12-01)
- [x] Adopted SingleStepTests/680x0 (CC0, 1,000,060 real-68000
      single-instruction JSON tests); runner `ql/tools/m68k_suite.py`
      (nightly CI in `slow-tests.yml`, capped subset + failure budget)
- [x] 99.9% of non-exception tests pass; residual = 68008-vs-68000
      fault-frame diffs on exception tests (skipped by the runner) plus
      CHK N-flag / CMPM-same-reg / 2 ASL.b anomalies
- [x] Bugs found+fixed in `ql/m68k/core.py`, all with regression tests in
      `TestSuiteRegressions`: ABCD/SBCD EA-mode decode (0/1, not 0/4) and
      the hardware BCD formula (incl. V), NBCD formula, ADDX/ABCD/CMPM
      source-first -(An) order and same-An double step, A7 byte step 2,
      ASR C for count>width, ROXR ring math, ROX count-0 C:=X, CMP/CMPI/
      CMPM/CMPA leave X alone, X:=C on ADD/SUB, LINK pushes decremented
      SP when An==A7, odd-PC instruction fetch faults (vector 3)

## M-E — Accuracy (DONE as opt-in knobs; calibration DONE 2026-12-05)
- [x] Bus contention model: `ql/sys/contention.py` +
      `QLMachine(ram_contention=...)` display-gated DRAM wait states
      [S], tests in `test_contention.py` (added 2026-11-29)
- [x] Benchmark-pinned calibration of the contention factor (spec S6,
      2026-12-05): `STOLEN_FRACTION_PAL = 1 - 11520/37500 ~ 0.6928` [S],
      derived from the ZX8301 line timing — 40 chunks x 12 clocks per
      line, busy 32/40 chunks on the 256 visible lines and 8/40 on the
      56 blanking lines of a 312-line PAL frame (MiSTer QL_MiSTer
      `rtl/ql_timing.sv`; cross-validated on a real QL by sQLux PR
      #105/#114, timing tests match within 1-2 %). Time base pinned:
      `SLOT_CYCLES=4`, `SLOTS_PER_FRAME=37500` (150000 clocks / 4).
      `QLMachine(realtime=True)` runs the real 37500-slots/frame budget
      with this contention; legacy conformance mode keeps 150000
      core units/frame (documented 4x bus-slot inflation) so existing
      ROM-conformance tests are unchanged. Validated end to end by slow
      benchmark `TestMinervaSpeedCalibration` (SuperBASIC FOR/NEXT loop;
      measured steps/frame ratio ~0.15 vs fully-RAM-bound bound 0.077).
      Tests: `TestPinnedTimingConstants` in `test_contention.py`
- [x] Cycle-accurate option: `QLMachine(bit_accurate=True)` enables
      BAUDX4 IPC link timing and 100 kHz dual-track MDV bit shifters
      [C/S], tests in `test_bit_accurate.py` (added 2026-11-29);
      both default off to preserve the fast calibration
- [ ] Per-instruction internal-cycle timing in the m68k core (currently
      bus slots only) remains the accuracy residual [TBD]

## Conventions
- Python 3, stdlib-only core and tests; pygame optional.
- ROM/cartridge images may be committed when provenance and md5 are
  documented (roms/ROM_README.md, resources/mdv/README.md); verify
  md5s on restore.
- No wrapping MAME/other emulators: they are used as port-semantics
  documentation sources only.
- [C]/[S]/[TBD] confidence marks in all docs; never guess past TBD.
