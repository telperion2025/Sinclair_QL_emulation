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
ROM-conformance timing calibration is unchanged; use 0.5 for the usual
active-display estimate [S].
"""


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
