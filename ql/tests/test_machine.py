# Copyright (c) 2026 Andrew Christison. MIT licence, see LICENSE.
"""Machine-layer tests: memory map, ZX8302, ZX8301, glue. stdlib unittest."""

import os
import unittest

from ql.sys.memorymap import MemoryMap, ROM_SIZE, RAM_BASE, IO_BASE
from ql.chips.zx8302 import (ZX8302, INT_FRAME, INT_TRANSMIT, INT_GAP,
                             MASK_TRANSMIT, MASK_GAP)
from ql.chips.zx8301 import ZX8301, ROW_BYTES, MODE4_W, MODE4_H
from ql.ipc.ipc8049 import IPC8049, KEYPOS
from ql.sys.keyboard import Keyboard
from ql.sys.mdv import (MicrodriveCartridge, Microdrive, SECTOR_BYTES,
                        SECTORS, IMAGE_BYTES, HEADER, H_FLAG, H_SECTOR,
                        H_NAME, DATA, DAT_CK, BLK_HEADER, BLK_CK,
                        checksum, read_le16, store_le16, build_sector,
                        PAIR_CYCLES, PAIRS_PER_SECTOR, ST_MAP, ST_FREE)
from ql.sys.qlbus import QLMachine, CYCLES_PER_FRAME
from ql.audio.mixer import SAMPLES_PER_FRAME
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

    def test_tx_raises_transmit_irq(self):
        zx = ZX8302()
        seen = []
        zx.tx_sink = seen.append
        zx.tx_byte(0x41)
        # SER transmit holds the buffer until the 11-bit frame drains
        # at the selected baud rate [C: MAME zx8302 data_w]: no
        # interrupt, no sink byte before the frame completes
        self.assertEqual(seen, [])
        self.assertEqual(zx.irq_pending & INT_TRANSMIT, 0)
        # 11 bits at 19200 baud ~= 4300 cycles at 7.5MHz
        zx.advance(5000, 7500000)
        self.assertEqual(seen, [0x41])
        self.assertEqual(zx.irq_pending & INT_TRANSMIT, INT_TRANSMIT)


class TestZX8301(unittest.TestCase):
    def make(self):
        ram = bytearray(0x20000)
        return ZX8301(ram), ram

    def test_mode4_render(self):
        zx, ram = self.make()
        zx.write_ctrl(0x00)               # mode 4, on, base 0x20000
        w, h, fb = zx.render()
        self.assertEqual((w, h), (MODE4_W, MODE4_H))
        # MODE 4 is PLANAR [C: this bit-accurate renderer]: a word
        # holds 8 pixels, low byte = green plane, high byte = red
        # plane, pixel k = bit 7-k of each plane, MSB first; MODE 4
        # is a 4-colour mode (black/green/red/white) so both planes
        # set displays WHITE [C: ZX8301 MODE 4 colour law].
        ram[0] = 0b10000000              # pixel 0: green plane
        ram[1] = 0b10000000               # pixel 0: red plane -> white
        w, h, fb = zx.render()
        self.assertEqual(fb[0:3], b'\xff\xff\xff')
        ram[1] = 0                        # green only
        w, h, fb = zx.render()
        self.assertEqual(fb[0:3], b'\x00\xff\x00')
        ram[0] = 0
        ram[1] = 0b10000000               # red only
        w, h, fb = zx.render()
        self.assertEqual(fb[0:3], b'\xff\x00\x00')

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

    def test_status_key_held(self):
        self.ipc.press('A')
        # bit3 is the DEBOUNCED held-key flag: the IPC latches it only
        # after repeat-delay worth of stable scans [C: firmware
        # $562-$5BD], so advance the per-frame tick first
        for _ in range(26):
            self.ipc.advance()
        self._send_nibble(1)
        bits = self._read_bits(8)
        # bit0 (ipc..kb, last bit on the wire) set; bit3 (held) set
        self.assertEqual(bits[-1], 1)
        self.assertEqual(bits[-4], 1)

    def test_keyboard_read_delivers_keydef(self):
        self.ipc.press('A')
        self._send_nibble(8)                     # read keyboard
        count = self._read_bits(4)               # nibble: repeat + count
        # the first nibble is (count & 7) | (repeat_key << 3) -- bit 3
        # is the REPEAT flag, NOT a generic "key held" bit
        # [C: firmware $24D-$25B]
        self.assertEqual(count, [0, 0, 0, 1])     # no repeat, count = 1
        sca = self._read_bits(4)
        self.assertEqual(sca, [0, 0, 0, 0])       # no modifiers, not lost
        code = self._read_bits(8)
        val = 0
        for b in code:
            val = (val << 1) | b
        self.assertEqual(val, 3 * 8 + 4)         # 'A' = keytab row 3 bit 4
        # queue now empty: next read reports count 0
        self._send_nibble(8)
        count = self._read_bits(4)
        self.assertEqual(count, [0, 0, 0, 0])     # no repeat, count 0

    def test_keyboard_shift_in_sca(self):
        self.ipc.press('SHIFT')
        self.ipc.press('A')
        self._send_nibble(8)
        self._read_bits(4)                       # count nibble
        sca = self._read_bits(4)
        # nibble 3210 = lsca: shift is bit 2, sent MSB first
        self.assertEqual(sca, [0, 1, 0, 0])

    def test_keyrow_read(self):
        self.ipc.press('SHIFT')
        self._send_nibble(9)                     # keyrow command
        # param n drives P1 bit n, i.e. KEYROW row 7-n [C: ipcmd];
        # SHIFT is KEYROW row 0 bit 0, so the modifier row is param 7
        self._send_nibble(7)
        bits = self._read_bits(8)
        val = 0
        for b in bits:
            val = (val << 1) | b
        self.assertEqual(val, 0x01)              # raw P0: SHIFT at bit 0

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

    @unittest.skipUnless(
        os.environ.get('QL_MDV_DUMP') and
        os.path.exists(os.environ['QL_MDV_DUMP']),
        'set QL_MDV_DUMP=<path to a real .mdv dump>')
    def test_real_dump_loads(self):
        """Opt-in: load a real archive dump (e.g. ABA245.mdv, 174,930
        bytes, medium ABA_2.45) through the machine attach path."""
        with open(os.environ['QL_MDV_DUMP'], 'rb') as f:
            data = f.read()
        m = QLMachine()
        m.attach_mdv(data)
        cart = m.zx8302.mdv.cart
        self.assertEqual(len(cart.data), IMAGE_BYTES)
        self.assertNotEqual(cart.medium_name(0), '')
        ok = sum(1 for n in range(SECTORS) if cart.data_ck_ok(n))
        # Real FS-tool dumps: ~215/255 valid, the rest carry the
        # FS-tool caveat [S: docs/ql/mdv-format.md]
        self.assertGreater(ok, 100)
        # Sector numbers are scattered: many distinct values in tape order
        nums = {cart.sector_number(n) for n in range(SECTORS)}
        self.assertGreater(len(nums), 100)
        # The scattered lookup finds a known sector
        self.assertIsNotNone(cart.sector_at(0))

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
@unittest.skipUnless(
    os.path.exists(os.path.join(os.path.dirname(__file__),
                                '..', '..', 'roms', 'Minerva_1.98a1.bin')),
    'Minerva ROM image not present')
class TestMinervaBootEcho(unittest.TestCase):
    """ROM-dependent regression: Minerva boots to the SuperBASIC prompt
    (through the ~10s sb_start F1-F4 wait and the mdv1_boot not-found
    path) and echoes typed keys to screen RAM. [C]"""

    def test_type_print_echoes(self):
        m = QLMachine()
        with open(os.path.join(os.path.dirname(__file__),
                               '..', '..', 'roms',
                               'Minerva_1.98a1.bin'), 'rb') as f:
            m.load_rom(f.read())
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
        with open(os.path.join(os.path.dirname(__file__),
                               '..', '..', 'roms',
                               'Minerva_1.98a1.bin'), 'rb') as f:
            m.load_rom(f.read())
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
        with open(os.path.join(os.path.dirname(__file__),
                               '..', '..', 'roms',
                               'Minerva_1.98a1.bin'), 'rb') as f:
            m.load_rom(f.read())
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
        with open(os.path.join(os.path.dirname(__file__),
                               '..', '..', 'roms',
                               'Minerva_1.98a1.bin'), 'rb') as f:
            m.load_rom(f.read())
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
        # Milestone 41: the sounding speaker must render an AUDIBLE
        # waveform. A ROM BEEP is SHORT (its IPCOM duration lands
        # under one 20ms frame [S: 'beep 100,10000' programs
        # duration 100 = 7.2ms], so the chunk that carries the
        # waveform is one of the frames rendered WHILE it sounds,
        # not the chunk after type_line returns. Spy on the mixer
        # render to collect every chunk the front-end would queue.
        chunks = []
        orig_render = m.audio.render

        def spy(n):
            chunk = orig_render(n)
            chunks.append(chunk)
            return chunk
        m.audio.render = spy
        m.type_line('beep 100,10000')
        self.assertTrue(m.ipc.sound_on,
                        'BEEP 100,10000 did not set the IPC speaker')
        loud = [c for c in chunks if any(s != 128 for s in c)]
        self.assertTrue(loud,
                        'speaker is on but no rendered chunk carries '
                        'the waveform')
        m.type_line('beep')                     # no params: kill only
        self.assertFalse(m.ipc.sound_on,
                         'bare BEEP did not kill the sound '
                         '(no kiso_cmd reached the 8049)')


@unittest.skipUnless(os.environ.get('QL_SLOW_TESTS'),
                     'slow ROM boot test; set QL_SLOW_TESTS=1')
@unittest.skipUnless(
    os.path.exists(os.path.join(os.path.dirname(__file__),
                                '..', '..', 'roms', 'Minerva_1.98a1.bin')),
    'Minerva ROM image not present')
class TestMinervaMDVWrite(unittest.TestCase):
    """Milestone 43: QDOS writes to MDV1 through the real bitstream write
    path (erase pulse + TX byte pairs -> tape -> image). SAVE mdv1_x
    lands ROM-valid map, directory AND file-data sectors (checksums
    verified by the ROM's own law), the ROM's own in-command post-write
    verify passes (no 'bad or changed medium'), and DIR mdv1_ lists the
    new file afterwards.

    Root cause of the former residual [C: Minerva dd/mdvbu.asm
    new_sect + md/serve.asm]: build_qdos_image marked map entries beyond
    the medium's capacity st_free instead of st_bad, so the ROM's
    sector allocator (which scans the map DOWN from entry 254) picked a
    phantom sector past the end of the tape; the pended data-block write
    could never be serviced and the map fail counter ran to err_fe.
    With the map tail st_bad the allocator picks a real sector and the
    whole write+verify cycle completes. The write phase itself was
    already bit-exact (269 pairs at sector pairs 49-317, snap-anchored);
    the real-tape-rate (S6) variant changed nothing.
    """

    def _booted_machine(self):
        from ql.sys.mdv import build_qdos_image
        m = QLMachine()
        m.zx8302.set_rtc_from_host = lambda: None
        with open(os.path.join(os.path.dirname(__file__),
                               '..', '..', 'roms',
                               'Minerva_1.98a1.bin'), 'rb') as f:
            m.load_rom(f.read())
        m.attach_mdv(build_qdos_image(
            name='testmdv', files=[('prog', b'hello' + b'\x00' * 80)],
            n_sectors=12))
        m.boot()
        for _ in range(800):
            m.run_frame()
        return m

    def test_save_writes_valid_dir_and_lists_file(self):
        from ql.sys.mdv import SECTOR_BYTES
        m = self._booted_machine()
        cart = m.zx8302.mdv.cart
        orig = bytes(cart.data)

        # console capture from the SAVE onward
        sx_base = self._r32(m, 0x2807C)
        font = self._r32(m, sx_base + 0x28)
        orig_read8 = m.bus.read8
        chars = []

        def spy(addr):
            if font <= addr < font + 9 * 256:
                d = addr - font - 2
                if d >= 0 and d % 9 == 0:
                    chars.append(chr(d // 9 + 31))
            return orig_read8(addr)

        m.type_line('10 print "hi"')
        m.run(60)
        m.bus.read8 = spy
        try:
            m.type_line('save mdv1_newprog')
            m.run(600)

            # the write path marked the image dirty and changed map+dir
            self.assertTrue(m.zx8302.mdv.dirty)
            changed = [p for p in range(len(orig) // SECTOR_BYTES)
                       if cart.data[p * SECTOR_BYTES:(p + 1) * SECTOR_BYTES]
                       != orig[p * SECTOR_BYTES:(p + 1) * SECTOR_BYTES]]
            self.assertIn(0, changed, 'map sector was not rewritten')
            self.assertIn(1, changed, 'directory sector was not rewritten')
            # the file data block landed on a real sector too
            data_secs = [p for p in changed if p >= 2]
            self.assertTrue(data_secs, 'no data-block sector was written')
            # every rewritten sector must carry ROM-valid checksums
            for p in changed:
                self.assertTrue(cart.blk_ck_ok(p),
                                'sector %d block ck bad' % p)
                self.assertTrue(cart.data_ck_ok(p),
                                'sector %d data ck bad' % p)
            # the data sector carries the new file's own block header
            # (file number 2 = second directory entry) and its content
            self.assertTrue(
                any(cart.data[p * SECTOR_BYTES + 40] == 2
                    for p in data_secs),
                'data sector block header is not file 2')
            self.assertIn(b'newprog', bytes(cart.data), 'dir entry missing')

            # and the ROM itself lists the new file through the read path
            m.type_line('dir mdv1_')
            m.run(400)
        finally:
            m.bus.read8 = orig_read8
        out = []
        for c in chars:
            if not out or out[-1] != c:
                out.append(c)
        text = ''.join(out)
        self.assertNotIn('bad or changed', text,
                         'ROM reported a medium error (console %r)' % text)
        self.assertIn('newprog', text,
                      'DIR did not list the saved file (console %r)' % text)

    @staticmethod
    def _r32(m, a):
        return ((m.bus.read8(a) << 24) | (m.bus.read8(a + 1) << 16) |
                (m.bus.read8(a + 2) << 8) | m.bus.read8(a + 3))


@unittest.skipUnless(os.environ.get('QL_SLOW_TESTS'),
                     'slow ROM boot test; set QL_SLOW_TESTS=1')
@unittest.skipUnless(
    os.path.exists(os.path.join(os.path.dirname(__file__),
                                '..', '..', 'roms', 'Minerva_1.98a1.bin')),
    'Minerva ROM image not present')
class TestMinervaMDVFormat(unittest.TestCase):
    """Milestone 44: QDOS FORMAT on a blank cartridge through the real
    bitstream write path. md/formt.asm writes 256 sector headers + long
    blocks around the loop (md_wblok), verifies each twice (md_veril),
    then writes the map and an empty directory. The tape model needs a
    splice (md_formt fails a format whose map has no bad sector) and
    write-on phase anchors: FORMAT writes header-then-block per sector
    with no reads in between, so write-ons alternate sector-boundary /
    block-start; a sector-header read (flag 0xFF at pair 6) resets the
    anchor for SAVE-style single block writes."""

    NSEC = 254                       # tape loop of 254 grid sectors
    SPLICE_GRIDS = (150, 152)        # two grid sectors are the splice

    def _booted_blank_machine(self):
        from ql.sys.mdv import build_blank_image, PAIRS_PER_SECTOR
        m = QLMachine()
        m.zx8302.set_rtc_from_host = lambda: None
        with open(os.path.join(os.path.dirname(__file__),
                               '..', '..', 'roms',
                               'Minerva_1.98a1.bin'), 'rb') as f:
            m.load_rom(f.read())
        m.attach_mdv(build_blank_image(self.NSEC), repair=False,
                     splice=(self.SPLICE_GRIDS[0] * PAIRS_PER_SECTOR,
                             self.SPLICE_GRIDS[1] * PAIRS_PER_SECTOR))
        m.boot()
        for _ in range(800):
            m.run_frame()
        return m

    @staticmethod
    def _r32(m, a):
        return ((m.bus.read8(a) << 24) | (m.bus.read8(a + 1) << 16) |
                (m.bus.read8(a + 2) << 8) | m.bus.read8(a + 3))

    def test_format_blank_cartridge(self):
        from ql.sys.mdv import (PAIRS_PER_SECTOR, ST_BAD, ST_FREE, ST_MAP)
        m = self._booted_blank_machine()
        cart = m.zx8302.mdv.cart

        sx_base = self._r32(m, 0x2807C)
        font = self._r32(m, sx_base + 0x28)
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
            m.type_line('format mdv1_testfmt')
            m.run(3000)
            m.type_line('dir mdv1_')
            m.run(400)
        finally:
            m.bus.read8 = orig_read8
        out = []
        for c in chars:
            if not out or out[-1] != c:
                out.append(c)
        text = ''.join(out)
        self.assertNotIn('format failed', text,
                         'ROM reported format failure (console %r)' % text)
        self.assertIn('sectors', text,
                      'ROM did not report the sector count (console %r)'
                      % text)
        self.assertIn('testfmt', text,
                      'DIR did not show the formatted medium (console %r)'
                      % text)

        # the image is a valid scattered QDOS medium
        self.assertTrue(m.zx8302.mdv.dirty)
        good = [p for p in range(cart.n_sectors)
                if cart.raw_sector(p)[10] == 0xFF
                and cart.raw_sector(p)[11] == 0xFF and cart.hdr_ck_ok(p)]
        self.assertGreaterEqual(len(good), 200,
                                'only %d valid sector headers' % len(good))
        # splice grids stay blank
        for g in range(*self.SPLICE_GRIDS):
            self.assertNotEqual(cart.raw_sector(g)[10:12], b'\xff\xff',
                                'splice grid %d was written' % g)
        # map sector exists, names the medium, and has a sane map
        mp = cart.sector_at(0)
        self.assertIsNotNone(mp, 'no sector numbered 0 (map)')
        self.assertEqual(cart.medium_name(mp), 'testfmt')
        sec = cart.raw_sector(mp)
        self.assertTrue(cart.blk_ck_ok(mp) and cart.data_ck_ok(mp))
        words = [(sec[52 + 2 * i], sec[53 + 2 * i]) for i in range(256)]
        self.assertEqual(words[0][0], ST_MAP)
        n_free = sum(1 for w in words if w[0] == ST_FREE)
        n_bad = sum(1 for w in words if w[0] == ST_BAD)
        self.assertGreaterEqual(n_free, 200)
        self.assertGreaterEqual(n_bad, 1, 'no bad sector (splice unseen)')


@unittest.skipUnless(os.environ.get('QL_SLOW_TESTS'),
                     'slow ROM boot test; set QL_SLOW_TESTS=1')
@unittest.skipUnless(
    os.path.exists(os.path.join(os.path.dirname(__file__),
                                '..', '..', 'roms', 'Minerva_1.98a1.bin')),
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
        with open(os.path.join(os.path.dirname(__file__),
                               '..', '..', 'roms',
                               'Minerva_1.98a1.bin'), 'rb') as f:
            m.load_rom(f.read())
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
        with open(os.path.join(os.path.dirname(__file__),
                               '..', '..', 'roms',
                               'Minerva_1.98a1.bin'), 'rb') as f:
            m.load_rom(f.read())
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


def _try_import_pygame():
    try:
        import pygame          # noqa: F401
        return True
    except ImportError:
        return False


class TestPygameFrontendSmoke(unittest.TestCase):
    """Milestone 40: the pygame front-end's display/keyboard loop,
    driven through its test seams (event_source / max_frames). A stub
    pygame module proves main()'s wiring (chord-model events ->
    keyboard, run_frame -> surface blit pipeline) without the real
    library [S]; the real-pygame run is a local-shakedown item (works
    with the SDL dummy driver, gated below)."""

    ROM = os.path.join(os.path.dirname(__file__), '..', '..',
                       'roms', 'Minerva_1.98a1.bin')

    @classmethod
    def setUpClass(cls):
        import ql.frontends.pygame_fe as fe
        cls.fe = fe
        cls._orig_machine = fe.QLMachine
        cls.machines = []

        class Recording(cls._orig_machine):
            def __init__(self):
                super().__init__()
                kb = self.keyboard
                cls.machines.append(self)
                self.calls = []

                def rec(fn, name):
                    def wrapper(*a, **kw):
                        self.calls.append((name,) + tuple(a))
                        return fn(*a, **kw)
                    return wrapper
                kb.type_char = rec(kb.type_char, 'type_char')
                kb.key_down = rec(kb.key_down, 'key_down')
                kb.key_up = rec(kb.key_up, 'key_up')

        fe.QLMachine = Recording

    @classmethod
    def tearDownClass(cls):
        cls.fe.QLMachine = cls._orig_machine

    @staticmethod
    def _stub_pygame(blits):
        """Minimal stub of the pygame surface main() touches."""
        class Surf:
            def __init__(self, payload):
                self.payload = payload

        class Screen:
            def blit(self, surf, pos):
                blits.append((surf.payload, pos))

        class Clock:
            def tick(self, fps):
                pass

        import types
        pg = types.ModuleType('pygame')
        pg.init = lambda: None
        pg.quit = lambda: None
        pg.QUIT, pg.KEYDOWN, pg.KEYUP = 12, 2, 3
        pg.K_ESCAPE, pg.K_F12 = 27, 4
        pg.K_LEFT, pg.K_RETURN = 276, 13
        disp = types.SimpleNamespace(
            set_mode=lambda wh: Screen(), set_caption=lambda t: None,
            flip=lambda: None)
        pg.display = disp
        pg.event = types.SimpleNamespace(get=lambda: [])
        pg.time = types.SimpleNamespace(Clock=Clock)
        pg.image = types.SimpleNamespace(
            frombuffer=lambda fb, wh, fmt: Surf((fb, wh)))
        pg.transform = types.SimpleNamespace(scale=lambda s, wh: s)
        pg.key = types.SimpleNamespace(
            set_repeat=lambda *a: None,
            name=lambda k: {
                276: 'left arrow', 13: 'return'}.get(k, chr(k)))
        return pg

    def _run(self, events_by_frame, frames=40, scale=1, mixer=None):
        """Run pygame_fe.main under the stub pygame; returns
        (exit_code, machine, blits)."""
        blits = []
        pg = self._stub_pygame(blits)
        if mixer is not None:
            pg.mixer = mixer
        evs = list(events_by_frame)

        def event_source():
            return evs.pop(0) if evs else []
        import types, sys as _sys
        self.machines.clear()
        _sys.modules['pygame'] = pg
        try:
            code = self.fe.main(['--rom', self.ROM, '--scale',
                                 str(scale)],
                                event_source=event_source,
                                max_frames=frames)
        finally:
            _sys.modules.pop('pygame', None)
        return code, (self.machines[0] if self.machines else None), blits

    def test_arrow_name_normalisation(self):
        """pygame.key.name(K_LEFT) is 'left arrow' but HOST_KEYS maps
        'left' — the front-end must normalise or arrows are dead."""
        self.assertEqual(self.fe._norm_key_name('left arrow'), 'left')
        self.assertEqual(self.fe._norm_key_name('return'), 'return')

    def test_loop_renders_and_maps_keys(self):
        import types
        kd = lambda key, uni: types.SimpleNamespace(
            type=2, key=key, unicode=uni)
        ku = lambda key: types.SimpleNamespace(type=3, key=key)
        code, m, blits = self._run([
            [kd(ord('p'), 'p'), ku(ord('p'))],       # printable char
            [kd(276, '')], [ku(276)],                # cursor key
            [kd(13, '\r'), ku(13)],                  # ENTER (no unicode)
            [], [], [], [], [], [], [],
        ], frames=10)
        self.assertEqual(code, 0)
        self.assertIsNotNone(m)
        # display pipeline: one blit per frame, framebuffer-sized
        self.assertEqual(len(blits), 10)
        fb, (w, h) = blits[0][0]
        self.assertEqual(len(fb), w * h * 3)
        # keyboard mapping through the seams: printables go through
        # the chord model (press_chord -> key_down of the base key,
        # released by the matching KEYUP)
        self.assertIn(('key_down', 'P'), m.calls)
        self.assertIn(('key_up', 'P'), m.calls)
        self.assertIn(('key_down', 'left'), m.calls)    # normalised!
        self.assertIn(('key_up', 'left'), m.calls)
        self.assertIn(('key_down', 'return'), m.calls)  # HOST_KEYS

    def test_f12_quits_immediately(self):
        # QUIT/F12 stop the loop BEFORE the frame renders (the QL ESC
        # key is a real typing key and must NOT quit)
        import types
        quit_ev = types.SimpleNamespace(type=2, key=4, unicode='')
        code, m, blits = self._run([[quit_ev]], frames=100)
        self.assertEqual(code, 0)
        self.assertEqual(len(blits), 0)   # quit before any frame

    def test_audio_chunk_queued_to_mixer(self):
        # Milestone 41: the buzzer waveform frame the machine renders
        # (ql.audio.mixer, 8-bit unsigned mono, one frame per run_frame)
        # is queued to pygame.mixer — pre_init/init with the mixer's
        # own format, then Sound(buffer=chunk).play() each frame.
        import types
        sounds = []

        class Sound:
            def __init__(self, buffer=b''):
                sounds.append(bytes(buffer))

            def play(self):
                pass

        mixer = types.SimpleNamespace(
            pre_init=lambda *a: None, init=lambda: None,
            Sound=Sound)
        code, m, blits = self._run([], frames=3, mixer=mixer)
        self.assertEqual(code, 0)
        self.assertEqual(len(blits), 3)
        self.assertEqual(len(sounds), 3)          # one chunk per frame
        for chunk in sounds:
            self.assertEqual(len(chunk), SAMPLES_PER_FRAME)

    def test_mixer_failure_runs_silent(self):
        # Missing or failing mixer audio must never kill the loop.
        import types
        def boom():
            raise RuntimeError('no audio device')
        mixer = types.SimpleNamespace(
            pre_init=lambda *a: None, init=boom)
        code, m, blits = self._run([], frames=3, mixer=mixer)
        self.assertEqual(code, 0)
        self.assertEqual(len(blits), 3)           # loop survived


@unittest.skipUnless(os.environ.get('QL_SLOW_TESTS'),
                     'slow ROM boot test; set QL_SLOW_TESTS=1')
@unittest.skipUnless(os.path.exists(os.path.join(
    os.path.dirname(__file__), '..', '..', 'roms',
    'Minerva_1.98a1.bin')), 'Minerva ROM image not present')
@unittest.skipUnless(os.path.exists(os.path.join(
    os.path.dirname(__file__), '..', '..', 'resources', 'mdv',
    'SPACEINV.MDV')), 'SPACEINV.MDV not present')
class TestMinervaMDVGame(unittest.TestCase):
    """Milestone 45 / M-D: boot a freeware game from a real .mdv
    cartridge. Minerva's sb_start opens `mdv1_boot` at reset when the
    medium has one [C: sb/start.asm], so attaching the bundled
    freeware Space Invaders image (resources/mdv/SPACEINV.MDV, PD via
    Neal Card's vDrive collection) and booting starts the game through
    the real bitstream read path. The test asserts the game screen is
    on (non-trivial graphics), animates over time, and responds to
    injected keys (SPACE to fire), then saves a screenshot artifact."""

    def _booted_game_machine(self):
        m = QLMachine()
        m.zx8302.set_rtc_from_host = lambda: None
        with open(os.path.join(os.path.dirname(__file__),
                               '..', '..', 'roms',
                               'Minerva_1.98a1.bin'), 'rb') as f:
            m.load_rom(f.read())
        with open(os.path.join(os.path.dirname(__file__),
                               '..', '..', 'resources', 'mdv',
                               'SPACEINV.MDV'), 'rb') as f:
            m.attach_mdv(f.read())
        m.boot()
        for _ in range(800):
            m.run_frame()
        return m

    @staticmethod
    def _render(m):
        return m.zx8301.render()

    @staticmethod
    def _nonblack(rgb):
        return sum(1 for i in range(0, len(rgb), 3)
                   if rgb[i:i + 3] != b'\x00\x00\x00')

    def test_spaceinv_autoboots_and_plays(self):
        import hashlib
        m = self._booted_game_machine()
        # Poll until the game field is on screen. Timing measured on
        # this emulator: boot banner (512x256) until ~frame 500, a
        # full-white title flash (~65536 nonblack) around 600-800,
        # then the play field (256x256, ~2700-3700 nonblack) from
        # ~900 -- but it only stays up while the game is alive, so
        # nudge with SPACE while polling in case it waits for a key.
        w = h = 0
        rgb1 = b''
        nb1 = 0
        for chunk in range(20):          # up to 2000 more frames
            m.run(100)
            if chunk % 3 == 2:
                m.keyboard.type_char(' ')
            w, h, rgb1 = self._render(m)
            nb1 = self._nonblack(rgb1)
            if w == 256 and 1000 < nb1 < 40000:
                break
        self.assertTrue(w == 256 and nb1 > 1000,
                        'game field not showing after autoboot '
                        '(w=%d nonblack=%d)' % (w, nb1))
        d1 = hashlib.sha256(rgb1).hexdigest()
        # injected input: SPACE fires; the field must react (shots
        # fly, aliens move) i.e. the render changes after keypresses
        responded = False
        for _ in range(6):
            m.keyboard.type_char(' ')
            m.run(120)
            rgb2 = self._render(m)[2]
            if hashlib.sha256(rgb2).hexdigest() != d1:
                responded = True
                break
        self.assertTrue(responded, 'game did not respond to SPACE input')
        # the game keeps animating after input (aliens/shots move for
        # several hundred frames; compare 300 frames later, mid-run)
        m.run(300)
        rgb3 = self._render(m)[2]
        self.assertNotEqual(hashlib.sha256(rgb3).hexdigest(), d1,
                            'game froze mid-run')
        # keep playing for a while (no hang/crash); then screenshot
        for _ in range(4):
            m.keyboard.type_char(' ')
            m.run(100)
        w, h, rgb5 = self._render(m)
        # screenshot artifact (deterministic: RTC disabled, scripted keys)
        import struct, zlib
        shot = os.path.join(os.path.dirname(__file__), '..', '..',
                            'screenshots', '05-spaceinv.png')
        raw = b''.join(b'\x00' + rgb5[y * w * 3:(y + 1) * w * 3]
                       for y in range(h))

        def chunk(t, d):
            c = struct.pack('>I', len(d)) + t + d
            return c + struct.pack('>I', zlib.crc32(t + d) & 0xFFFFFFFF)

        with open(shot, 'wb') as f:
            f.write(b'\x89PNG\r\n\x1a\n')
            f.write(chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2,
                                               0, 0, 0)))
            f.write(chunk(b'IDAT', zlib.compress(raw)))
            f.write(chunk(b'IEND', b''))


@unittest.skipUnless(os.environ.get('QL_SLOW_TESTS'),
                     'slow ROM boot test; set QL_SLOW_TESTS=1')
@unittest.skipUnless(os.path.exists(os.path.join(
    os.path.dirname(__file__), '..', '..', 'roms',
    'Minerva_1.98a1.bin')), 'Minerva ROM image not present')
class TestMinervaSpeedCalibration(unittest.TestCase):
    """Spec S6: benchmark-pin the speed model against a known
    SuperBASIC loop. Boots Minerva, waits for a live prompt (probe
    'print 6*7' -> '42' on the console), then runs a long
    `FOR i=1 TO 100000000: NEXT i` for a fixed 300-frame window while
    counting executed instructions, once under the legacy conformance
    budget (150000 core units/frame) and once under `realtime=True`
    (37500 bus slots/frame + ZX8301 contention pinned to
    STOLEN_FRACTION_PAL, ql/sys/contention.py). The loop's slots per
    iteration cancel in the ratio, so

        steps_per_frame_realtime / steps_per_frame_legacy
            == 37500 * (1 - f_eff) / 150000

    with f_eff <= STOLEN_FRACTION_PAL (ROM fetches are uncontended, so
    the SuperBASIC interpreter loop is only partly slowed); the fully
    RAM-bound lower bound is 11520/150000 ~ 0.077. Measured ~0.15.
    This validates both the 4-clock bus-slot time base and the
    hardware-derived contention factor end to end through the ROM."""

    WINDOW = 300

    @staticmethod
    def _r32(m, a):
        return ((m.bus.read8(a) << 24) | (m.bus.read8(a + 1) << 16) |
                (m.bus.read8(a + 2) << 8) | m.bus.read8(a + 3))

    def _bench(self, realtime, boot_frames):
        m = QLMachine(realtime=realtime)
        m.zx8302.set_rtc_from_host = lambda: None
        with open(os.path.join(os.path.dirname(__file__),
                               '..', '..', 'roms',
                               'Minerva_1.98a1.bin'), 'rb') as f:
            m.load_rom(f.read())
        m.boot()
        m.run(boot_frames)
        sx_base = self._r32(m, 0x2807C)         # sv_chtop [C: inc/sv]
        font = self._r32(m, sx_base + 0x28)     # default font [C: inc/sx]
        orig_read8 = m.bus.read8
        chars = []
        def spy(addr):
            if font <= addr < font + 9 * 256:
                d = addr - font - 2
                if d >= 0 and d % 9 == 0:
                    chars.append(chr(d // 9 + 31))
            return orig_read8(addr)
        m.bus.read8 = spy
        def console():
            out = []
            for c in chars:
                if not out or out[-1] != c:
                    out.append(c)
            return ''.join(out)
        try:
            # wait for a live prompt: 'print 6*7' must answer '42'
            m.type_line('print 6*7', settle=5)
            for _ in range(60):                 # up to 3000 frames
                m.run(50)
                if '42' in console():
                    break
            self.assertIn('42', console(),
                          'no prompt after boot (console=%r)'
                          % console()[-80:])
            # run the benchmark loop for a fixed window, counting steps
            m.type_line('FOR i=1 TO 100000000: NEXT i', settle=5)
            steps = [0]
            orig_step = m.cpu.step
            def counting_step():
                steps[0] += 1
                orig_step()
            m.cpu.step = counting_step
            c0 = m.cpu.cycles
            m.run(self.WINDOW)
            m.cpu.step = orig_step
            c1 = m.cpu.cycles
        finally:
            m.bus.read8 = orig_read8
        return (steps[0] / float(self.WINDOW),     # instructions/frame
                (c1 - c0) / float(self.WINDOW))    # core units/frame

    def test_realtime_matches_pinned_budget_ratio(self):
        sp_legacy, sl_legacy = self._bench(False, 800)
        sp_rt, sl_rt = self._bench(True, 4000)
        # budget plumbing: core units per frame
        self.assertGreater(sl_legacy, 140000)
        self.assertLess(sl_legacy, 160000)
        self.assertGreater(sl_rt, 30000)
        self.assertLess(sl_rt, 45000)
        # work per frame ratio == effective budget ratio (loop slots
        # cancel); lower bound = fully RAM-bound 11520/150000 ~ 0.077
        ratio = sp_rt / sp_legacy
        lower = 11520.0 / 150000.0             # ~0.077 [S, see class doc]
        self.assertGreater(sp_legacy, 10000)    # loop really running
        self.assertGreater(ratio, lower * 0.5,
                           'steps/frame ratio %.3f below %.3f '
                           '(legacy %.0f rt %.0f)' % (ratio, lower,
                                                      sp_legacy, sp_rt))
        self.assertLess(ratio, 0.6,
                        'realtime not slower than legacy: ratio %.3f '
                        '(legacy %.0f rt %.0f)' % (ratio, sp_legacy, sp_rt))


@unittest.skipUnless(os.environ.get('QL_SLOW_TESTS'),
                     'slow ROM boot test; set QL_SLOW_TESTS=1')
@unittest.skipUnless(os.path.exists(os.path.join(
    os.path.dirname(__file__), '..', '..', 'roms',
    'Minerva_1.98a1.bin')), 'Minerva ROM image not present')
@unittest.skipUnless(_try_import_pygame(), 'pygame not installed')
class TestPygameRealSmoke(unittest.TestCase):
    """Milestone 40, local shakedown: the REAL pygame library driving
    the front-end loop under the SDL dummy video driver (no display
    needed): the machine boots for 1000 frames, the display pipeline
    runs every frame, and screen RAM shows the Minerva boot output."""

    def test_dummy_driver_boot(self):
        os.environ.setdefault('SDL_VIDEODRIVER', 'dummy')
        os.environ.setdefault('SDL_AUDIODRIVER', 'dummy')
        import ql.frontends.pygame_fe as fe
        rom = os.path.join(os.path.dirname(__file__), '..', '..',
                           'roms', 'Minerva_1.98a1.bin')
        machines = []
        orig = fe.QLMachine

        class Recording(orig):
            def __init__(self):
                super().__init__()
                machines.append(self)
        fe.QLMachine = Recording
        try:
            code = fe.main(['--rom', rom], max_frames=1000)
        finally:
            fe.QLMachine = orig
        self.assertEqual(code, 0)
        self.assertEqual(len(machines), 1)
        m = machines[0]
        nz = sum(1 for a in range(0x20000, 0x28000)
                 if m.bus.read8(a) != 0)
        self.assertGreater(nz, 500,
                           'screen RAM nearly empty: the boot output '
                          'did not reach the display (%d bytes)' % nz)


if __name__ == '__main__':
    unittest.main()
