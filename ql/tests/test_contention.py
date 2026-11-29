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


if __name__ == '__main__':
    unittest.main()
