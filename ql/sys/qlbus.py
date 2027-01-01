# Copyright (c) 2026 Andrew Christison. MIT licence, see LICENSE.
"""QL bus glue: CPU + memory map + ZX8302 + ZX8301 + IPC + scheduler.

Timing: the 68008 runs at 7.5 MHz [C]; the video frame is 50 Hz [C], so a
frame is 150000 CPU cycles. (The design spec records 37500 as a quarter-
frame scheduler tick option [S]; both are configurable here.) The RTC
counts one second per 7.5M cycles [C].
"""

import time

from ql.m68k.core import CPU
from ql.sys.memorymap import MemoryMap, RAM_BASE
from ql.chips.zx8302 import (ZX8302, INT_FRAME, INT_EXTERNAL, INT_GAP,
                             INT_INTERFACE, INT_TRANSMIT, MASK_GAP,
                             MASK_INTERFACE, MASK_TRANSMIT)
from ql.chips.zx8301 import ZX8301
from ql.ipc.ipc8049 import IPC8049
from ql.sys.keyboard import Keyboard
from ql.sys.contention import (BusContention, SLOT_CYCLES, SLOTS_PER_FRAME,
                              STOLEN_FRACTION_PAL)
from ql.audio.mixer import SAMPLES_PER_FRAME

CPU_HZ = 7_500_000
FRAME_HZ = 50
CYCLES_PER_FRAME = CPU_HZ // FRAME_HZ          # 150000 clocks per 50Hz frame [C]
# The core counts 4-clock bus slots (one per byte access), so the real CPU
# bus budget is SLOTS_PER_FRAME = 37500 slots/frame [C]. The legacy
# default below keeps the conformance-suite budget at 150000 core units
# per frame (4x the real bus-slot count) so existing ROM-conformance tests
# are unchanged; ``realtime=True`` pins the hardware budget instead
# (spec S6 calibration, see ql/sys/contention.py for provenance).


class QLMachine:
    def __init__(self, contention=1.0, ram_contention=None,
                 bit_accurate=False, realtime=False):
        self.realtime = realtime
        if ram_contention is None:
            ram_contention = STOLEN_FRACTION_PAL if realtime else 0.0
        self.zx8302 = ZX8302()
        self.zx8302.bit_accurate = bit_accurate
        self.zx8302.cycles_fn = lambda: self.cpu.cycles
        self.zx8302.on_irq_change = self._update_ipl
        self.bus = MemoryMap(self.zx8302)
        self.cpu = CPU(self.bus)
        self.bus.cpu = self.cpu
        self.zx8301 = ZX8301(self.bus.ram)
        # ``contention`` scales the frame budget (legacy speed knob);
        # ``ram_contention`` is the DRAM wait-state model [S]; with
        # ``realtime=True`` it defaults to the hardware-pinned
        # STOLEN_FRACTION_PAL (ZX8301 display fetch, PAL).
        self.contention = contention
        self.bus_contention = BusContention(ram_contention, self.zx8301)
        self.bus.on_ram_access = self.bus_contention.ram_access
        self.ipc = IPC8049(self.zx8302)
        self.audio = self.ipc.sound     # IPC piezo waveform renderer [C/S]
        self.audio_chunk = b''          # one 50 Hz frame of 8-bit mono [S]
        self.zx8302.ipc = self.ipc
        self.zx8302.on_vdctrl = self.zx8301.write_ctrl
        # A Microdrive drive is always present, with no cartridge
        # inserted [S: the real machine's drive electronics and gap
        # detector exist without a medium; mdv1_ opens must fail with
        # 'not found' rather than hang the 0x18020 select chain].
        from ql.sys.mdv import Microdrive
        self.zx8302.mdv = Microdrive(None, bit_accurate=self.zx8302.bit_accurate)
        self.zx8302.mdv.cycles_fn = lambda: self.cpu.cycles
        self.keyboard = Keyboard(self.ipc)
        self.frames = 0
        self._trace = None

    # ------------------------------------------------------------- MDV
    def attach_mdv(self, data, repair=True, splice=None):
        """Insert a .mdv cartridge image (raw bytes, 255 x 686) into
        drive 1 [C: container format pinned in ql/sys/mdv.py]. Replaces
        the empty drive attached at construction. The ROM sees the
        cartridge through the ZX8302 MDV data registers (0x18022 /
        0x18023) once it selects the drive via the pc_mctrl chain.

        repair=True (default) rewrites block-header/data checksums to
        the ROM law on load, so archive dumps written by FS-level tools
        (which keep stale format-time checksums) still read through the
        ROM's verified bitstream path [S: docs/ql/mdv-format.md FS-tool
        caveat, verified on ABA245.mdv]. Pass repair=False for a raw
        sector-exact image. splice=(first_pair, end_pair) marks the
        tape loop's physical splice: those pairs stay erased forever
        [C: md/formt.asm fails a format with no bad sector]."""
        from ql.sys.mdv import MicrodriveCartridge, Microdrive, repair_image
        if not isinstance(data, MicrodriveCartridge):
            if repair:
                data, _ = repair_image(data)
            cart = MicrodriveCartridge(data)
        else:
            cart = data
        self.zx8302.mdv = Microdrive(cart, bit_accurate=self.zx8302.bit_accurate,
                                     splice=splice)
        self.zx8302.mdv.cycles_fn = lambda: self.cpu.cycles

    def detach_mdv(self):
        """Remove the cartridge (drive electronics remain)."""
        from ql.sys.mdv import Microdrive
        self.zx8302.mdv = Microdrive(None, bit_accurate=self.zx8302.bit_accurate)

    # ------------------------------------------------------------- ROM
    def load_rom(self, data):
        if len(data) not in (0x4000, 0xC000):
            raise ValueError('ROM must be 0x4000 or 0xC000 bytes')
        self.bus.load_rom(data)

    # ------------------------------------------------------------- run
    def frame_irq(self):
        self.zx8302.raise_irq(INT_FRAME)

    def _update_ipl(self):
        # All ZX8302 interrupts reach the CPU at level 2 (autovector 26)
        # [C: MAME asserts one IPL line for the chip]. FRAME and EXTERNAL
        # are always enabled; transmit/interface/gap are gated by the
        # masks written to $18021 bits 7-5 [C: int2.asm + MAME].
        p = self.zx8302.irq_pending
        m = self.zx8302.irq_mask
        active = 0
        if (p & (INT_FRAME | INT_EXTERNAL)
                or (p & INT_TRANSMIT and m & MASK_TRANSMIT)
                or (p & INT_INTERFACE and m & MASK_INTERFACE)
                or (p & INT_GAP and m & MASK_GAP)):
            active = 2
        self.cpu.pending_ipl = active

    def run_frame(self):
        """Run one 50Hz frame of CPU cycles, then fire the frame IRQ.

        The frame interrupt is raised AFTER the budget is spent, matching
        the VSYNC-at-frame-end model; the CPU services it on the first
        step of the next frame (step() polls pending_ipl before every
        instruction). The chunked inner loop (1000 cycles at a time) is
        the hook point for the tracer and lets _update_ipl latch newly
        asserted device IRQs without a per-instruction callback cost.
        """
        budget_t = int(CYCLES_PER_FRAME * self.contention)   # clocks [C]
        # CPU budget in core units (bus slots): realtime uses the real
        # 37500 slots/frame; the legacy conformance mode uses budget_t
        # directly (documented 4x bus-slot inflation, keeps the existing
        # ROM-conformance calibration unchanged).
        budget = int(SLOTS_PER_FRAME * self.contention) if self.realtime \
            else budget_t
        self._update_ipl()
        target = self.cpu.cycles + budget
        while self.cpu.cycles < target:
            self.cpu.run(min(1000, target - self.cpu.cycles))
            if self._trace is not None:
                self._trace(self.cpu)
            if self.zx8302.mdv is not None:
                self.zx8302.mdv.sync()     # tape time + gap interrupts
            self._update_ipl()
        self.frame_irq()
        # Peripherals (RTC, serial, IPC link) run on the 7.5 MHz clock, so
        # they always get the budget in clocks [C].
        self.zx8302.advance(budget_t, CPU_HZ)
        self.ipc.advance()                # 50 Hz keyboard autorepeat tick
        # The IPC speaker is driven by its own timer, not by the 68008
        # clock; one frame of samples is rendered here for the frontend.
        self.audio_chunk = self.audio.render(SAMPLES_PER_FRAME)
        self.frames += 1
        self.zx8301.next_frame()          # hardware flash phase (MODE 8)
        return self.zx8301.render()

    def run(self, frames):
        for _ in range(frames):
            self.run_frame()

    # ------------------------------------------------------ typed input
    def type_line(self, text, enter=True, settle=60,
                  dwell=4, gap=4):
        """Type a whole line of host text at the ROM, one character per
        keydef, advancing frames between characters. This is the ONLY
        safe way to type multi-character text headlessly: the IPC
        keydef buffer is 7 deep and the ROM consumes one keydef per
        frame poll [C: Minerva m/inc/ipcmd count is 3 bits], so
        queueing more than 7 characters without running frames drops
        the oldest (drop-oldest is correct 8049 behaviour, but it
        silently truncates the FRONT of the line). The pygame
        front-end does not need this: its frame loop advances frames
        between host key events."""
        for ch in text:
            self.keyboard.type_char(ch)
            self.run(dwell)
            self.run(gap)
        if enter:
            self.keyboard.key_down('ENTER')
            self.run(dwell)
            self.keyboard.key_up('ENTER')
            self.run(gap)
            self.run(settle)

    def screenshot_ppm(self, path):
        w, h, fb = self.zx8301.render()
        with open(path, 'wb') as f:
            f.write(b'P6\n%d %d\n255\n' % (w, h))
            f.write(fb)

    # ------------------------------------------------------------- boot
    def boot(self):
        if not self.bus.rom_loaded:
            raise RuntimeError(
                'No ROM loaded. Place your QL ROM at roms/ql_jm.rom '
                '(never committed to git) - see roms/ROM_README.md')
        self.cpu.reset()
        self.zx8302.set_rtc_from_host()
