# Copyright (c) 2026 Andrew Christison. MIT licence, see LICENSE.
"""Tests for the opt-in bit-accurate link/MDV clocking [S]."""

import unittest

from ql.chips.zx8302 import ZX8302, MODE_MDV
from ql.ipc.ipc8049 import IPC8049
from ql.sys.mdv import Microdrive, MicrodriveCartridge, PAIR_CYCLES, build_sector
from ql.sys.qlbus import QLMachine


class _Clock:
    def __init__(self):
        self.cycles = 0


class TestBitClock(unittest.TestCase):
    def test_link_bits_delivered_on_baud_clock(self):
        clk = _Clock()
        zx = ZX8302()
        zx.bit_accurate = True
        zx.cycles_fn = lambda: clk.cycles
        ipc = IPC8049(mixer=None)
        zx.ipc = ipc
        # 19200 baud * 4 oversampling -> 97.7 cycles/bit [C].
        period = zx._link_period()
        for _ in range(4):
            zx.write_reg(0x03, 0x02)  # one data-1 bit
        self.assertEqual(ipc.bit_count, 0)
        clk.cycles = period * 3
        zx.advance(0, 7_500_000)
        self.assertEqual(ipc.bit_count, 3)
        self.assertEqual(ipc.busy, 2)
        clk.cycles = period * 4
        zx.advance(0, 7_500_000)
        self.assertEqual(ipc.bit_count, 4)
        self.assertEqual(ipc.busy, 0)

    def test_mdv_bit_shifters_and_rx_irq(self):
        zx = ZX8302()
        zx.bit_accurate = True
        cart = MicrodriveCartridge(build_sector(number=3, name='bits'))
        mdv = Microdrive(cart, bit_accurate=True)
        zx.mdv = mdv
        zx._wire_mdv()
        zx.write_reg(0x21, 0x10)  # unmask interface IRQ
        zx.write_reg(0x20, 0x03)  # select clock high
        zx.write_reg(0x20, 0x01)  # motor on
        self.assertEqual(mdv.read_track(1), cart.data[0])
        for _ in range(8):
            mdv.advance(PAIR_CYCLES / 8.0)
        self.assertEqual(zx.mdv_shift, [cart.data[0], cart.data[1]])
        self.assertTrue(zx.mdv_rxrd)
        self.assertEqual(zx.read_reg(0x22), cart.data[0])
        self.assertEqual(zx.read_reg(0x23), cart.data[1])
        self.assertFalse(zx.mdv_rxrd)
        zx.write_reg(0x20, 0x03)            # re-arm clears the shifters
        self.assertEqual(zx.mdv_shift, [0x00, 0x00])

    def test_bit_accurate_write_commits_pair(self):
        zx = ZX8302()
        zx.bit_accurate = True
        cart = MicrodriveCartridge(build_sector(number=5, name='w'))
        mdv = Microdrive(cart, bit_accurate=True)
        zx.mdv = mdv
        zx._wire_mdv()
        zx.write_reg(0x02, MODE_MDV << 3)
        zx.write_reg(0x20, 0x03)
        zx.write_reg(0x20, 0x01)
        zx.write_reg(0x20, 0x05)
        zx.write_reg(0x22, 0xA5)
        zx.write_reg(0x22, 0x5A)
        self.assertTrue(zx.status & 0x02)
        for _ in range(8):
            mdv.advance(PAIR_CYCLES / 8.0)
        self.assertEqual(cart.data[0:2], b'\xA5\x5A')
        self.assertEqual(mdv.tape_left[0], 0xA5)
        self.assertEqual(mdv.tape_right[0], 0x5A)
        self.assertEqual(zx.status & 0x02, 0)

    def test_machine_opt_in_defaults_off(self):
        m = QLMachine()
        self.assertFalse(m.zx8302.bit_accurate)
        self.assertFalse(m.zx8302.mdv.bit_accurate)
        m = QLMachine(bit_accurate=True)
        self.assertTrue(m.zx8302.bit_accurate)
        self.assertTrue(m.zx8302.mdv.bit_accurate)


if __name__ == '__main__':
    unittest.main()
