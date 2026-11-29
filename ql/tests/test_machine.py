"""Machine-layer tests: memory map, ZX8302, ZX8301, glue. stdlib unittest."""

import hashlib
import os
import unittest

from ql.sys.memorymap import MemoryMap, ROM_SIZE, RAM_BASE, IO_BASE
from ql.sys.rom import KNOWN_ROMS
from ql.chips.zx8302 import (ZX8302, INT_FRAME, INT_TRANSMIT, INT_GAP,
                             MASK_TRANSMIT, MASK_GAP, MODE_MDV)
from ql.chips.zx8301 import ZX8301, ROW_BYTES, MODE4_W, MODE4_H
from ql.ipc.ipc8049 import IPC8049, KEYPOS
from ql.sys.keyboard import Keyboard
from ql.sys.mdv import (MicrodriveCartridge, Microdrive, SECTOR_BYTES,
                        SECTORS, IMAGE_BYTES, HEADER, H_FLAG, H_SECTOR,
                        H_NAME, DATA, DAT_CK, BLK_HEADER, BLK_CK,
                        checksum, read_le16, store_le16, build_sector,
                        PAIR_CYCLES, PAIRS_PER_SECTOR, ST_MAP, ST_FREE)
from ql.sys.qlbus import QLMachine, CYCLES_PER_FRAME
from ql.m68k.core import CPU

MINERVA_ROM_PATH = os.path.join(os.path.dirname(__file__),
                                '..', '..', 'roms', 'Minerva_1.98a1.bin')


def load_minerva_rom():
    """Bundled GPL ROM (roms/Minerva_1.98a1.bin), md5-pinned against
    KNOWN_ROMS so a corrupted checkout fails loudly."""
    with open(MINERVA_ROM_PATH, 'rb') as f:
        data = f.read()
    md5 = hashlib.md5(data).hexdigest()
    assert md5 == KNOWN_ROMS['Minerva 1.98a1'], \
        'bundled Minerva ROM md5 mismatch: %s' % md5
    return data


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

    # --- RTC set handshake [C: Minerva m/inc/pc] ---------------------
    def test_rtc_write_resets_counter(self):
        """Step 1: writing anything to $18000 resets the clock to zero."""
        zx = ZX8302()
        zx.rtc = 0xDEADBEEF
        zx.write_reg(0x00, 0x5A)             # value is irrelevant [C]
        self.assertEqual(zx.rtc, 0)
        # a reset with an already-zero counter must stay zero
        zx.write_reg(0x00, 0x00)
        self.assertEqual(zx.rtc, 0)

    def test_rtc_increment_selected_bytes(self):
        """Step 2: zero bits 4-1 of a $18001 write increment those bytes
        (bit 4 -> MSB ... bit 1 -> byte 0)."""
        zx = ZX8302()
        zx.rtc = 0
        zx.write_reg(0x01, 0x00)              # all four bytes selected
        self.assertEqual(zx.rtc, 0x01010101)
        zx.write_reg(0x01, 0x1E)              # bits 4-1 all set: no-op
        self.assertEqual(zx.rtc, 0x01010101)
        zx.write_reg(0x01, 0x1C)              # only bit 1 clear: byte 0
        self.assertEqual(zx.rtc, 0x01010102)
        zx.write_reg(0x01, 0x10)              # bits 3-1 clear: bytes 2,1,0
        self.assertEqual(zx.rtc, 0x01020203)
        zx.write_reg(0x01, 0x02)              # bit 4-1 clear: bytes 3,2,1
        self.assertEqual(zx.rtc, 0x02030303)

    def test_rtc_increment_gated_by_sign_bit(self):
        """A byte whose lower neighbour has bit 7 set cannot be incremented
        directly, only via carry [C: Minerva m/inc/pc wording]."""
        zx = ZX8302()
        zx.rtc = 0x00008000                   # byte 1 sign bit set
        zx.write_reg(0x01, 0x16)              # select byte 2 only (bit 3)
        self.assertEqual(zx.rtc, 0x00008000)  # gated: byte 2 unchanged
        zx.write_reg(0x01, 0x1A)              # byte 1 itself is not gated
        self.assertEqual(zx.rtc, 0x00008100)  # (its neighbour byte 0 is clear)
        zx.write_reg(0x01, 0x0E)              # select byte 3 only (bit 4)
        self.assertEqual(zx.rtc, 0x01008100)  # free: byte 2 sign bit clear

    def test_rtc_increment_carries(self):
        """Plain-binary carry chain on overflow [S: pc.inc leaves the exact
        carry law [TBD]; full-byte carry implemented]."""
        zx = ZX8302()
        zx.rtc = 0x000000FF
        zx.write_reg(0x01, 0x1C)              # increment byte 0 only
        self.assertEqual(zx.rtc, 0x00000100)

    def test_rtc_handshake_state_machine_reaches_idle(self):
        """Item 25 regression: after the full reset+increment handshake the
        RTC sits idle-armed: reads back the composed value and keeps
        ticking linearly."""
        zx = ZX8302()
        zx.rtc = 0x12345678
        zx.write_reg(0x00, 0x00)              # step 1: reset
        self.assertEqual(zx.rtc, 0)
        for _ in range(3):                    # step 2: build MSB 0x03
            zx.write_reg(0x01, 0x00)          # all bytes each time
        self.assertEqual(zx.rtc, 0x03030303)
        zx.advance(7_500_000, 7_500_000)     # one emulated second
        self.assertEqual(zx.rtc, 0x03030304)  # idle-armed: ticks normally

    def test_irq_status_pending_only(self):
        zx = ZX8302()
        zx.raise_irq(INT_FRAME)
        v = zx.read_reg(0x21)
        self.assertEqual(v & 0x1F, INT_FRAME)
        self.assertEqual(v & 0xE0, 0)        # masks are write-only [C MAME]

    def test_irq_ack_clears_set_bits(self):
        zx = ZX8302()
        zx.raise_irq(INT_FRAME | INT_TRANSMIT)
        # ack write: a SET bit in 4-0 clears that pending interrupt;
        # bits 7-5 set the transmit/interface/gap masks [C MAME]
        zx.write_reg(0x21, MASK_TRANSMIT | INT_TRANSMIT)  # clear TX, keep FRAME
        self.assertEqual(zx.irq_pending, INT_FRAME)
        self.assertEqual(zx.irq_mask, MASK_TRANSMIT)

    def test_frame_irq_not_masked(self):
        # FRAME/EXTERNAL have no enable mask: the boot's $1f writes must
        # not stop frame interrupts [C: int2.asm "bmi frint"]
        zx = ZX8302()
        zx.write_reg(0x21, 0x1F)            # boot-time clear-all
        self.assertEqual(zx.irq_mask, 0x00)
        zx.raise_irq(INT_FRAME)
        self.assertEqual(zx.read_reg(0x21), INT_FRAME)

    def test_rtc_advance(self):
        zx = ZX8302()
        zx.rtc = 0
        zx.advance(7_500_000, 7_500_000)
        self.assertEqual(zx.rtc, 1)

    def test_tx_raises_transmit_irq_after_frame(self):
        zx = ZX8302()
        seen = []
        zx.tx_sink = seen.append
        zx.tx_byte(0x41)
        self.assertEqual(seen, [])            # still shifting
        self.assertTrue(zx.status & 0x02)     # TX buffer full
        zx.advance(5000, 7_500_000)           # 11 bits at 19200 baud
        self.assertEqual(seen, [0x41])
        self.assertEqual(zx.status & 0x02, 0)
        self.assertEqual(zx.irq_pending & INT_TRANSMIT, INT_TRANSMIT)

    def test_tx_routes_to_serial_endpoint(self):
        from ql.sys.serial import LoopbackEndpoint
        ep = LoopbackEndpoint()
        ipc = IPC8049(serial1=ep)
        zx = ZX8302()
        zx.ipc = ipc
        zx.write_reg(0x02, 0x00)              # SER1, 19200 baud
        zx.write_reg(0x22, 0x55)
        zx.advance(5000, 7_500_000)
        self.assertEqual(ep.tx_log, [0x55])
        self.assertTrue(ep.rx_pending)        # loopback staged for IPCOM 6


class TestZX8301(unittest.TestCase):
    # Imports here keep the ZX8301 tests self-contained.
    from ql.chips.zx8301 import MODE8_W, MODE8_H, PALETTE

    def make(self):
        ram = bytearray(0x20000)
        return ZX8301(ram), ram

    def _rgb(self, *indices):
        """Palette indices -> exact framebuffer RGB bytes."""
        return b''.join(bytes(self.PALETTE[i]) for i in indices)

    @staticmethod
    def _mode8_word(colours, flash=(0, 0, 0, 0)):
        """Encode 4 MODE 8 pixels as (t1 red+flash, t2 green+blue)."""
        t1 = t2 = 0
        for k, (colour, f) in enumerate(zip(colours, flash)):
            shift = 7 - 2 * k
            t1 |= ((colour >> 2) & 1) << shift | f << (shift - 1)
            t2 |= ((colour >> 1) & 1) << shift | (colour & 1) << (shift - 1)
        return t1, t2

    def test_mode4_render_planar(self):
        zx, ram = self.make()
        zx.write_ctrl(0x00)               # mode 4, on, base 0x20000
        # One word: byte 0 is the green plane, byte 1 the red plane;
        # plane bit 7 is pixel 0. Result: red green white black green
        # red white black (MODE 4 only ever uses palette 0, 2, 4, 7).
        ram[0], ram[1] = 0b01101010, 0b10100110
        w, h, fb = zx.render()
        self.assertEqual((w, h), (MODE4_W, MODE4_H))
        self.assertEqual(len(fb), MODE4_W * MODE4_H * 3)
        self.assertEqual(fb[0:24], self._rgb(2, 4, 7, 0, 4, 2, 7, 0))
        self.assertEqual(fb[24:27], b'\x00\x00\x00')  # pixel 8 untouched

    def test_mode8_render_colours(self):
        zx, ram = self.make()
        zx.write_ctrl(0x08)               # mode 8, on, base 0x20000
        for k, colours in enumerate(((0, 1, 2, 3), (4, 5, 6, 7))):
            ram[2 * k], ram[2 * k + 1] = self._mode8_word(colours)
        w, h, fb = zx.render()
        self.assertEqual((w, h), (self.MODE8_W, self.MODE8_H))
        self.assertEqual(len(fb), self.MODE8_W * self.MODE8_H * 3)
        self.assertEqual(fb[0:24], self._rgb(0, 1, 2, 3, 4, 5, 6, 7))
        self.assertEqual(fb[24:27], b'\x00\x00\x00')  # pixel 8 untouched

    def test_mode8_flash_phases(self):
        zx, ram = self.make()
        zx.write_ctrl(0x08)               # mode 8
        # Flash bits bracket pixels 1-2. The opening bit's own colour
        # (blue, index 1) is the alternate colour shown in the active
        # phase; the closing bit restores each pixel's own colour.
        ram[0], ram[1] = self._mode8_word((1, 2, 4, 7), (1, 0, 0, 1))
        zx.frame_count = 0
        self.assertFalse(zx.flash_active)
        self.assertEqual(zx.render()[2][0:12], self._rgb(1, 2, 4, 7))

        zx.frame_count = 0x20             # sQLux (curframe & 0x20)
        self.assertTrue(zx.flash_active)
        self.assertEqual(zx.render()[2][0:12], self._rgb(1, 1, 1, 7))

        # next_frame() wraps after 64 frames and toggles the phase every 32.
        zx.frame_count = 0x3F
        zx.next_frame()
        self.assertEqual(zx.frame_count, 0)
        self.assertFalse(zx.flash_active)
        for _ in range(32):
            zx.next_frame()
        self.assertTrue(zx.flash_active)
        self.assertEqual(zx.render()[2][0:12], self._rgb(1, 1, 1, 7))

    def test_mode8_flash_spans_words_and_resets_per_line(self):
        zx, ram = self.make()
        zx.write_ctrl(0x08)
        # Opening flash bit at pixel 3 (end of word 0), closing bit at
        # pixel 5 (word 1). Pixel 4 is the bracketed alternate colour.
        a = self._mode8_word((0, 0, 0, 4), (0, 0, 0, 1))
        b = self._mode8_word((3, 6, 0, 0), (0, 1, 0, 0))
        row = bytes((a[0], a[1], b[0], b[1])) + bytes(ROW_BYTES - 4)
        for y in range(2):
            ram[y * ROW_BYTES:(y + 1) * ROW_BYTES] = row
        row_rgb = self.MODE8_W * 3
        zx.frame_count = 0
        fb = zx.render()[2]
        self.assertEqual(fb[0:24], self._rgb(0, 0, 0, 4, 3, 6, 0, 0))
        self.assertEqual(fb[row_rgb:row_rgb + 24],
                         self._rgb(0, 0, 0, 4, 3, 6, 0, 0))
        zx.frame_count = 0x20
        fb = zx.render()[2]
        self.assertEqual(fb[0:24], self._rgb(0, 0, 0, 4, 4, 6, 0, 0))
        self.assertEqual(fb[row_rgb:row_rgb + 24],
                         self._rgb(0, 0, 0, 4, 4, 6, 0, 0))

    def test_display_off_blank(self):
        zx, _ = self.make()
        zx.write_ctrl(0x02)               # bit1 = off
        w, h, fb = zx.render()
        self.assertEqual((w, h), (MODE4_W, MODE4_H))
        self.assertEqual(fb, b'\x00' * (w * h * 3))

    def test_display_off_mode8_blank(self):
        zx, ram = self.make()
        zx.write_ctrl(0x0A)               # mode 8 + off
        ram[0:4] = b'\xff\xff\xff\xff'   # screen RAM must be ignored
        w, h, fb = zx.render()
        self.assertEqual((w, h), (self.MODE8_W, self.MODE8_H))
        self.assertEqual(fb, b'\x00' * (w * h * 3))

    def test_mode8_base(self):
        zx, _ = self.make()
        zx.write_ctrl(0x08)               # mode 8
        self.assertTrue(zx.mode8)
        zx.write_ctrl(0x88)               # mode 8 + base bit
        self.assertEqual(zx.base, 0x28000)


class TestIPC(unittest.TestCase):
    """Bit-granular IPC link protocol, per Minerva m/inc/ipcmd. [C]"""

    def setUp(self):
        self.ipc = IPC8049()
        self.zx = ZX8302()
        self.zx.ipc = self.ipc
        self.ipc.zx8302 = self.zx

    def _send_bit(self, bit):
        """One ROM link transaction: write %11x0, busy clears, read bit 7."""
        self.zx.write_reg(0x03, 0x04 | (bit << 1))     # %11x0
        self.assertFalse(self.zx.read_reg(0x20) & 0x40)  # busy cleared
        return (self.zx.read_reg(0x20) >> 7) & 1

    def _send_nibble(self, nib):
        return [self._send_bit((nib >> i) & 1) for i in (3, 2, 1, 0)]

    def _read_bits(self, n):
        return [self._send_bit(1) for _ in range(n)]

    def test_idle_line_reads_one(self):
        # sending command bits: the answer line stays idle high
        self.assertEqual(self._send_nibble(1), [1, 1, 1, 1])

    def test_status_no_keyboard(self):
        self._send_nibble(1)                     # status command
        bits = self._read_bits(8)
        # bit 6 latched high at IPC init, everything else clear
        self.assertEqual(bits, [0, 1, 0, 0, 0, 0, 0, 0])

    def test_init_write_is_not_a_data_bit(self):
        # boot-time $01 write to pc_ipcwr must not desync the parser
        # [C: 8049 waits for COMDATA low; MAME ipc_command_w]
        self.zx.write_reg(0x03, 0x01)
        self._send_nibble(1)                     # status still parses
        bits = self._read_bits(8)
        self.assertEqual(bits, [0, 1, 0, 0, 0, 0, 0, 0])

    def test_ser_recv_answers_zero_count(self):
        self._send_nibble(6)                     # ser1 receive
        bits = self._read_bits(8)
        self.assertEqual(bits, [0] * 8)          # no data queued

    def test_serial_open_recv_and_status(self):
        from ql.sys.serial import SerialEndpoint
        ep = SerialEndpoint()
        self.ipc.serial1 = ep
        self._send_nibble(2)                     # SER1 open
        ep.feed(b'AB')
        self._send_nibble(1)                     # status
        status = 0
        for bit in self._read_bits(8):
            status = (status << 1) | bit
        self.assertEqual(status & 0x10, 0x10)    # SER1 data available

        self._send_nibble(6)                     # SER1 receive

        def byte():
            value = 0
            for bit in self._read_bits(8):
                value = (value << 1) | bit
            return value

        self.assertEqual(byte(), 0x3E)          # -2 count [C: $289]
        self.assertEqual(byte(), ord('A'))
        self.assertEqual(byte(), ord('B'))
        self.assertFalse(ep.rx_pending)

    def test_random_answers_two_bytes(self):
        self._send_nibble(14)                    # random command
        first = self._read_bits(16)
        self._send_nibble(14)
        second = self._read_bits(16)
        self.assertNotEqual(first, second)       # LCG advances

    def test_sound_on_collects_64_param_bits(self):
        """Milestone 34: inso_cmd (10) initiates the sound process with
        exactly 64 bits of parameters (pitch1, pitch2, interval, 16-bit
        duration, step/wrap/random/fuzz nibbles) [C: Minerva
        m/inc/ipcmd inso_cmd, bp/beep.asm]. The speaker state must not
        change until ALL 64 bits have been clocked in."""
        self.assertFalse(self.ipc.sound_on)
        self._send_nibble(10)                    # inso_cmd
        for i in range(63):                      # one bit short
            self._send_bit(i & 1)
        self.assertFalse(self.ipc.sound_on,
                         'speaker on before all 64 parameter bits')
        self._send_bit(0)                        # 64th bit
        self.assertTrue(self.ipc.sound_on,
                       '64 parameter bits did not start the sound')

    def test_sound_status_and_kill(self):
        """Status command reports ipc..so (bit 1) while sound is on, and
        kiso_cmd (11) immediately stops sound generation [C: Minerva
        m/inc/ipcmd stat_cmd ipc..so, kiso_cmd]."""
        self._send_nibble(10)
        for i in range(64):
            self._send_bit(i & 1)
        # status: answer bits MSB first, bit 1 = 0x02 -> index 6
        self._send_nibble(1)
        bits = self._read_bits(8)
        self.assertEqual(bits[6], 1, 'ipc..so not reported while sounding')
        self._send_nibble(11)                    # kiso_cmd
        self.assertFalse(self.ipc.sound_on, 'kiso_cmd did not stop sound')
        self._send_nibble(1)
        bits = self._read_bits(8)
        self.assertEqual(bits[6], 0, 'ipc..so still set after kiso_cmd')

    def test_status_bits(self):
        # [C: firmware $228-$249, Minerva ipcmd] b0 = keyboard interrupt
        # (buffer has data), b2 = modifier state changed with key held,
        # b3 = debounced repeat/held flag (not set on the first press).
        self.ipc.press('A')
        self._send_nibble(1)
        bits = self._read_bits(8)
        self.assertEqual(bits[-1], 1)    # b0: keydef queued
        self.assertEqual(bits[-3], 0)    # b2: no modifier change
        self.assertEqual(bits[-4], 0)    # b3: not debounced yet

        self.ipc.press('SHIFT')
        self._send_nibble(1)
        bits = self._read_bits(8)
        self.assertEqual(bits[-3], 1)    # b2: SHIFT held with key

    def test_keyboard_read_delivers_keydef(self):
        self.ipc.press('A')
        self._send_nibble(8)                     # read keyboard
        count = self._read_bits(4)               # nibble: repeat + count
        self.assertEqual(count, [0, 0, 0, 1])     # no repeat, count = 1
        sca = self._read_bits(4)
        self.assertEqual(sca, [0, 0, 0, 0])       # no modifiers, not lost
        code = self._read_bits(8)
        val = 0
        for b in code:
            val = (val << 1) | b
        self.assertEqual(val, 3 * 8 + 4)         # 'A' = keytab row 3 bit 4
        # queue now empty: next read reports count 0 with no repeat flag
        self._send_nibble(8)
        count = self._read_bits(4)
        self.assertEqual(count, [0, 0, 0, 0])

    def test_keyboard_shift_in_sca(self):
        self.ipc.press('SHIFT')
        self.ipc.press('A')
        self._send_nibble(8)
        self._read_bits(4)                       # count nibble
        sca = self._read_bits(4)
        # nibble 3210 = lsca: shift is bit 2, sent MSB first
        self.assertEqual(sca, [0, 1, 0, 0])

    def test_keyrow_read(self):
        # [C: firmware $276-$285] param n drives P1 bit n; the modifier
        # row is P1 bit 7, i.e. param 7. The old test used param 0 and
        # pinned the wrong physical row.
        self.ipc.press('SHIFT')
        self._send_nibble(9)                     # keyrow command
        self._send_nibble(7)                     # P1 bit 7 = modifier row
        bits = self._read_bits(8)
        val = 0
        for b in bits:
            val = (val << 1) | b
        self.assertEqual(val, 0x01)              # SHIFT at P0 bit 0

    def test_keyrow_other_row(self):
        # 'A' is key code 3*8+4 (KEYROW row 3); param 4 drives P1 bit 4.
        self.ipc.press('A')
        self._send_nibble(9)
        self._send_nibble(4)
        bits = self._read_bits(8)
        val = 0
        for b in bits:
            val = (val << 1) | b
        self.assertEqual(val, 0x10)

    def test_repeat_flag_in_status_and_keynibble(self):
        self.ipc.press('A')
        self.ipc.advance(25)                     # default 0.5 s delay
        self.assertTrue(self.ipc._repeat_pending)
        self._send_nibble(1)
        bits = self._read_bits(8)
        self.assertEqual(bits[-4], 1)            # status b3
        self.assertEqual(bits[-1], 1)            # status b0 forced high
        self._send_nibble(8)
        self.assertEqual(self._read_bits(4), [1, 0, 1, 0])  # repeat + 2 keys
        self.ipc.advance()                       # held flag stays latched
        self.assertTrue(self.ipc._repeat_pending)
        self.ipc.release('A')
        self.assertFalse(self.ipc._repeat_pending)

    def test_reset_clears_full_ipc_state(self):
        self.ipc.press('A')
        self.ipc.press('SHIFT')
        self.ipc.sound_on = True
        self._send_nibble(0)                     # reset command
        self.assertEqual(self.ipc.keydefs, [])
        self.assertEqual(self.ipc._mods, 0x04)   # physical SHIFT stays down
        self.assertTrue(self.ipc.is_down('SHIFT'))
        self.assertFalse(self.ipc.sound_on)
        self.assertEqual(self.ipc.baud_code, 3)  # 9600 baud [C]

    def test_overflow_keeps_first_seven(self):
        for name in ('X', 'V', 'N', 'COMMA', '8', '2', '6', 'Q'):
            self.ipc.press(name)
        self.assertEqual(len(self.ipc.keydefs), 7)
        self._send_nibble(8)
        self.assertEqual(self._read_bits(4), [0, 1, 1, 1])  # 7 keydefs
        scas = []
        for _ in range(7):
            n = 0
            for bit in self._read_bits(4):
                n = (n << 1) | bit
            scas.append(n)
            self._read_bits(8)
        self.assertEqual(scas[-1] & 0x08, 8)     # OVF on last SCA [C]
        self.assertEqual(scas[0] & 0x08, 0)

    def test_test_command_echoes(self):
        self._send_nibble(15)
        for i in (7, 6, 5, 4, 3, 2, 1, 0):
            self._send_bit((0xA5 >> i) & 1)
        bits = self._read_bits(8)
        val = 0
        for b in bits:
            val = (val << 1) | b
        self.assertEqual(val, 0xA5)

    def test_reset_clears_keydefs(self):
        self.ipc.press('A')
        self._send_nibble(0)                     # reset command
        self._send_nibble(8)
        count = self._read_bits(4)
        self.assertEqual(count[3], 0)            # held flag clear too


class TestTypeChar(unittest.TestCase):
    """Milestone 30: host-char -> (QL base key, SHIFT) translation.
    The ROM does the final glyph from the keydef sca nibble [C: Minerva
    tb/english/kbenc.asm shftab: shifted digit row is )!@#$%^&*(,
    ,-./;='` give <_>?:+"~]; type_char only picks which key to press.
    A physically held SHIFT is not released by type_char."""

    def setUp(self):
        self.kb = Keyboard(IPC8049())
        self.ipc = self.kb.ipc

    def keynum(self, name):
        return (KEYPOS[name][0] << 3) | KEYPOS[name][1]

    def test_lowercase_letter_plain(self):
        self.kb.type_char('a')
        self.assertEqual(self.ipc.keydefs, [(self.keynum('A'), 0)])

    def test_uppercase_letter_holds_shift(self):
        self.kb.type_char('A')
        self.assertEqual(self.ipc.keydefs, [(self.keynum('A'), 0x04)])
        self.assertFalse(self.ipc.is_down('SHIFT'))

    def test_shifted_digit_row(self):
        for host, base in [('!', '1'), ('@', '2'), ('#', '3'),
                           ('$', '4'), ('%', '5'), ('^', '6'),
                           ('&', '7'), ('*', '8'), ('(', '9'),
                           (')', '0')]:
            self.ipc.keydefs.clear()
            self.kb.type_char(host)
            self.assertEqual(self.ipc.keydefs,
                             [(self.keynum(base), 0x04)], host)

    def test_shifted_punctuation(self):
        for host, base in [('<', 'COMMA'), ('_', 'MINUS'), ('>', 'DOT'),
                           ('?', 'SLASH'), (':', 'SEMICOLON'),
                           ('+', 'EQUAL'), ('"', 'QUOTE'), ('~', 'GRAVE')]:
            self.ipc.keydefs.clear()
            self.kb.type_char(host)
            self.assertEqual(self.ipc.keydefs,
                             [(self.keynum(base), 0x04)], host)

    def test_ctrl_tap_wraps_ctrl(self):
        self.kb.type_char('c', ctrl=True)
        self.assertEqual(self.ipc.keydefs, [(self.keynum('C'), 0x02)])
        self.assertFalse(self.ipc.is_down('CTRL'))

    def test_held_shift_not_released(self):
        self.kb.key_down('SHIFT')
        self.kb.type_char('A')
        self.assertTrue(self.ipc.is_down('SHIFT'))
        self.kb.key_up('SHIFT')

    def test_unknown_char_ignored(self):
        self.kb.type_char('\x01')
        self.kb.type_char('')
        self.assertEqual(self.ipc.keydefs, [])

    def test_space_char_types_space(self):
        """Milestone 32: ' ' maps to the SPACE matrix key, so full
        command lines (with spaces!) can be typed via type_char and
        key_down. Before this, spaces were silently dropped — the
        milestone-28 test was really typing 'print1+1'."""
        self.kb.type_char(' ')
        self.assertEqual(self.ipc.keydefs, [(self.keynum('SPACE'), 0)])
        self.ipc.keydefs.clear()
        self.kb.key_down(' ')
        self.assertTrue(self.ipc.is_down('SPACE'))
        self.kb.key_up(' ')
        self.assertFalse(self.ipc.is_down('SPACE'))


class TestAutorepeat(unittest.TestCase):
    """Milestone 29: IPC autorepeat. A held non-modifier key is
    re-queued as a keydef after repeat_delay (default 0.5 s = 25
    frames), then every repeat_period (default 0.05 s = 2 frames,
    round(0.05*50)); the sca modifier nibble is sampled at repeat
    time; releasing stops it; modifiers never repeat. [S] timings are
    constructor knobs (exact 8049 firmware timings [TBD])."""

    def setUp(self):
        self.ipc = IPC8049()
        self.code_a = (KEYPOS['A'][0] << 3) | KEYPOS['A'][1]

    def test_initial_delay_then_repeats(self):
        self.ipc.press('A')
        self.assertEqual(self.ipc.keydefs, [(self.code_a, 0)])
        for _ in range(24):                 # 0.48 s: still only the press
            self.ipc.advance()
        self.assertEqual(self.ipc.keydefs, [(self.code_a, 0)])
        self.ipc.advance()                  # frame 25: first repeat
        self.assertEqual(len(self.ipc.keydefs), 2)
        self.assertEqual(self.ipc.keydefs[1][0], self.code_a)
        self.ipc.advance()                  # frame 26: gap
        self.assertEqual(len(self.ipc.keydefs), 2)
        self.ipc.advance()                  # frame 27: second repeat
        self.assertEqual(len(self.ipc.keydefs), 3)

    def test_repeat_samples_current_modifiers(self):
        self.ipc.press('A')
        self.ipc.press('SHIFT')             # mods go down AFTER the key
        for _ in range(25):
            self.ipc.advance()
        self.assertEqual(self.ipc.keydefs[-1], (self.code_a, 0x04))
        self.ipc.release('SHIFT')
        for _ in range(3):
            self.ipc.advance()
        self.assertEqual(self.ipc.keydefs[-1], (self.code_a, 0))

    def test_release_stops_repeat(self):
        self.ipc.press('A')
        for _ in range(10):
            self.ipc.advance()
        self.ipc.release('A')
        for _ in range(40):
            self.ipc.advance()
        self.assertEqual(self.ipc.keydefs, [(self.code_a, 0)])

    def test_modifiers_never_queue_or_repeat(self):
        self.ipc.press('SHIFT')
        for _ in range(100):
            self.ipc.advance()
        self.assertEqual(self.ipc.keydefs, [])

    def test_advance_by_frames_argument(self):
        self.ipc.press('A')
        self.ipc.advance(25)                 # whole delay in one call
        self.assertEqual(len(self.ipc.keydefs), 2)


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

    def test_type_line_never_overflows_keydef_buffer(self):
        """Milestone 32/33: QLMachine.type_line advances frames between
        characters so the 7-deep IPC keydef buffer is drained as the
        ROM polls [C: Minerva m/inc/ipcmd count is 3 bits]. Even a long
        line must not drop the oldest keydef (the 8049 drop-oldest
        sets the lost flag). The fake ROM never polls the keyboard, so
        this test drains the buffer each frame the way the real ROM's
        per-frame poll does."""
        m = QLMachine()
        m.load_rom(self.fake_rom())
        m.boot()
        # emulate the ROM's one-poll-per-frame keydef consumption
        real_run_frame = m.run_frame

        def draining_run_frame():
            real_run_frame()
            m.ipc.keydefs.clear()

        m.run_frame = draining_run_frame
        m.type_line('print "hello, world"', enter=False,
                    settle=0, dwell=1, gap=1)
        self.assertFalse(m.ipc._lost,
                         'type_line dropped a keydef (buffer overflow)')

    def test_type_line_without_frames_would_overflow(self):
        """The bug type_line fixes: type_char queues with no frame
        advancement, so >7 back-to-back characters drop the oldest
        keydef (drop-oldest is correct 8049 behaviour). This pins the
        law the slow boot tests depend on."""
        m = QLMachine()
        m.load_rom(self.fake_rom())
        m.boot()
        for ch in 'edit 10':          # 7 chars = exactly the depth
            m.keyboard.type_char(ch)
        self.assertFalse(m.ipc._lost)
        m.keyboard.type_char('0')     # 8th char overflows
        self.assertTrue(m.ipc._lost, 'expected drop-oldest overflow')


class TestMDV(unittest.TestCase):
    """686-byte-sector .mdv container model [C: Minerva md/write.asm,
    md/formt.asm, md/read.asm; cross-ref qlay.c + sQLux mdv.c]."""

    def _make_sector(self, number=0, name='mdv1_', data=b'',
                     file_no=0xFD, block=0x00):
        """Build one fully valid 686-byte sector at image position 0."""
        cart = MicrodriveCartridge()
        mv = cart.raw_sector(0)
        mv[10] = mv[11] = 0xFF                       # header sync
        mv[H_FLAG] = 0xFF
        mv[H_SECTOR] = number
        mv[HEADER + 2:HEADER + 12] = name.ljust(10).encode('ascii')
        mv[HEADER + 12] = 0x12                        # random bytes
        mv[HEADER + 13] = 0x34
        store_le16(cart.data, 26,
                   checksum(mv[HEADER:26]))           # header ck, LSB first
        mv[38] = mv[39] = 0xFF                       # block sync
        mv[BLK_HEADER] = file_no
        mv[BLK_HEADER + 1] = block
        store_le16(cart.data, BLK_CK,
                   checksum(mv[BLK_HEADER:BLK_CK]))
        mv[50] = mv[51] = 0xFF                       # data sync
        payload = data.ljust(512, b'\x00')[:512]
        mv[DATA:DATA + 512] = payload
        store_le16(cart.data, DAT_CK, checksum(mv[DATA:DAT_CK]))
        mv[566:686] = b'\x5A' * 120                  # gap filler [S]
        return cart

    def test_cartridge_size(self):
        # 255 sectors x 686 bytes, single tape loop [C]
        cart = MicrodriveCartridge()
        self.assertEqual(len(cart.data), IMAGE_BYTES)
        self.assertEqual(IMAGE_BYTES, SECTOR_BYTES * SECTORS)
        self.assertEqual(IMAGE_BYTES, 174930)

    def test_rejects_wrong_size(self):
        with self.assertRaises(ValueError):
            MicrodriveCartridge(b'\x00' * (IMAGE_BYTES - 1))

    def test_header_fields_parse(self):
        cart = self._make_sector(number=42, name='mycar')
        self.assertEqual(cart.sector_number(0), 42)
        self.assertEqual(cart.medium_name(0), 'mycar')
        self.assertTrue(cart.data_ck_ok(0))
        # data checksum law: 0x0F0F + sum, stored LSB first [C md/read.asm]
        mv = cart.raw_sector(0)
        self.assertEqual(read_le16(cart.data, DAT_CK),
                         (0x0F0F + sum(mv[DATA:DAT_CK])) & 0xFFFF)
        # block header record: file number, block number [C serve.asm]
        self.assertEqual((mv[BLK_HEADER], mv[BLK_HEADER + 1]), (0xFD, 0x00))

    def test_bad_data_checksum_detected(self):
        cart = self._make_sector()
        cart.data[DATA + 5] ^= 0xFF                   # corrupt payload
        self.assertFalse(cart.data_ck_ok(0))

    def test_scattered_sector_numbers(self):
        # Format assigns numbers as the tape spins: image position !=
        # sector number [C: formt.asm "255 down to 0", verified on dumps]
        cart = self._make_sector(number=200)
        self.assertEqual(cart.sector_at(200), 0)
        self.assertIsNone(cart.sector_at(199))

    def test_select_starts_motor_and_arms_sync(self):
        # one select clock (pc.selec = sel+sclk high, then sclk low)
        # selects drive 1, starts its motor [C md/sedes.asm] and the
        # sclk-high write ARMS the FF/FF sync hunt [C: MAME]
        cart = self._make_sector(number=7, name='mdv1_')
        mdv = Microdrive(cart)
        mdv.control(0x03)                   # clock high: arm + select bit
        mdv.control(0x01)                   # clock low: shift in sel=1
        self.assertEqual(mdv.motor, 1)
        self.assertTrue(mdv._armed)

    def test_pair_stream_sync_and_delivery(self):
        # Byte-pair law [C: MAME microdrv + zx8302]: preamble consumed,
        # delivery starts after the FF/FF pair; register 1 = left byte,
        # register 2 = right byte, reading reg 2 clears rxrd.
        cart = self._make_sector(number=7, name='mdv1_')
        mdv = Microdrive(cart)
        mdv.control(0x03)
        mdv.control(0x01)
        self.assertEqual(mdv.motor, 1)
        # run to the sync pair (pairs 0-4 preamble, pair 5 = FF/FF)
        mdv.advance(PAIR_CYCLES * 6)
        self.assertFalse(mdv.rxrd)          # nothing delivered before sync
        mdv.advance(PAIR_CYCLES)            # pair 6: flag + sector number
        self.assertTrue(mdv.rxrd)
        self.assertEqual((mdv.read_track(1), mdv.read_track(2)),
                         (0xFF, 0x07))
        self.assertFalse(mdv.rxrd)          # reg-2 read released buffer
        mdv.advance(PAIR_CYCLES)            # pair 7: medium name 1,2
        self.assertEqual((mdv.read_track(1), mdv.read_track(2)),
                         (ord('m'), ord('d')))

    def test_gap_level_and_rxrd(self):
        # The 35-pair inter-record gap and 60-pair sector gap are
        # erased: gap level high, nothing delivered there [C: MAME]
        cart = self._make_sector(number=7, name='mdv1_')
        mdv = Microdrive(cart)
        gaps = []
        mdv.on_gap = lambda: gaps.append(mdv.pair_pos)
        mdv.control(0x03)
        mdv.control(0x01)
        mdv.advance(PAIR_CYCLES * PAIRS_PER_SECTOR)   # one full sector
        self.assertEqual(len(gaps), 2)     # inter-record + sector gap
        self.assertTrue(mdv.gap_level)      # head back in erased tape
        mdv.read_track(2)                   # release the RX buffer
        self.assertFalse(mdv.rxrd)         # no delivery while erased
        # gap level reaches the ZX8302 status register as b3 [C inc/pc]
        z = ZX8302()
        z.mdv = mdv
        gap, rxrd = z._mdv_status_bits()
        self.assertEqual((gap, rxrd), (1, 0))

    def test_tape_wraps(self):
        # Single tape loop: the pair position wraps the whole timeline
        cart = MicrodriveCartridge(sectors=2)
        mdv = Microdrive(cart)
        mdv.control(0x03)
        mdv.control(0x01)
        mdv.advance(PAIR_CYCLES * (2 * PAIRS_PER_SECTOR + 13))
        self.assertEqual(mdv.pair_pos, 13)


class TestMDVLoad(unittest.TestCase):
    """Milestone 36: loading a real-format .mdv dump into the machine
    [C: container model in ql/sys/mdv.py; docs/ql/mdv-format.md]."""

    def _valid_cart(self):
        """255-sector image with valid headers in scattered tape order
        (position i holds sector (255 - i) % 255, like a format run)."""
        img = bytearray(IMAGE_BYTES)
        for pos in range(SECTORS):
            img[pos * SECTOR_BYTES:(pos + 1) * SECTOR_BYTES] = build_sector(
                number=(SECTORS - pos) % SECTORS, name='testmdv')
        return MicrodriveCartridge(bytes(img))

    def test_attach_mdv_loads_and_streams(self):
        m = QLMachine()
        cart = self._valid_cart()
        m.attach_mdv(cart)
        self.assertIs(m.zx8302.mdv.cart, cart)
        # ROM select sequence: md_slavn clocks 1 into the chain
        # [C: md/sedes.asm]; the sclk-high write arms the sync hunt
        mdv = m.zx8302.mdv
        m.zx8302.write_reg(0x20, 0x03)
        m.zx8302.write_reg(0x20, 0x01)
        self.assertEqual(mdv.motor, 1)
        self.assertTrue(mdv._armed)
        # The drive delivers the sector header through the two track
        # registers, one byte pair per 80us [C: MAME]
        mdv.advance(PAIR_CYCLES * 6)              # preamble + FF/FF sync
        mdv.advance(PAIR_CYCLES)                  # flag + sector number
        self.assertTrue(mdv.rxrd)
        # tape position 0 holds sector (255-0)%255 = 0
        self.assertEqual((m.zx8302.read_reg(0x22),
                           m.zx8302.read_reg(0x23)), (0xFF, 0x00))
        # status b3 = gap level (in the header record: signal) [C inc/pc]
        self.assertEqual(m.zx8302.read_reg(0x20) & 0x08, 0)

    def test_detach_mdv(self):
        m = QLMachine()
        m.attach_mdv(self._valid_cart())
        m.detach_mdv()
        self.assertIsNone(m.zx8302.mdv.cart)

    def test_attach_rejects_wrong_size(self):
        m = QLMachine()
        with self.assertRaises(ValueError):
            m.attach_mdv(b'\x00' * 1000)

    def test_real_dump_loads(self):
        """Milestone 39: load the bundled real archive dump
        (resources/mdv/ABA245.mdv, 174,930 bytes, medium ABA_2.45,
        md5-pinned) through the machine attach path. QL_MDV_DUMP
        overrides the dump path."""
        path = os.environ.get('QL_MDV_DUMP') or os.path.join(
            os.path.dirname(__file__), '..', '..', 'resources', 'mdv',
            'ABA245.mdv')
        with open(path, 'rb') as f:
            data = f.read()
        self.assertEqual(hashlib.md5(data).hexdigest(),
                         'e87917e2b7d5a645335b01de389ed316')
        # raw dump: FS-tool caveat, not all sectors ROM-valid yet
        raw = MicrodriveCartridge(data)
        raw_ok = sum(1 for n in range(SECTORS) if raw.data_ck_ok(n))
        self.assertEqual(raw_ok, 215)          # [S: docs/ql/mdv-format.md]
        self.assertEqual(sum(1 for n in range(SECTORS)
                             if raw.hdr_ck_ok(n)), 0)  # 0x0FFA seed
        # attach repairs to the ROM law by default
        m = QLMachine()
        m.attach_mdv(data)
        cart = m.zx8302.mdv.cart
        self.assertEqual(len(cart.data), IMAGE_BYTES)
        self.assertEqual(cart.medium_name(0), 'ABA_2.45')
        # repair also formats the blank tail (40 unformatted sectors)
        # as free sectors, so after attach every sector is ROM-valid
        ok = sum(1 for n in range(SECTORS)
                 if cart.hdr_ck_ok(n) and cart.data_ck_ok(n)
                 and cart.blk_ck_ok(n))
        self.assertEqual(ok, SECTORS)
        # Sector numbers are scattered: many distinct values in tape order
        nums = {cart.sector_number(n) for n in range(SECTORS)}
        self.assertGreater(len(nums), 100)
        # The scattered lookup finds a known sector
        self.assertIsNotNone(cart.sector_at(0))
        # repair=False keeps the raw image
        m2 = QLMachine()
        m2.attach_mdv(data, repair=False)
        self.assertEqual(
            sum(1 for n in range(SECTORS)
                if m2.zx8302.mdv.cart.data_ck_ok(n)), 215)

    def test_repair_image(self):
        from ql.sys.mdv import (repair_image, build_sector, HDR_CK,
                                BLK_CK, DAT_CK)
        img = bytearray(build_sector(number=7, name='t', file_no=2,
                                     block=1, data=b'hello'))
        img += bytearray(build_sector(number=8, name='t'))
        # corrupt all three checksums of sector 0
        img[HDR_CK] ^= 0xFF
        img[BLK_CK] ^= 0xFF
        img[DAT_CK] ^= 0xFF
        cart = MicrodriveCartridge(bytes(img))
        self.assertFalse(cart.hdr_ck_ok(0))
        self.assertFalse(cart.blk_ck_ok(0))
        self.assertFalse(cart.data_ck_ok(0))
        fixed, n = repair_image(bytes(img))
        self.assertEqual(n, 2)
        cart2 = MicrodriveCartridge(fixed)
        self.assertTrue(cart2.hdr_ck_ok(0))
        self.assertTrue(cart2.blk_ck_ok(0))
        self.assertTrue(cart2.data_ck_ok(0))
        self.assertTrue(cart2.blk_ck_ok(1))
        # idempotent on a valid image
        again, n2 = repair_image(fixed)
        self.assertEqual(again, fixed)
        self.assertEqual(n2, 2)

    def test_write_pair_updates_tape_and_image(self):
        cart = MicrodriveCartridge(build_sector(number=4, name='w'))
        mdv = Microdrive(cart)
        mdv.control(0x03)                   # select clock high
        mdv.control(0x01)                   # select drive (motor on)
        mdv.control(0x05)                   # write line asserted
        self.assertTrue(mdv.write_pair(0xAA, 0x55))
        mdv.advance(PAIR_CYCLES)
        self.assertEqual(mdv.tape_left[0], 0xAA)
        self.assertEqual(mdv.tape_right[0], 0x55)
        self.assertEqual(mdv.tape_erased[0], 0)
        self.assertEqual(cart.data[0:2], b'\xAA\x55')
        self.assertTrue(mdv.dirty)
        self.assertEqual(mdv.tx_pairs, [])

    def test_erase_only_pulse_marks_gap(self):
        cart = MicrodriveCartridge(build_sector(number=4, name='w'))
        mdv = Microdrive(cart)
        mdv.control(0x03)
        mdv.control(0x01)
        mdv.control(0x09)                   # erase, no write
        mdv.advance(PAIR_CYCLES)
        self.assertEqual(mdv.tape_erased[0], 1)
        self.assertEqual(mdv.gap_level, 1)
        self.assertEqual(cart.data[0:2], b'\x00\x00')

    def test_zx8302_mdv_write_drains_to_tape(self):
        zx = ZX8302()
        cart = MicrodriveCartridge(build_sector(number=4, name='w'))
        mdv = Microdrive(cart)
        zx.mdv = mdv
        zx.write_reg(0x02, MODE_MDV << 3)   # transmit control: MDV
        zx.write_reg(0x20, 0x03)            # select clock high
        zx.write_reg(0x20, 0x01)            # motor on
        zx.write_reg(0x20, 0x05)            # write on
        zx.write_reg(0x22, 0x11)
        zx.write_reg(0x22, 0x22)
        self.assertTrue(zx.status & 0x02)   # two-byte buffer full
        self.assertEqual(zx.mdv_tx_pair, (0x11, 0x22))
        mdv.advance(PAIR_CYCLES)
        self.assertEqual(cart.data[0:2], b'\x11\x22')
        self.assertEqual(zx.status & 0x02, 0)
        self.assertTrue(zx.irq_pending & INT_TRANSMIT)

    def test_no_motor_idle(self):
        cart = MicrodriveCartridge()
        mdv = Microdrive(cart)
        mdv.control(0x00)
        self.assertEqual(mdv.read_track(1), 0xFF)

    def test_deselect_stops_motor(self):
        cart = MicrodriveCartridge()
        mdv = Microdrive(cart)
        mdv.control(0x03)
        mdv.control(0x01)
        self.assertEqual(mdv.motor, 1)
        # md_desel clocks eight zeros along the chain [C md/sedes.asm]
        for _ in range(8):
            mdv.control(0x02)               # clock high, sel clear
            mdv.control(0x00)               # clock low: shift in 0
        self.assertEqual(mdv.motor, 0)
        self.assertEqual(mdv.read_track(1), 0xFF)

    def test_no_cartridge_gap_interrupt(self):
        # A selected drive with no cartridge presents a continuous gap:
        # the edge fires only through an enabled gap mask, and the
        # interrupt REGENERATES at acknowledge time while the level
        # stays high [C: MAME zx8302 gap_w + irq_acknowledge_w] - this
        # is what lets the ROM's md_serve run and fail the open with
        # 'not found'.
        zx = ZX8302()
        zx.mdv = Microdrive(None)
        zx.on_irq_change = lambda: None
        zx.write_reg(0x20, 0x03)
        self.assertEqual(zx.irq_pending, 0x00)   # no falling edge yet
        zx.write_reg(0x20, 0x01)                # motor start: gap edge,
        self.assertEqual(zx.irq_pending, 0x00)   # but mask not enabled
        zx.write_reg(0x21, 0x20)                # enable gap mask: the
        self.assertEqual(zx.irq_pending, INT_GAP)   # level regenerates it
        # acknowledging (clear bit 0) re-triggers while the gap level
        # is still present [C: MAME]
        zx.write_reg(0x21, 0x21)
        self.assertEqual(zx.irq_pending, INT_GAP)
        # masking the gap interrupt stops the regeneration
        zx.write_reg(0x21, 0x01)
        self.assertEqual(zx.irq_pending, 0x00)


@unittest.skipUnless(os.environ.get('QL_SLOW_TESTS'),
                     'slow ROM boot test; set QL_SLOW_TESTS=1')
@unittest.skipUnless(os.path.exists(MINERVA_ROM_PATH),
                     'Minerva ROM image not present')
class TestMinervaBootEcho(unittest.TestCase):
    """ROM-dependent regression: Minerva boots to the SuperBASIC prompt
    (through the ~10s sb_start F1-F4 wait and the mdv1_boot not-found
    path) and echoes typed keys to screen RAM. [C]"""

    def test_type_print_echoes(self):
        m = QLMachine()
        m.load_rom(load_minerva_rom())
        m.boot()
        # 800 frames: boot-wait timeout (~528 frames) + window setup
        for _ in range(800):
            m.run_frame()

        def ink():
            ram = m.bus.ram
            return {i for i in range(0x8000) if ram[i] not in (0, 0x55)}

        before = ink()
        for ch in 'print':
            m.keyboard.key_down(ch)
            for _ in range(4):
                m.run_frame()
            m.keyboard.key_up(ch)
            for _ in range(4):
                m.run_frame()
        self.assertTrue(ink() - before,
                        'SuperBASIC did not echo typed keys to the screen')

    def test_enter_executes_line(self):
        """Milestone 28: typing a line then ENTER makes SuperBASIC
        execute it. Evidence chain: ENTER -> io_edlin dis_entr sets the
        bit-23 termination flag -> "asl.l #8,d7; bvc.l ed_next" exits
        only when ASL sets V (core bug 18) -> the scheduler clears
        job 0's jb_stat ($3F414, suspended in IO.EDLIN) -> SuperBASIC
        runs and redraws the prompt on a new screen row. [C]"""
        m = QLMachine()
        m.load_rom(load_minerva_rom())
        m.boot()
        for _ in range(800):
            m.run_frame()

        for ch in 'print 1+1':
            m.keyboard.key_down(ch)
            for _ in range(4):
                m.run_frame()
            m.keyboard.key_up(ch)
            for _ in range(4):
                m.run_frame()

        def screen():
            return bytes(m.bus.ram[0:0x8000])

        typed = screen()
        # spy on jb_stat word writes ($3F414): the scheduler writing 0
        # there is the job-0 wake mark (suspended jobs hold $FFFF).
        orig_write8 = m.bus.write8
        wakes = []
        def spy(addr, val):
            if addr in (0x3F414, 0x3F415):
                wakes.append(val)
            orig_write8(addr, val)
        m.bus.write8 = spy
        m.keyboard.key_down('ENTER')
        for _ in range(4):
            m.run_frame()
        m.keyboard.key_up('ENTER')
        for _ in range(60):
            m.run_frame()
        m.bus.write8 = orig_write8
        self.assertTrue(any(v == 0 for v in wakes),
                        'job 0 never woke from IO.EDLIN after ENTER')
        after = screen()
        self.assertNotEqual(after, typed,
                            'no screen redraw after ENTER: line not executed')
        # the redraw must reach rows BELOW the typed line (output/new
        # prompt row, one 6-pixel character cell lower at least), not
        # just a cursor blink on the same line.
        rows_typed = {i // 128 for i, (a, b) in enumerate(zip(typed, after))
                      if a != b}
        self.assertTrue(rows_typed, 'no changed rows after ENTER')
        first = min(rows_typed)
        self.assertTrue(any(r >= first + 6 for r in rows_typed),
                        'redraw stayed on the typed row: line not executed')

    def test_shift_types_uppercase(self):
        """Milestone 30: the ROM does the SHIFT work from the keydef
        sca nibble [C: Minerva tb_kbenc, letters eor $20]. Type
        SHIFT+p then plain p and assert the SuperBASIC edlin line
        buffer receives 'P' then 'p' at consecutive addresses (the
        QDOS keyboard queue at $2808B carries the same bytes)."""
        m = QLMachine()
        m.zx8302.set_rtc_from_host = lambda: None   # deterministic boot
        m.load_rom(load_minerva_rom())
        m.boot()
        for _ in range(800):
            m.run_frame()

        def tap(ch, shift=False):
            if shift:
                m.keyboard.key_down('SHIFT')
            m.keyboard.key_down(ch)
            for _ in range(4):
                m.run_frame()
            m.keyboard.key_up(ch)
            for _ in range(4):
                m.run_frame()
            if shift:
                m.keyboard.key_up('SHIFT')
            for _ in range(2):
                m.run_frame()

        orig_write8 = m.bus.write8
        buf = []
        def spy(addr, val):
            if 0x3F500 <= addr < 0x3F600 and val in (0x50, 0x70):
                buf.append((addr, val))
            orig_write8(addr, val)
        m.bus.write8 = spy
        try:
            tap('p', shift=True)
            self.assertTrue(any(v == 0x50 for _, v in buf),
                            'no P in the line buffer after SHIFT+p')
            addr_p = [a for a, v in buf if v == 0x50][-1]
            buf.clear()
            tap('p', shift=False)
            self.assertTrue(any((a, v) == (addr_p + 1, 0x70) for a, v in buf),
                            'no p at buffer+1 after plain p')
        finally:
            m.bus.write8 = orig_write8
        self.assertEqual(m.bus.read8(addr_p), 0x50)
        self.assertEqual(m.bus.read8(addr_p + 1), 0x70)

    def _booted_prompt_machine(self):
        """RTC-pinned boot to the SuperBASIC prompt (deterministic)."""
        m = QLMachine()
        m.zx8302.set_rtc_from_host = lambda: None
        m.load_rom(load_minerva_rom())
        m.boot()
        for _ in range(800):
            m.run_frame()
        return m

    @staticmethod
    def _tap(m, *keys):
        """Press all keys, 4 frames, release, 4 frames, settle 2."""
        for k in keys:
            m.keyboard.key_down(k)
        for _ in range(4):
            m.run_frame()
        for k in reversed(keys):
            m.keyboard.key_up(k)
        for _ in range(4):
            m.run_frame()
        for _ in range(2):
            m.run_frame()

    def test_ctrl_c_is_console_queue_switch(self):
        """Milestone 31: Ctrl+C is NOT a break key on the QL. Minerva
        initialises sv_cqch=3 [C: Minerva ss/init.asm 'addq.b #3,
        sv_cqch+1'], so kb_inch diverts char $03 to the console
        queue-switch path (ctlc) and it never reaches the keyboard
        queue; ordinary CTRL+letter codes do queue via kb_inch, which
        also stores the char in sv_arbuf [C: Minerva ip/kbrd.asm
        kb_inch]. At a single-window prompt the switch cycles back to
        the same queue, so the only observables are sv_arbuf and the
        keyboard ring."""
        m = self._booted_prompt_machine()
        # sv_cqch = $0003 at boot [C: ss/init.asm]
        self.assertEqual(m.bus.read8(0x28092), 0x00)
        self.assertEqual(m.bus.read8(0x28093), 0x03)

        def arbuf():
            return (m.bus.read8(0x2808A) << 8) | m.bus.read8(0x2808B)

        def ring_first():
            return m.bus.read8(0x28E78)

        self.assertEqual(arbuf(), 0)
        self._tap(m, 'CTRL', 'c')
        self.assertEqual(arbuf(), 0, 'Ctrl+C leaked into sv_arbuf')
        self.assertEqual(ring_first(), 0x00,
                         'Ctrl+C was queued: it must be diverted by kb_inch')

        # Contrast: CTRL+a is a normal control code, kb_inch queues it
        self._tap(m, 'CTRL', 'a')
        self.assertEqual(arbuf(), 0x0001,
                         'CTRL+a did not reach kb_inch (sv_arbuf)')
        self.assertEqual(ring_first(), 0x01,
                         'CTRL+a control code not queued')

    def test_ctrl_space_raises_break_event(self):
        """Milestone 31: the QL break key is CTRL+SPACE, not Ctrl+C.
        ip_kbrd's special path does 'bchg d1,sx_event' with d1-4=-4,
        i.e. bit 4 of sx_event = "event 4 = break job 0" [C: Minerva
        ip/kbrd.asm sptab comments + special path]. The scheduler
        consumes and clears the event quickly, so we spy writes to
        the sx_event byte (sv_chtop points at the sysvar extension;
        sx_event is at +$32 [C: Minerva inc/sx])."""
        m = self._booted_prompt_machine()
        sx_base = (m.bus.read8(0x2807C) << 24) | (m.bus.read8(0x2807D) << 16) \
            | (m.bus.read8(0x2807E) << 8) | m.bus.read8(0x2807F)
        sx_event = sx_base + 0x32
        self.assertTrue(0x28000 <= sx_event < 0x30000,
                        'sx_event pointer looks wrong: %#x' % sx_event)

        orig_write8 = m.bus.write8
        vals = []
        def spy(addr, val):
            if addr == sx_event and val:
                vals.append(val)
            orig_write8(addr, val)
        m.bus.write8 = spy
        try:
            self._tap(m, 'CTRL', 'SPACE')
        finally:
            m.bus.write8 = orig_write8
        self.assertTrue(any(v & 0x10 for v in vals),
                        'CTRL+SPACE never set sx_event bit 4 (break event)')

    def test_edit_command_recalls_program_line(self):
        """Milestone 32: there is NO physical EDIT key on the QL. The
        Minerva keytab assigns all 64 matrix crossings (no $9D code
        exists anywhere in the ROM), and the QL User Guide documents
        only the SuperBASIC EDIT command [C]. So this milestone
        verifies the real thing: EDIT as a SuperBASIC command. Type
        a program line, then 'edit 10' — SuperBASIC detokenises the
        stored line back into the line editor and prints it [C:
        Minerva sb/unvr.asm bp_detok flow, bp/renum.asm EDIT sets
        bv_edlin/bv_auto]. Observable: console text capture via font
        reads (see below). The detokenised recall is in KEYWORD CAPS
        ('10 PRINT') while everything we type is echoed in lowercase,
        so the assertion cannot match our own input."""
        m = self._booted_prompt_machine()

        r32 = self._r32
        sx_base = r32(m, 0x2807C)             # sv_chtop [C: inc/sv]
        font = r32(m, sx_base + 0x28)         # sx_f0 default primary font [C: inc/sx]
        self.assertTrue(0x8000 <= font < 0x10000,
                        'font pointer looks wrong: %#x' % font)

        # Enter a program line first
        m.type_line('10 print')

        # Spy font reads (console output) from here on: the console
        # driver reads each printed character's glyph from the font
        # table, so font reads decode the printed text. Glyph law:
        # char = (addr - font - 2)//9 + 31 [S, empirical].
        orig_read8 = m.bus.read8
        chars = []
        def spy(addr):
            if font <= addr < font + 9 * 256:
                d = addr - font - 2
                if d >= 0 and d % 9 == 0:
                    chars.append(chr(d // 9 + 31))
            return orig_read8(addr)
        m.bus.read8 = spy
        try:
            m.type_line('edit 10')
        finally:
            m.bus.read8 = orig_read8

        # collapse consecutive duplicates (cursor blink redraws)
        out = []
        for c in chars:
            if not out or out[-1] != c:
                out.append(c)
        text = ''.join(out)
        self.assertIn('10 PRINT', text,
                      'EDIT did not recall line 10 (console capture '
                      'was %r)' % text)

    @staticmethod
    def _r32(m, a):
        return ((m.bus.read8(a) << 24) | (m.bus.read8(a + 1) << 16) |
                (m.bus.read8(a + 2) << 8) | m.bus.read8(a + 3))

    def test_beep_command_drives_the_speaker(self):
        """Milestone 34: the QL 'bell' is the SuperBASIC BEEP command
        [C]. bp/beep.asm builds an IPCOM packet on the stack and runs it
        through bf_ipcom via MT.EXTOP: FIRST a kiso_cmd (11, kill any
        beeping) — always sent, even with parameters — THEN, if
        parameters follow, an inso_cmd (10, initiate sound process)
        with 16 bytes of parameters (pitch1, pitch2, interval, 16-bit
        duration, step/wrap/random/fuzz) [C: Minerva m/inc/ipcmd].
        BEEP with NO parameters sends ONLY the kill command ("kill any
        beeping"). So: 'beep 100,60' (2 parameters, a valid count) must
        leave the IPC speaker sounding, and a following bare 'beep'
        must kill it again."""
        m = self._booted_prompt_machine()
        m.type_line('beep 100,60')
        self.assertTrue(m.ipc.sound_on,
                        'BEEP 100,60 did not set the IPC speaker '
                        '(no inso_cmd reached the 8049)')
        m.type_line('beep')                     # no params: kill only
        self.assertFalse(m.ipc.sound_on,
                         'bare BEEP did not kill the sound '
                         '(no kiso_cmd reached the 8049)')


@unittest.skipUnless(os.environ.get('QL_SLOW_TESTS'),
                     'slow ROM boot test; set QL_SLOW_TESTS=1')
@unittest.skipUnless(os.path.exists(MINERVA_ROM_PATH),
                     'Minerva ROM image not present')
class TestMinervaMDVRead(unittest.TestCase):
    """Milestone 37: QDOS reads a file from MDV1 through the real
    bitstream path. The byte-pair tape model [C: MAME microdrv/zx8302,
    cross-checked against Minerva md/*] drives the ROM's gap server
    (md_serve/md_sectr/md_read) end to end: map read, directory block
    slaving, checksum verification."""

    @staticmethod
    def _r32(m, a):
        return ((m.bus.read8(a) << 24) | (m.bus.read8(a + 1) << 16) |
                (m.bus.read8(a + 2) << 8) | m.bus.read8(a + 3))

    def _booted_mdv_machine(self):
        from ql.sys.mdv import build_qdos_image
        m = QLMachine()
        m.zx8302.set_rtc_from_host = lambda: None
        m.load_rom(load_minerva_rom())
        # A valid 12-sector QDOS medium with one file 'prog' (NOT
        # 'boot', so sb_start's mdv1_boot open fails not-found and the
        # machine still reaches the SuperBASIC prompt)
        m.attach_mdv(build_qdos_image(
            name='testmdv', files=[('prog', b'hello from mdv1' + b'\x00' *
                                   80)], n_sectors=12))
        m.boot()
        for _ in range(800):
            m.run_frame()
        return m

    def test_dir_mdv1_lists_file(self):
        """DIR mdv1_ opens the medium (gap interrupts -> md_serve ->
        map read into the physdef), slaves the directory block through
        the byte-pair stream with checksum verification, and lists the
        file. Observable: console output captured via font reads."""
        m = self._booted_mdv_machine()

        sx_base = self._r32(m, 0x2807C)         # sv_chtop [C: inc/sv]
        font = self._r32(m, sx_base + 0x28)     # sx_f0 [C: inc/sx]
        orig_read8 = m.bus.read8
        chars = []

        def spy(addr):
            if font <= addr < font + 9 * 256:
                d = addr - font - 2
                if d >= 0 and d % 9 == 0:
                    chars.append(chr(d // 9 + 31))
            return orig_read8(addr)

        m.bus.read8 = spy
        try:
            m.type_line('dir mdv1_')
            m.run(250)          # DIR output + directory read settling
        finally:
            m.bus.read8 = orig_read8

        out = []
        for c in chars:
            if not out or out[-1] != c:
                out.append(c)
        text = ''.join(out)
        self.assertIn('prog', text,
                      'DIR did not list the mdv1_ file (console '
                      'capture was %r)' % text)
        self.assertIn('testmdv', text,
                      'DIR did not print the medium name (console '
                      'capture was %r)' % text)

    def test_dir_real_dump_lists_files(self):
        """Milestone 39: ROM-level DIR of the bundled 255-sector real
        cartridge. `repair_image()` must normalise the 0x0FFA sector-header
        seed as well as the block/data checksums, or md_serve never sets
        md_estat and dd_mdvop waits forever [S: docs/ql/mdv-format.md]."""
        path = os.environ.get('QL_MDV_DUMP') or os.path.join(
            os.path.dirname(__file__), '..', '..', 'resources', 'mdv',
            'ABA245.mdv')
        with open(path, 'rb') as f:
            data = f.read()
        m = QLMachine()
        m.zx8302.set_rtc_from_host = lambda: None
        m.load_rom(load_minerva_rom())
        m.attach_mdv(data)                  # repair=True (default)
        m.boot()
        for _ in range(800):                # reach the SuperBASIC prompt
            m.run_frame()
        sx_base = self._r32(m, 0x2807C)     # sv_chtop [C: inc/sv]
        font = self._r32(m, sx_base + 0x28)  # sx_f0 [C: inc/sx]
        orig_read8 = m.bus.read8
        chars = []

        def spy(addr):
            if font <= addr < font + 9 * 256:
                d = addr - font - 2
                if d >= 0 and d % 9 == 0:
                    chars.append(chr(d // 9 + 31))
            return orig_read8(addr)

        m.bus.read8 = spy
        try:
            m.type_line('dir mdv1_')
            m.run(500)          # real tape: map + directory read settling
        finally:
            m.bus.read8 = orig_read8

        out = []
        for c in chars:
            if not out or out[-1] != c:
                out.append(c)
        text = ''.join(out)
        self.assertIn('ABA_2.45', text,
                      'DIR did not open the real medium (console '
                      'capture was %r)' % text)
        self.assertIn('clone', text,
                      'DIR did not list the real cartridge files '
                      '(console capture was %r)' % text)
        self.assertIn('Abacus', text,
                      'DIR did not list the real cartridge files '
                      '(console capture was %r)' % text)

    def test_boot_file_executes(self):
        """Milestone 38: the ROM boots FROM MDV. sb_start tries to
        open plain 'boot' first, then 'mdv1_boot' [C: sb/start.asm
        getboot]; on success the file becomes the SuperBASIC command
        channel (bv_comch), so the file's lines execute as commands.
        Observable: the boot file's PRINT output appears on the
        console after the sb_start F1-F4 wait, with nothing typed."""
        from ql.sys.mdv import build_qdos_image
        m = QLMachine()
        m.zx8302.set_rtc_from_host = lambda: None
        m.load_rom(load_minerva_rom())
        m.attach_mdv(build_qdos_image(
            name='bootmdv',
            files=[('boot', b'print "mdv boot ok"\n' + b'\x00' * 8)],
            n_sectors=12))
        m.boot()

        # console capture: install the spy AFTER boot (the machine
        # rebuilds its bus object in boot()) and resolve the font
        # pointer lazily once the sysvar block is up.
        orig_read8 = m.bus.read8
        chars = []
        font = [0]

        def spy(addr):
            f = font[0]
            if f and f <= addr < f + 9 * 256:
                d = addr - f - 2
                if d >= 0 and d % 9 == 0:
                    chars.append(chr(d // 9 + 31))
            return orig_read8(addr)

        m.bus.read8 = spy
        try:
            for i in range(1250):   # boot + F1-F4 wait + boot file
                m.run_frame()
                if i == 100 and not font[0]:
                    sx_base = self._r32(m, 0x2807C)     # sv_chtop
                    font[0] = self._r32(m, sx_base + 0x28)  # sx_f0
        finally:
            m.bus.read8 = orig_read8

        out = []
        for c in chars:
            if not out or out[-1] != c:
                out.append(c)
        text = ''.join(out)
        # the dedup collapses the doubled 'o' in 'boot'
        self.assertIn('mdv bot ok', text,
                      'the boot file was not executed (console '
                      'capture was %r)' % text)


if __name__ == '__main__':
    unittest.main()
