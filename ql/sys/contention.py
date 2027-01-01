# Copyright (c) 2026 Andrew Christison. MIT licence, see LICENSE.
"""ZX8301/CPU RAM bus contention model. [S]

The 68008 and the ZX8301 display shifter share the 128 KB DRAM. During
active display the shifter steals roughly half the bus slots; the exact
ratio is a calibration factor rather than a pinable hardware constant
[design-spec S4.2: common lore ~50%]. The model here is deterministic:
every RAM access accrues a fractional wait-state debt, and when the debt
crosses one slot the CPU is charged one extra cycle.

ROM and I/O accesses are NOT contended [S]: only the DRAM bank is. When
``display_only`` is set (the default), contention stops while the ZX8301
display is switched off, which is the state software uses for fast RAM
copies.

The model is opt-in (``QLMachine(ram_contention=0.0)``) so the existing
ROM-conformance timing calibration is unchanged. The pinned active-display
value is ``STOLEN_FRACTION_PAL`` below, derived from the hardware slot
model (not the old ~0.5 lore guess); ``QLMachine(realtime=True)`` uses it
by default.
"""

# --- Pinned hardware constants (spec S6 calibration) ---------------------
# Time base: the 68008 bus cycle is 4 clocks [C], and the core counts one
# unit per byte access, so core "cycles" are 4-clock bus slots. A PAL
# frame is 7.5 MHz / 50 Hz = 150000 clocks = 37500 slots [C].
SLOT_CYCLES = 4                            # clocks per 68008 bus slot [C]
CPU_HZ = 7_500_000
FRAME_HZ = 50
SLOTS_PER_FRAME = CPU_HZ // FRAME_HZ // SLOT_CYCLES      # 37500 [C]

# ZX8301 display-fetch model [S: MiSTer QL_MiSTer rtl/ql_timing.sv,
# Marcel Kilgus / Daniele Terdina]: each display line is 40 chunks of 12
# clocks (= 480 clocks = 120 slots; 312 lines x 480 = 149760 ~ 150000
# clocks/frame). On the 256 visible lines the ZX8301 is busy 32 of 40
# chunks; on the 56 blanking lines 8 of 40 (DRAM refresh). The CPU can
# only start a RAM access in a free chunk. Cross-validated against a real
# QL by sQLux (SinclairQL/sQLux PR #105/#114, jegayon: 32/8 busy chunks
# measured line-by-line on hardware; timing tests match real QL within
# 1-2 %: copy RAM 354/354, read 530/530, write 510/510 blocks/10 s).
CHUNK_CYCLES = 12                          # clocks per line chunk [S]
CHUNKS_PER_LINE = 40
BUSY_CHUNKS_VISIBLE = 32                   # ZX8301 busy chunks, visible line [S]
BUSY_CHUNKS_BLANK = 8                      # ... blanking line (refresh) [S]
LINES_PER_FRAME_PAL = 312
VISIBLE_LINES_PAL = 256

_CPU_SLOTS_VISIBLE = VISIBLE_LINES_PAL * (CHUNKS_PER_LINE - BUSY_CHUNKS_VISIBLE) * CHUNK_CYCLES // SLOT_CYCLES   # 24/line -> 6144
_CPU_SLOTS_BLANK = (LINES_PER_FRAME_PAL - VISIBLE_LINES_PAL) * (CHUNKS_PER_LINE - BUSY_CHUNKS_BLANK) * CHUNK_CYCLES // SLOT_CYCLES  # 96/line -> 5376
CPU_SLOTS_PER_FRAME_PAL = _CPU_SLOTS_VISIBLE + _CPU_SLOTS_BLANK          # 11520
#: Stolen fraction of bus slots while the display is on, PAL mode 4/8
#: (both screens are 32 KB, so the fetch rate is mode-independent) [S].
STOLEN_FRACTION_PAL = 1.0 - CPU_SLOTS_PER_FRAME_PAL / SLOTS_PER_FRAME    # ~0.6928


class BusContention:
    """Charge deterministic wait states on contended RAM accesses."""

    RAM_BASE = 0x20000
    RAM_SIZE = 0x20000

    def __init__(self, stolen_fraction=0.0, zx8301=None, display_only=True):
        if not 0.0 <= stolen_fraction < 1.0:
            raise ValueError('stolen_fraction must be in [0, 1)')
        self.stolen_fraction = stolen_fraction
        self.zx8301 = zx8301
        self.display_only = display_only
        self.accesses = 0
        self.wait_states = 0
        self._debt = 0.0

    def enabled(self):
        """Contention applies only while the display is active [S]."""
        if self.stolen_fraction <= 0.0:
            return False
        if self.display_only and self.zx8301 is not None \
                and not self.zx8301.display_on:
            return False
        return True

    def ram_access(self, cpu):
        """Call from the memory map for each 68008 RAM bus cycle."""
        self.accesses += 1
        if not self.enabled():
            return
        # A stolen fraction f means the CPU gets (1-f) of the slots:
        # wait states per CPU access = f / (1-f) (f=0.5 -> one wait).
        self._debt += self.stolen_fraction / (1.0 - self.stolen_fraction)
        while self._debt >= 1.0:
            self._debt -= 1.0
            cpu.cycles += 1                  # one stolen 4-cycle bus slot [S]
            self.wait_states += 1

    def reset(self):
        self.accesses = 0
        self.wait_states = 0
        self._debt = 0.0
