# Copyright (c) 2026 Andrew Christison. MIT licence, see LICENSE.
"""Tests for the optional ZX8301/CPU RAM contention model [S]."""

import unittest

from ql.sys.contention import BusContention
from ql.sys.qlbus import QLMachine


class _FakeCPU:
    def __init__(self):
        self.cycles = 0


class TestBusContention(unittest.TestCase):
    def test_rejects_invalid_fraction(self):
        with self.assertRaises(ValueError):
            BusContention(1.0)
        with self.assertRaises(ValueError):
            BusContention(-0.1)

    def test_ram_access_charges_wait_states(self):
        cpu = _FakeCPU()
        c = BusContention(0.5)
        c.ram_access(cpu)
        self.assertEqual(cpu.cycles, 1)
        self.assertEqual(c.wait_states, 1)
        self.assertEqual(c.accesses, 1)
        c.ram_access(cpu)
        self.assertEqual(cpu.cycles, 2)       # one wait per access at 0.5

    def test_zero_fraction_never_waits(self):
        cpu = _FakeCPU()
        c = BusContention(0.0)
        for _ in range(10):
            c.ram_access(cpu)
        self.assertEqual(cpu.cycles, 0)


class TestMachineContention(unittest.TestCase):
    def test_ram_only_and_display_gated(self):
        m = QLMachine(ram_contention=0.5)
        # Default ZX8301 control has the display on [S].
        self.assertTrue(m.zx8301.display_on)
        m.cpu.cycles = 0
        m.cpu.rd8(0x20000)                    # RAM: 1 bus + 1 wait
        self.assertEqual(m.cpu.cycles, 2)
        m.cpu.rd8(0x0000)                     # ROM: no contention
        m.cpu.rd8(0x18020)                    # I/O: no contention
        self.assertEqual(m.cpu.cycles, 4)
        m.zx8301.write_ctrl(0x02)             # display off
        m.cpu.rd8(0x20001)
        self.assertEqual(m.cpu.cycles, 5)
        self.assertEqual(m.bus_contention.accesses, 2)

    def test_default_machine_has_no_wait_states(self):
        m = QLMachine()
        m.cpu.cycles = 0
        m.cpu.rd8(0x20000)
        m.cpu.wr8(0x20001, 0x12)
        self.assertEqual(m.cpu.cycles, 2)


class TestPinnedTimingConstants(unittest.TestCase):
    """S6 calibration pin: hardware-derived time base and contention
    fraction (provenance in ql/sys/contention.py)."""

    def test_time_base_constants(self):
        from ql.sys.contention import (SLOT_CYCLES, SLOTS_PER_FRAME,
                                      CPU_SLOTS_PER_FRAME_PAL,
                                      STOLEN_FRACTION_PAL)
        self.assertEqual(SLOT_CYCLES, 4)               # 68008 bus cycle [C]
        self.assertEqual(SLOTS_PER_FRAME, 37500)       # 150000 clk / 4 [C]
        # 256 visible lines x 24 free slots + 56 blank lines x 96 [S]
        self.assertEqual(CPU_SLOTS_PER_FRAME_PAL, 11520)
        self.assertAlmostEqual(STOLEN_FRACTION_PAL, 1 - 11520 / 37500,
                               places=6)

    def test_legacy_frame_budget_unchanged(self):
        # Conformance mode keeps the historical 150000 core units/frame.
        from ql.sys.qlbus import CYCLES_PER_FRAME
        m = QLMachine()
        self.assertEqual(CYCLES_PER_FRAME, 150000)
        c0 = m.cpu.cycles
        m.run_frame()
        delta = m.cpu.cycles - c0
        self.assertGreaterEqual(delta, 150000)
        self.assertLess(delta, 152000)        # + one 1000-unit chunk overrun
        self.assertEqual(m.bus_contention.wait_states, 0)

    def test_realtime_frame_budget_is_hardware_slots(self):
        m = QLMachine(realtime=True)
        self.assertAlmostEqual(m.bus_contention.stolen_fraction,
                               1 - 11520 / 37500, places=6)
        c0 = m.cpu.cycles
        m.run_frame()
        delta = m.cpu.cycles - c0
        self.assertGreaterEqual(delta, 37500)
        self.assertLess(delta, 38600)
        # display is on by default -> the ZX8301 steals RAM slots [S]
        # (f=0.6928 -> f/(1-f) ~ 2.26 wait states per RAM access)
        m.cpu.rd8(0x20000)
        self.assertGreaterEqual(m.bus_contention.wait_states, 1)

    def test_realtime_rtc_runs_on_7_5mhz_clocks(self):
        m = QLMachine(realtime=True)
        rtc0 = m.zx8302.rtc
        m.run(60)                              # 60 frames = 1.2 s [C]
        self.assertGreaterEqual(m.zx8302.rtc - rtc0, 1)
        self.assertLessEqual(m.zx8302.rtc - rtc0, 2)

    def test_realtime_contention_gated_by_display(self):
        m = QLMachine(realtime=True)
        m.cpu.rd8(0x20000)                     # RAM, display on
        w0 = m.bus_contention.wait_states
        self.assertGreater(w0, 0)
        m.zx8301.write_ctrl(0x02)              # display off
        m.cpu.rd8(0x20001)
        self.assertEqual(m.bus_contention.wait_states, w0)


if __name__ == '__main__':
    unittest.main()
