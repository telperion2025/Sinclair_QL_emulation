"""Machine-layer tests: memory map, ZX8302, ZX8301, glue. stdlib unittest."""

import unittest

from ql.sys.memorymap import MemoryMap, ROM_SIZE, RAM_BASE, IO_BASE
from ql.chips.zx8302 import (ZX8302, INT_FRAME, INT_TRANSMIT,
                             MASK_TRANSMIT, MASK_INTERFACE, INT_GAP)
from ql.chips.zx8301 import ZX8301, ROW_BYTES, MODE4_W, MODE4_H
from ql.ipc.ipc8049 import IPC8049, key_code, COMMANDS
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

    def test_irq_status_read_is_pending_only(self):
        # MAME truth: read $18021 returns ONLY pending bits 4-0.
        zx = ZX8302()
        zx.irq_mask = MASK_TRANSMIT
        zx.raise_irq(INT_FRAME)
        v = zx.read_reg(0x21)
        self.assertEqual(v, INT_FRAME)

    def test_irq_ack_clears(self):
        zx = ZX8302()
        zx.raise_irq(INT_FRAME | INT_TRANSMIT)
        # ack write: mask = val & 0xE0; pending bits that are 0 in bits
        # 4-0 of the written value are cleared
        zx.write_reg(0x21, MASK_INTERFACE | 0x04)  # FRAME kept, TX (b2=0) cleared
        self.assertEqual(zx.irq_pending, INT_FRAME)
        self.assertEqual(zx.irq_mask, MASK_INTERFACE)

    def test_rtc_advance(self):
        zx = ZX8302()
        zx.rtc = 0
        zx.advance(7_500_000, 7_500_000)
        self.assertEqual(zx.rtc, 1)

    def test_tx_mdv_mode_never_raises_irq(self):
        zx = ZX8302()
        zx.write_reg(0x02, 0x10)             # ser_mode = MDV (b4-3 = 10)
        zx.tx_byte(0x41)
        zx.tx_byte(0x42)
        self.assertEqual(zx.mdv_tx_count, 2)
        self.assertEqual(zx.status & 0x02, 0x02)   # TX full at 2 bytes
        self.assertEqual(zx.irq_pending & INT_TRANSMIT, 0)
        zx.write_reg(0x20, 0x00)             # write line drops: buffer reset
        self.assertEqual(zx.mdv_tx_count, 0)
        self.assertEqual(zx.status & 0x02, 0)

    def test_tx_serial_completion_raises_irq_after_byte_time(self):
        zx = ZX8302()
        seen = []
        zx.tx_sink = seen.append
        zx.tx_byte(0x41)                     # serial mode (default)
        self.assertEqual(seen, [0x41])
        self.assertEqual(zx.status & 0x02, 0x02)   # TX full while shifting
        self.assertEqual(zx.irq_pending & INT_TRANSMIT, 0)  # not yet
        zx.advance(zx.tx_countdown, 7_500_000)      # let the byte shift out
        self.assertEqual(zx.status & 0x02, 0)       # tra_complete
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
    """Bit-granular 2-wire link protocol tests. [C Minerva ipcmd/int.asm]"""

    def make(self):
        zx = ZX8302()
        ipc = IPC8049(zx)
        zx.ipc = ipc
        return zx, ipc

    def xfer(self, ipc, bits, readback=True):
        """Send data bits; return the COMDATA bits seen per write."""
        out = []
        for b in bits:
            ipc.command(0x04 | (b << 1))
            out.append(ipc.comdata)
        return out

    def to_byte(self, bits):
        v = 0
        for b in bits[:8]:
            v = (v << 1) | b
        return v

    def test_key_codes(self):
        # [C] sQLux qlkeys.h / Minerva kbenc
        self.assertEqual(key_code('A'), 0x1C)
        self.assertEqual(key_code('ENTER'), 0x30)
        self.assertEqual(key_code('SHIFT'), 0x00)
        self.assertEqual(key_code('SPACE'), 0x36)
        self.assertEqual(key_code('F1'), 0x39)

    def test_status_reply(self):
        _, ipc = self.make()
        r = self.xfer(ipc, [0, 0, 0, 1])   # command nibble 1 = status
        self.assertEqual(r, [1, 1, 1, 1])  # line released during cmd
        r = self.xfer(ipc, [1] * 8)       # 8 reply strobes
        self.assertEqual(self.to_byte(r), 0x00)   # nothing pending
        ipc.press('A')
        ipc.xfer_done = None
        # new transaction
        r = self.xfer(ipc, [0, 0, 0, 1]) + self.xfer(ipc, [1] * 8)
        self.assertEqual(self.to_byte(r[4:]), 0x01)  # kb available

    def test_keyboard_read_reply(self):
        _, ipc = self.make()
        ipc.press('A')
        r = self.xfer(ipc, [1, 0, 0, 0]) + self.xfer(ipc, [1] * 20)
        # nibble-aligned: count nibble 1001 (held=1,count=1), modifier
        # nibble 0000, code byte 0x1C
        self.assertEqual(r[4:8], [1, 0, 0, 1])
        self.assertEqual(r[8:12], [0, 0, 0, 0])
        self.assertEqual(self.to_byte(r[12:20]), 0x1C)
        self.assertEqual(ipc.events, [])   # keydef consumed

    def test_keyboard_read_held_only(self):
        _, ipc = self.make()
        ipc.press('A')                     # still held after first read
        _ = self.xfer(ipc, [1, 0, 0, 0]) + self.xfer(ipc, [1] * 16)
        r = self.xfer(ipc, [1, 0, 0, 0]) + self.xfer(ipc, [1] * 4)
        self.assertEqual(r[4:8], [1, 0, 0, 0])   # held, count 0

    def test_keyrow(self):
        _, ipc = self.make()
        ipc.press('SHIFT')
        ipc.press('X')
        # KEYROW(0) -> matrix row 7 = SHIFT/CTRL/ALT row
        r = self.xfer(ipc, [1, 0, 0, 1]) + self.xfer(ipc, [0, 0, 0, 0])
        # param nibble 0 (row 0), then read reply byte
        r += self.xfer(ipc, [1] * 8)
        self.assertEqual(self.to_byte(r[8:]), 0x09)  # SHIFT bit0 | X bit3

    def test_test_command_echoes(self):
        _, ipc = self.make()
        r = self.xfer(ipc, [1, 1, 1, 1])             # cmd 15 = test
        r += self.xfer(ipc, [1, 0, 1, 0])           # param nibble A
        r += self.xfer(ipc, [0, 1, 1, 0])           # param nibble 6
        r += self.xfer(ipc, [1] * 8)                # reply byte
        self.assertEqual(self.to_byte(r[12:20]), 0xA6)

    def test_wake_write_resyncs(self):
        _, ipc = self.make()
        ipc.press('A')
        ipc.command(0x04); ipc.command(0x04)  # partial garbage bits
        ipc.command(0x01)                     # wake write
        r = self.xfer(ipc, [0, 0, 0, 1]) + self.xfer(ipc, [1] * 8)
        self.assertEqual(self.to_byte(r[4:]), 0x01)  # clean status read

    def test_sound_collects_bytes_and_kill(self):
        _, ipc = self.make()
        bits = [1, 0, 1, 0]                   # cmd 10 = sound
        for v in (0x12, 0x34, 0x56, 0x78, 0x9A, 0xBC, 0xDE, 0xF0):
            hi, lo = v >> 4, v & 0xF
            bits += [(hi >> 3) & 1, (hi >> 2) & 1, (hi >> 1) & 1, hi & 1]
            bits += [(lo >> 3) & 1, (lo >> 2) & 1, (lo >> 1) & 1, lo & 1]
        self.xfer(ipc, bits)
        self.assertEqual(ipc.sound_active, 1)
        self.assertEqual(ipc.sound[0], 0x12)
        self.assertEqual(ipc.sound[7], 0xF0)
        self.xfer(ipc, [1, 0, 1, 1])          # cmd 11 = kill sound
        self.assertEqual(ipc.sound_active, 0)

    def test_row_mask(self):
        ipc = IPC8049()
        ipc.press('F1')
        self.assertEqual(ipc.read_row(0), 0x02)   # F1 = Y0 bit 1 [C MAME]
        ipc.press('F4')
        self.assertEqual(ipc.read_row(0), 0x03)   # F4 = Y0 bit 0

    def test_command_table(self):
        self.assertEqual(COMMANDS[10][0], 16)   # sound takes 16 nibbles
        self.assertEqual(COMMANDS[9][0], 1)     # keyrow takes 1
        self.assertEqual(COMMANDS[15][0], 2)    # test takes 2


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
