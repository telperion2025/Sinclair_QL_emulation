# Copyright (c) 2026 Andrew Christison. MIT licence, see LICENSE.
"""Unit tests for the MCS-48 core (ql/ipc/mcs48.py).

Each test builds a tiny program in RAM-as-ROM and checks state. The
opcode encodings follow the Intel MCS-48 matrix (see core docstring).
Firmware smoke test uses resources/ipc8049.bin.b64 (reconstructed from
the JV 970715 disassembly; skip if absent).
"""
import base64
import os
import unittest

from ql.ipc.mcs48 import MCS48

FW = os.path.join(os.path.dirname(__file__), '..', '..',
                  'resources', 'ipc8049.bin.b64')


def cpu_with(*prog, start=0, **kw):
    rom = bytearray(0x800)
    rom[start:start + len(prog)] = bytes(prog)
    return MCS48(bytes(rom), **kw)


class TestMoves(unittest.TestCase):
    def test_mov_imm_and_registers(self):
        c = cpu_with(0xBB, 0x5A,          # MOV R3,#$5A
                     0xFB,                # MOV A,R3
                     0xAB,                # MOV R3,A
                     0x00)
        c.run(3)
        self.assertEqual(c.a, 0x5A)
        self.assertEqual(c.r(3), 0x5A)

    def test_indirect(self):
        c = cpu_with(0xB8, 0x30,          # MOV R0,#$30
                     0xB0, 0x99,          # MOV @R0,#$99
                     0xF0,                # MOV A,@R0
                     0x00)
        c.run(3)
        self.assertEqual(c.a, 0x99)
        self.assertEqual(c.ram[0x30], 0x99)

    def test_xch_and_xchd(self):
        c = cpu_with(0x23, 0xAB,          # MOV A,#$AB
                     0xB8, 0x40,          # MOV R0,#$40
                     0xB0, 0x37,          # MOV @R0,#$37
                     0x20,                # XCH A,@R0
                     0x00)
        c.run(4)
        self.assertEqual(c.a, 0x37)
        self.assertEqual(c.ram[0x40], 0xAB)
        c2 = cpu_with(0x23, 0xAB, 0xB8, 0x41, 0xB0, 0x39, 0x30)
        c2.run(4)   # XCHD: low nibbles AB<->39
        self.assertEqual(c2.a, 0xA9)
        self.assertEqual(c2.ram[0x41], 0x3B)

    def test_psw_moves(self):
        c = cpu_with(0x97,                # CLR C
                     0xC7,                # MOV A,PSW
                     0x00)
        c.run(2)
        self.assertEqual(c.a & 0x80, 0)
        self.assertEqual(c.a & 0x08, 0x08)   # b3 reads as 1

    def test_mov_a_t(self):
        c = cpu_with(0x62, 0x42, 0x00)    # MOV T,A / MOV A,T
        c.a = 0x55
        c.run(2)
        self.assertEqual(c.a, 0x55)


class TestALU(unittest.TestCase):
    def test_add_flags(self):
        c = cpu_with(0x23, 0x3C, 0x68, 0x00)  # A=#$3C; ADD A,R0 (R0=0)
        c.run(3)
        self.assertEqual(c.a, 0x3C)
        c2 = cpu_with(0x23, 0xF0, 0x03, 0x33, 0x00)  # A=#$F0; ADD A,#$33
        c2.run(3)
        self.assertEqual(c2.a, 0x23)
        self.assertEqual(c2.cy, 1)     # carry out
        self.assertEqual(c2.ac, 0)     # 0+3 no aux carry

    def test_addc(self):
        c = cpu_with(0x23, 0x0F, 0x97, 0x13, 0x01, 0x00)  # A=#0F,CLR C,ADDC #1
        c.run(4)
        self.assertEqual(c.a, 0x10)
        self.assertEqual(c.ac, 1)

    def test_logic_groups(self):
        c = cpu_with(0x23, 0xF0, 0x53, 0x3C, 0x43, 0x03, 0xD3, 0x50, 0x00)
        c.run(5)  # ((F0 & 3C) | 03) ^ 50
        self.assertEqual(c.a, ((0xF0 & 0x3C) | 0x03) ^ 0x50)
        self.assertEqual(c.a, 0x63)

    def test_inc_dec(self):
        c = cpu_with(0x27, 0x07, 0xC8, 0x00)  # CLR A; DEC A; DEC R0
        c.run(3)
        self.assertEqual(c.a, 0xFF)
        self.assertEqual(c.r(0), 0xFF)

    def test_cpl_a_and_swap(self):
        c = cpu_with(0x23, 0x3C, 0x37, 0x47, 0x00)
        c.run(4)   # 3C -> CPL -> C3 -> SWAP -> 3C
        self.assertEqual(c.a, 0x3C)

    def test_rotates(self):
        c = cpu_with(0x23, 0x81, 0xE7, 0x77, 0x00)  # RL, RR
        c.run(3)
        self.assertEqual(c.a, 0x81)
        c2 = cpu_with(0x97, 0x23, 0x80, 0xF7, 0x00)  # CLR C; A=#80; RLC
        c2.run(4)
        self.assertEqual(c2.a, 0x00)
        self.assertEqual(c2.cy, 1)
        c3 = cpu_with(0x23, 0x01, 0x67, 0x00)  # RRC
        c3.run(3)
        self.assertEqual(c3.a, 0x00)
        self.assertEqual(c3.cy, 1)

    def test_da_a(self):
        # 0x0F + 0x01 = 0x10 with AC set -> decimal adjust gives 0x16
        c = cpu_with(0x23, 0x0F, 0x03, 0x01, 0x57, 0x00)
        c.run(4)
        self.assertEqual(c.a, 0x16)
        # 0x99 + 0x99 = 0x32 carry -> DA gives 0x98? canonical: BCD 99+99
        c2 = cpu_with(0x23, 0x99, 0x03, 0x99, 0x57, 0x00)
        c2.run(4)
        self.assertEqual(c2.a, 0x98)
        self.assertEqual(c2.cy, 1)


class TestBranch(unittest.TestCase):
    def test_jmp_pages(self):
        c = cpu_with(0xA4, 0x10)          # JMP $510 (page 5 in opcode)
        c.step()
        self.assertEqual(c.pc, 0x510)

    def test_call_retr(self):
        # CALL $304 (page 3), which RETRs
        rom = bytearray(0x800)
        rom[0] = 0x74                     # CALL page 3
        rom[1] = 0x04
        rom[2] = 0x00
        rom[3] = 0x00
        rom[0x304] = 0x93                 # RETR
        c = MCS48(bytes(rom))
        c._psw_set(7, 1)                  # CY=1 gets saved/restored
        c.step()                          # CALL
        self.assertEqual(c.pc, 0x304)
        self.assertEqual(c.sp, 1)
        c.step()                          # RETR
        self.assertEqual(c.pc, 2)
        self.assertEqual(c.sp, 0)
        self.assertEqual(c.cy, 1)

    def test_jcc_taken_not_taken(self):
        c = cpu_with(0x23, 0x00, 0xC6, 0x08, 0x00, 0x00, 0x00, 0x00, 0x00)
        c.run(2)   # CLR A; JZ +8
        self.assertEqual(c.pc, 0x08)
        c2 = cpu_with(0x23, 0x01, 0xC6, 0x08, 0x00)
        c2.run(2)  # A=1; JZ not taken
        self.assertEqual(c2.pc, 0x04)

    def test_jb_and_djnz(self):
        c = cpu_with(0x23, 0x04, 0x52, 0x06, 0x00, 0x00, 0x00)
        c.run(2)   # A=4; JB2 -> 6
        self.assertEqual(c.pc, 0x06)
        c2 = cpu_with(0xB8, 0x03, 0xE8, 0x06, 0x00, 0x00, 0x00, 0x00)
        c2.run(2)  # R0=3; DJNZ R0 -> 6 taken
        self.assertEqual(c2.pc, 0x06)
        self.assertEqual(c2.r(0), 2)

    def test_jmpp(self):
        rom = bytearray(0x800)
        rom[0] = 0x23                     # MOV A,#$10
        rom[1] = 0x10
        rom[2] = 0xB3                     # JMPP @A: reads page-0 table @ $10
        rom[0x10] = 0x50                  # table entry -> $050
        c = MCS48(bytes(rom))
        c.run(2)
        self.assertEqual(c.pc, 0x50)

    def test_movp_page3(self):
        rom = bytearray(0x800)
        rom[0x305] = 0x77
        rom[0:4] = bytes([0x23, 0x05, 0xE3, 0x00])  # A=5; MOVP3
        c = MCS48(bytes(rom))
        c.run(2)
        self.assertEqual(c.a, 0x77)


class TestMachineFeatures(unittest.TestCase):
    def test_ports(self):
        reads = []

        def pin(p, latch):
            reads.append(p)
            return 0x5A
        c = cpu_with(0x09, 0x3A, 0x00, port_in=pin)  # IN A,P1; OUTL P2,A
        c.run(2)
        self.assertEqual(c.a, 0x5A)      # 5A & latch FF
        self.assertEqual(c.p2, 0x5A)

    def test_anl_orl_ports(self):
        def pin(p, latch):
            return latch
        c = cpu_with(0x8A, 0x0F, 0x9A, 0xF8, 0x00, port_in=pin)
        c.run(3)   # ORL P2,#0F (FF->FF); ANL P2,#F8 -> F8
        self.assertEqual(c.p2, 0xF8)

    def test_movx_strobes(self):
        wr = []
        c = cpu_with(0x23, 0x42, 0x90, 0x80, 0x00,
                     bus_in=lambda: 0x99, bus_out=wr.append)
        c.run(3)   # MOV A,#$42; MOVX @R0,A (write); MOVX A,@R0 (read 0x99)
        self.assertEqual(wr, [0x42])
        self.assertEqual(c.a, 0x99)

    def test_bank_select(self):
        c = cpu_with(0xB8, 0x11,          # MOV R0,#$11 (bank0)
                     0xD5,                # SEL RB1
                     0xB8, 0x22,          # MOV R0,#$22 (bank1)
                     0xC5,                # SEL RB0
                     0xF8,                # MOV A,R0
                     0x00)
        c.run(5)
        self.assertEqual(c.a, 0x11)
        self.assertEqual(c.ram[0x18], 0x22)

    def test_stack_wrap(self):
        rom = bytearray(0x800)
        for page in range(8):
            rom[page * 0x100] = 0x14     # CALL page+1.. (wrap: 74=CALL page7)
            rom[page * 0x100 + 1] = 0x00
        rom[0x700] = 0x74                 # CALL page 3 again (SP wraps)
        rom[0x701] = 0x00
        rom[0x300] = 0x00
        rom[0x301] = 0x00
        c = MCS48(bytes(rom))
        for _ in range(10):
            c.step()
        # SP is 3 bits: 8 calls wrap to 0 without error
        self.assertLessEqual(c.sp, 7)

    def test_timer_and_interrupt(self):
        # EN TCNTI + STRT T, run > 32*256 cycles -> TF, vector $007
        c = cpu_with(0x25, 0x55, 0x00, 0x00, 0x00, 0x00, 0x00)
        c.ram[0x07] = 0x00               # (vector code area is ROM, not RAM)
        # vector $007 -> opcode there is 0x00 (NOP) in our ROM; check in_isr
        for _ in range(100):
            c.step()
        self.assertEqual(c.timer_mode, 1)
        # 100 instructions * ~1.5 cyc > 32*... not enough; run more
        for _ in range(10000):
            if c.in_isr:
                break
            c.step()
        self.assertEqual(c.in_isr, 1)
        self.assertEqual(c.pc, 0x007)

    def test_ext_interrupt(self):
        c = cpu_with(0x05, 0x00, 0x00, int_level=lambda: 0)
        c.step()
        c.step()
        self.assertEqual(c.in_isr, 1)
        self.assertEqual(c.pc, 0x003)


class TestFirmware(unittest.TestCase):
    def _rom(self):
        if not os.path.exists(FW):
            return None
        with open(FW) as f:
            return base64.b64decode(f.read())

    def test_firmware_boots_to_idle(self):
        rom = self._rom()
        if rom is None:
            self.skipTest('ipc8049.bin.b64 not present')
        self.assertEqual(len(rom), 0x800)
        c = MCS48(rom)
        pc_hist = set()
        for _ in range(20000):
            pc_hist.add(c.pc)
            c.step()
        # idle loop after IPCinit: $043/$04A wait + $500 scan + $600 dispatch
        for expect in (0x043, 0x04A, 0x500, 0x600):
            self.assertIn(expect, pc_hist, 'expected %03X in trace' % expect)
        # init law: P2.1 low (speaker enabled), P2.7 high (COMDATA idle)
        self.assertEqual(c.p2 & 0x02, 0x00)
        self.assertEqual(c.p2 & 0x80, 0x80)

class TestMCS48Correctness(unittest.TestCase):
    """Regressions for MCS-48 semantics fixed in the review pass."""

    def test_mov_psw_a_loads_sp_and_keeps_f1(self):
        # [C: MAME mov_psw_a] A7-4 -> flags, A2-0 -> SP; F1 is a
        # separate flag and bit 3 always reads 1 via MOV A,PSW.
        c = cpu_with(0x23, 0x05,          # MOV A,#$05
                     0xD7,                # MOV PSW,A
                     0xC7,                # MOV A,PSW
                     0x00)
        c.f1 = 1
        c.run(3)
        self.assertEqual(c.sp, 5)
        self.assertEqual(c.f1, 1)          # old code copied A3 into F1
        self.assertEqual(c.a & 0x08, 0x08)  # b3 reads as 1

    def test_timer_counts_real_instruction_cycles(self):
        # 16 two-byte instructions = 32 cycles = one timer tick. The
        # old core ticked one cycle per instruction and saw only 16.
        prog = [0x55]                      # STRT T
        prog += [0x23, 0x00] * 16          # MOV A,#0 (2 cycles each)
        c = cpu_with(*prog)
        c.run(17)
        self.assertEqual(c.t, 1)
        self.assertEqual(c.timer_prescale, 1)

    def test_counter_catches_short_t1_pulse(self):
        # Counter mode samples T1 once per CYCLE, not once per instruction.
        calls = [0]

        def t1():
            calls[0] += 1
            return 0 if calls[0] == 2 else 1

        c = cpu_with(0x45, 0x23, 0x00, 0x00, t1_level=t1)  # STRT CNT
        c.t = 0xFF
        c.run(2)
        self.assertEqual(c.tf, 1)          # falling edge seen mid-instruction

    def test_external_int_priority(self):
        c = cpu_with(0x00, 0x00, int_level=lambda: 0)
        c.en_i = 1
        c.en_tcnti = 1
        c.timer_pending = 1                # both interrupts pending
        c.step()
        self.assertEqual(c.pc, 0x003)      # external INT wins
        self.assertEqual(c.timer_pending, 1)

    def test_overflow_with_irqs_disabled_is_not_latched(self):
        c = cpu_with(0x00)
        c.timer_mode = 1
        c.t = 0xFF
        c._tick_timer(32)
        self.assertEqual(c.tf, 1)          # JTF can still see it
        self.assertEqual(c.timer_pending, 0)
        c.en_tcnti = 1
        c.step()
        self.assertEqual(c.pc, 1)          # no spurious ISR


if __name__ == '__main__':
    unittest.main()
