"""Machine-layer tests: memory map, ZX8302, ZX8301, glue. stdlib unittest."""

import unittest

from ql.sys.memorymap import MemoryMap, ROM_SIZE, RAM_BASE, IO_BASE
from ql.chips.zx8302 import (ZX8302, INT_FRAME, MASK_FRAME, INT_TRANSMIT,
                             MASK_TRANSMIT, INT_GAP)
from ql.chips.zx8301 import ZX8301, ROW_BYTES, MODE4_W, MODE4_H
from ql.ipc.ipc8049 import IPC8049
from ql.sys.mdv import MicrodriveCartridge, Microdrive, SECTOR_BYTES
from ql.sys.qlbus import QLMachine, CYCLES_PER_FRAME
from ql.m68k.core import CPU


class TestMemoryMap(unittest.TestCase):
    def setUp(self):
        self.zx = ZX8302()
        self.mm = MemoryMap(self.zx)

    def test_rom_mirror_and_ram(self):
        self.mm.load_rom(b'\xAB' * ROM_SIZE)
        self.mm.ram[0] = 0x11
        self.assertEqual(self.mm.read8(0x0000), 0xAB)
        self.assertEqual(self.mm.read8(0x4000), 0xAB)       # mirror
        self.assertEqual(self.mm.read8(0x10000), 0xAB)      # ROM mirror
        self.assertEqual(self.mm.read8(RAM_BASE), 0x11)
        self.mm.write8(RAM_BASE, 0x22)
        self.assertEqual(self.mm.ram[0], 0x22)

    def test_rom_write_is_noop(self):
        self.mm.write8(0x0000, 0xFF)
        self.assertEqual(self.mm.read8(0x0000), 0x00)      # ROM empty

    def test_open_bus(self):
        self.assertEqual(self.mm.read8(0x80000), 0x00)

    def test_io_write_reaches_zx8302(self):
        self.mm.write8(IO_BASE + 0x21, 0x00)
        # masks cleared, nothing pending: no crash, mask updated
        self.assertEqual(self.zx.irq_mask, 0x00)


class TestZX8302(unittest.TestCase):
    def test_rtc_read_be(self):
        zx = ZX8302()
        zx.rtc = 0x01020304
        self.assertEqual([zx.read_reg(o) for o in range(4)],
                         [0x01, 0x02, 0x03, 0x04])

    def test_irq_status_pending_only(self):
        # Real chip: read returns ONLY the pending bits 4-0; the mask bits
        # 7-5 are write-only. [C: MAME zx8302.cpp irq_status_r]
        zx = ZX8302()
        zx.irq_mask = 0xE0
        zx.raise_irq(INT_FRAME)
        self.assertEqual(zx.read_reg(0x21), INT_FRAME)
        self.assertEqual(zx.irq_mask, 0xE0)       # read must not disturb mask

    def test_irq_ack_clears(self):
        # MAME irq_acknowledge_w: mask = val & 0xe0; pending &= ~(val & 0x1f)
        # i.e. writing a ONE in bits 4-0 CLEARS that pending interrupt.
        zx = ZX8302()
        zx.raise_irq(INT_FRAME | INT_TRANSMIT)
        zx.write_reg(0x21, MASK_FRAME | 0x04)   # mask frame, clear TRANSMIT
        self.assertEqual(zx.irq_pending, INT_FRAME)
        self.assertEqual(zx.irq_mask, MASK_FRAME)

    def test_rtc_advance(self):
        zx = ZX8302()
        zx.rtc = 0
        zx.advance(7_500_000, 7_500_000)
        self.assertEqual(zx.rtc, 1)

    def test_tx_raises_transmit_irq(self):
        zx = ZX8302()
        seen = []
        zx.tx_sink = seen.append
        zx.tx_byte(0x41)
        self.assertEqual(seen, [0x41])
        self.assertEqual(zx.irq_pending & INT_TRANSMIT, INT_TRANSMIT)


class TestZX8301(unittest.TestCase):
    def make(self):
        ram = bytearray(0x20000)
        return ZX8301(ram), ram

    def test_mode4_render(self):
        zx, ram = self.make()
        zx.write_ctrl(0x00)               # mode 4, on, base 0x20000
        ram[0] = 0b00011011               # pixels 0,1,2,3
        w, h, fb = zx.render()
        self.assertEqual((w, h), (MODE4_W, MODE4_H))
        # pixel 0 = colour 0 (black), pixel 3 = colour 3 (blue)
        p0 = fb[0:3]
        p3 = fb[9:12]
        self.assertEqual(p0, b'\x00\x00\x00')
        self.assertEqual(p3, b'\x00\x00\xff')

    def test_display_off_blank(self):
        zx, _ = self.make()
        zx.write_ctrl(0x02)               # bit1 = off
        w, h, fb = zx.render()
        self.assertEqual(len(fb), MODE4_W * MODE4_H * 3)
        self.assertEqual(fb, b'\x00' * len(fb))

    def test_mode8_base(self):
        zx, _ = self.make()
        zx.write_ctrl(0x08)               # mode 8
        self.assertTrue(zx.mode8)
        zx.write_ctrl(0x88)               # mode 8 + base bit
        self.assertEqual(zx.base, 0x28000)


class TestIPC(unittest.TestCase):
    def test_key_press_queues_byte(self):
        ipc = IPC8049()
        ipc.press('ESC')
        self.assertIn('ESC', ipc.keys)
        ipc.handle(0x20)                  # keyboard read request
        self.assertEqual(ipc.key_queue, [])

    def test_row_mask(self):
        ipc = IPC8049()
        ipc.press('F1')
        self.assertEqual(ipc.read_row(0), 0x01)

    def test_link_sets_rx_full(self):
        zx = ZX8302()
        ipc = IPC8049(zx)
        zx.ipc = ipc
        ipc.send(0x41)
        self.assertEqual(zx.status & 0x04, 0x04)
        self.assertEqual(zx.rx_byte, 0x41)


class TestMachine(unittest.TestCase):
    def fake_rom(self):
        """A 16KB 'ROM' whose reset vector jumps into a small loop."""
        rom = bytearray(ROM_SIZE)
        # reset vectors: SSP=0x7FFF0, PC=0x100
        rom[0x00:0x04] = b'\x00\x07\xff\xf0'
        rom[0x04:0x08] = b'\x00\x00\x01\x00'
        # at 0x100: bra . (0x60FE)
        rom[0x100:0x102] = b'\x60\xfe'
        return bytes(rom)

    def test_boot_and_run_frames(self):
        m = QLMachine()
        m.load_rom(self.fake_rom())
        m.boot()
        self.assertEqual(m.cpu.pc, 0x100)
        m.run(2)
        self.assertEqual(m.cpu.pc, 0x100)          # tight loop
        self.assertEqual(m.frames, 2)

    def test_frame_irq_reaches_cpu(self):
        m = QLMachine()
        m.load_rom(self.fake_rom())
        m.boot()
        # enable frame interrupts at IPL<2 by clearing the mask
        m.cpu.ipl_mask = 0
        m.frame_irq()
        m._update_ipl()
        self.assertEqual(m.cpu.pending_ipl, 2)
        m.cpu.step()
        # autovector 26; vector table is zero -> pc 0 (open bus semantics)
        self.assertEqual(m.cpu.pending_ipl, 2)

    def test_no_rom_refuses_boot(self):
        m = QLMachine()
        with self.assertRaises(RuntimeError):
            m.boot()

    def test_cycles_per_frame(self):
        self.assertEqual(CYCLES_PER_FRAME, 150000)


class TestMDV(unittest.TestCase):
    def test_cartridge_size(self):
        cart = MicrodriveCartridge()
        self.assertEqual(len(cart.data),
                         SECTOR_BYTES * 255 * 2)

    def test_read_track_stream(self):
        cart = MicrodriveCartridge()
        cart.data[0] = 0xAA
        mdv = Microdrive(cart)
        mdv.control(0xC0)                   # motor on
        self.assertEqual(mdv.read_track(1), 0xAA)
        self.assertEqual(mdv.read_track(1), 0x00)

    def test_no_motor_idle(self):
        cart = MicrodriveCartridge()
        mdv = Microdrive(cart)
        mdv.control(0x00)
        self.assertEqual(mdv.read_track(1), 0xFF)


if __name__ == '__main__':
    unittest.main()
