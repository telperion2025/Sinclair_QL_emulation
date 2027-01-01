# Copyright (c) 2026 Andrew Christison. MIT licence, see LICENSE.
"""Tests for the 68008 core (ql.m68k.core). House style: stdlib unittest."""

import unittest
from ql.m68k.core import CPU, BYTE, WORD, LONG


class RAMBus:
    """Flat 1 MB RAM bus; open bus reads 0 (QL house default, per MAME)."""

    def __init__(self, size=0x100000):
        self.mem = bytearray(size)
        self.size = size

    def read8(self, addr):
        return self.mem[addr] if addr < self.size else 0

    def write8(self, addr, val):
        if addr < self.size:
            self.mem[addr] = val & 0xFF


def make_cpu(code, org=0x1000, vectors=None):
    bus = RAMBus()
    cpu = CPU(bus)
    # code is a list of 16-bit words (ints) or ('b', bytes) for byte streams
    addr = org
    for item in code:
        if isinstance(item, tuple):
            _, data = item
            bus.mem[addr:addr + len(data)] = data
            addr += len(data)
        else:
            bus.mem[addr] = (item >> 8) & 0xFF
            bus.mem[addr + 1] = item & 0xFF
            addr += 2
    if vectors:
        for v, target in vectors.items():
            bus.mem[v * 4] = (target >> 24) & 0xFF
            bus.mem[v * 4 + 1] = (target >> 16) & 0xFF
            bus.mem[v * 4 + 2] = (target >> 8) & 0xFF
            bus.mem[v * 4 + 3] = target & 0xFF
    cpu.pc = org
    cpu.a[7] = 0x80000
    return cpu, bus


class TestMove(unittest.TestCase):

    def test_move_byte(self):
        # move.b #$12, d0 ; move.b d0, $2000
        cpu, bus = make_cpu([0x123C, ('b', b'\x12'), 0x11C0 | 0x38, 0x2000])
        # simpler: use immediate EA (mode 7 reg 4): 0x103C <imm>, then move.b d0,(abs.w)
        cpu, bus = make_cpu([
            0x103C, 0x0012,          # move.b #$12,d0
            0x11C0, 0x2000,          # move.b d0,$2000
        ])
        cpu.step(); cpu.step()
        self.assertEqual(cpu.d[0], 0x12)
        self.assertEqual(bus.mem[0x2000], 0x12)

    def test_move_word_reg(self):
        cpu, _ = make_cpu([0x3C00])            # move.w d0,d6? d0->d6: 3C00 = move.w d0,d6
        cpu.d[0] = 0xBEEF
        cpu.step()
        self.assertEqual(cpu.d[6] & 0xFFFF, 0xBEEF)

    def test_move_long(self):
        cpu, bus = make_cpu([
            0x203C, 0x1234, 0x5678,   # move.l #$12345678,d0
            0x21C0, 0x2000,           # move.l d0,$2000 (abs.w)
        ])
        cpu.step(); cpu.step()
        self.assertEqual(cpu.d[0], 0x12345678)
        self.assertEqual(bus.mem[0x2000:0x2004], b'\x12\x34\x56\x78')

    def test_movea(self):
        # move.w #$1234,a0: opcode = 0x3000 | (0<<9) | (1<<6) | (7<<3) | 4 = 0x307C
        cpu, _ = make_cpu([0x307C, 0x1234])
        cpu.step()
        self.assertEqual(cpu.a[0], 0x1234)

    def test_movea_signextend(self):
        cpu, _ = make_cpu([0x307C, 0x8000])   # move.w #$8000,a0
        cpu.step()
        self.assertEqual(cpu.a[0], 0xFFFF8000)

    def test_moveq(self):
        cpu, _ = make_cpu([0x7024])           # moveq #$24,d0
        cpu.step()
        self.assertEqual(cpu.d[0], 0x24)
        self.assertEqual(cpu.z, 0)
        cpu2, _ = make_cpu([0x7080])          # moveq #$-128,d0
        cpu2.step()
        self.assertEqual(cpu2.d[0], 0xFFFFFF80)

    def test_move_indirect_predec(self):
        cpu, bus = make_cpu([
            0x103C, 0x00AA,          # move.b #$AA,d0
            0x1080,                   # move.b d0,(a0)  (a0=0x2000)
            0x1010,                   # move.b (a0),d0 -> reuse
        ])
        cpu.a[0] = 0x2000
        cpu.step(); cpu.step()
        self.assertEqual(bus.mem[0x2000], 0xAA)
        cpu.a[0] = 0x2000
        cpu.d[0] = 0
        cpu.step()
        self.assertEqual(cpu.d[0], 0xAA)

    def test_move_postinc(self):
        cpu, _ = make_cpu([0x1018])           # move.b (a0)+,d0
        cpu.a[0] = 0x2000
        cpu.step()
        self.assertEqual(cpu.a[0], 0x2001)

    def test_move_disp(self):
        cpu, bus = make_cpu([0x3028, 0x0010])  # move.w $10(a0),d0
        cpu.a[0] = 0x2000
        bus.mem[0x2010] = 0x12
        bus.mem[0x2011] = 0x34
        cpu.step()
        self.assertEqual(cpu.d[0] & 0xFFFF, 0x1234)


class TestALU(unittest.TestCase):

    def test_add_w_flags(self):
        cpu, _ = make_cpu([0x303C, 0x0001])   # add.w #$1,d0? encode add.w imm,d0
        # add.w #$0001,d0 = 0x0640? ADDI: 0x06ss mmmrrr with ss=10(W): 0x0640 000rrr
        # src imm mode 7 reg 4: 0x067C? no: 0x06 ss 111 100 -> 0x0678+? use simple:
        # addi.w #$7FFF,d0: 0x0678 7FFF? ADDI.W #x,D0 = 0x0678
        cpu, _ = make_cpu([0x0640, 0x7FFF])   # addi.w #$7fff,d0
        cpu.step()
        self.assertEqual(cpu.d[0], 0x7FFF)
        self.assertEqual((cpu.n, cpu.z, cpu.v, cpu.c), (0, 0, 0, 0))
        cpu2, _ = make_cpu([0x0640, 0x0001])
        cpu2.d[0] = 0x7FFF
        cpu2.step()
        self.assertEqual(cpu2.d[0], 0x8000)
        self.assertEqual((cpu2.n, cpu2.v, cpu2.c), (1, 1, 0))

    def test_sub_flags_borrow(self):
        cpu, _ = make_cpu([0x0440, 0x0001])   # subi.w #1,d0
        cpu.d[0] = 0
        cpu.step()
        self.assertEqual(cpu.d[0] & 0xFFFF, 0xFFFF)
        self.assertEqual((cpu.c, cpu.v), (1, 0))  # same-sign operands: no V

    def test_cmp_sets_flags_no_write(self):
        cpu, _ = make_cpu([0x0C40, 0x0005])   # cmpi.w #5,d0
        cpu.d[0] = 5
        cpu.step()
        self.assertEqual(cpu.z, 1)
        self.assertEqual(cpu.d[0], 5)

    def test_and_or_eor(self):
        cpu, _ = make_cpu([0x0240, 0x00F0])   # andi.w #$f0,d0
        cpu.d[0] = 0xFF
        cpu.step()
        self.assertEqual(cpu.d[0], 0xF0)
        cpu, _ = make_cpu([0x0040, 0x000F])   # ori.w #$0f,d0
        cpu.d[0] = 0xF0
        cpu.step()
        self.assertEqual(cpu.d[0], 0xFF)
        cpu, _ = make_cpu([0x0A40, 0x00FF])   # eori.w #$ff,d0
        cpu.d[0] = 0x0F
        cpu.step()
        self.assertEqual(cpu.d[0], 0xF0)

    def test_add_register(self):
        cpu, _ = make_cpu([0xD081])           # add.w d1,d0
        cpu.d[0] = 5
        cpu.d[1] = 7
        cpu.step()
        self.assertEqual(cpu.d[0], 12)

    def test_adda(self):
        cpu, _ = make_cpu([0xD1C0])           # adda.l d0,a0
        cpu.d[0] = 0x10
        cpu.a[0] = 0x2000
        cpu.step()
        self.assertEqual(cpu.a[0], 0x2010)

    def test_addq_subq(self):
        cpu, _ = make_cpu([0x5808])           # addq.l #4,a0
        cpu.a[0] = 0x2000
        cpu.step()
        self.assertEqual(cpu.a[0], 0x2004)
        cpu, _ = make_cpu([0x5140])           # subq.w #8,d0
        cpu.d[0] = 0x20
        cpu.step()
        self.assertEqual(cpu.d[0], 0x18)

    def test_neg_clr(self):
        cpu, _ = make_cpu([0x4240])           # clr.w d0
        cpu.d[0] = 0xFFFF
        cpu.step()
        self.assertEqual(cpu.d[0], 0)
        cpu, _ = make_cpu([0x4440])           # neg.w d0
        cpu.d[0] = 5
        cpu.step()
        self.assertEqual(cpu.d[0] & 0xFFFF, 0xFFFB)

    def test_tst(self):
        cpu, _ = make_cpu([0x4A40])           # tst.w d0
        cpu.d[0] = 0
        cpu.step()
        self.assertEqual(cpu.z, 1)

    def test_lea_pea(self):
        cpu, _ = make_cpu([0x41E8, 0x0004])   # lea 4(a0),a0
        cpu.a[0] = 0x2000
        cpu.step()
        self.assertEqual(cpu.a[0], 0x2004)
        cpu, bus = make_cpu([0x4878, 0x2000])  # pea $2000 (abs.w)
        cpu.a[7] = 0x80000
        cpu.step()
        self.assertEqual(cpu.rd32(0x7FFFC), 0x2000)


class TestBranch(unittest.TestCase):

    def test_bra_bsr_rts(self):
        cpu, _ = make_cpu([0x60FE])           # bra . (loop)
        pc = cpu.pc
        cpu.step()
        self.assertEqual(cpu.pc, pc)

    def test_bcc_taken_not_taken(self):
        cpu, _ = make_cpu([0x6704])           # beq +4 (z=0: not taken)
        pc0 = cpu.pc
        cpu.step()
        self.assertEqual(cpu.pc, pc0 + 2)     # pc advances past opcode word
        cpu, _ = make_cpu([0x66FE])           # bne . -> taken when z=0
        pc = cpu.pc
        cpu.step()
        self.assertEqual(cpu.pc, pc)
        cpu, _ = make_cpu([0x6602])           # bne +2
        pc0 = cpu.pc
        cpu.step()
        self.assertEqual(cpu.pc, pc0 + 4)

    def test_bsr_rts(self):
        # bsr +4 ; nop ; nop ; rts
        cpu, _ = make_cpu([0x6104, 0x4E71, 0x4E71, 0x4E75])
        pc0 = cpu.pc
        cpu.step()                            # bsr -> pc = pc0+6, push pc0+2
        self.assertEqual(cpu.pc, pc0 + 6)
        self.assertEqual(cpu.rd32(0x7FFFC), pc0 + 2)
        cpu.step()                            # rts
        self.assertEqual(cpu.pc, pc0 + 2)

    def test_dbcc(self):
        # DBcc displacement is relative to the EXTENSION WORD address
        # (not the following instruction as for Bcc), so a self-loop
        # "dbf d0,*" encodes FFFE - the idiom used by the ROMs' delay
        # loops (JM TIMER3, Minerva $42C).
        cpu, _ = make_cpu([0x51C8, 0xFFFE])   # dbf d0,self
        cpu.d[0] = 2
        pc0 = cpu.pc
        cpu.step()
        self.assertEqual(cpu.pc, pc0)          # branch back to loop start
        self.assertEqual(cpu.d[0] & 0xFFFF, 1)

    def test_scc(self):
        cpu, _ = make_cpu([0x57C0])           # seq d0
        cpu.z = 1
        cpu.step()
        self.assertEqual(cpu.d[0] & 0xFF, 0xFF)
        cpu, _ = make_cpu([0x57C0])
        cpu.z = 0
        cpu.step()
        self.assertEqual(cpu.d[0] & 0xFF, 0)


class TestMulDiv(unittest.TestCase):

    def test_mulu_muls(self):
        cpu, _ = make_cpu([0xC0C1])           # mulu.w d1,d0
        cpu.d[0] = 100
        cpu.d[1] = 200
        cpu.step()
        self.assertEqual(cpu.d[0], 20000)
        cpu, _ = make_cpu([0xC1C1])           # muls.w d1,d0
        cpu.d[0] = 0xFFFB                     # -5
        cpu.d[1] = 4
        cpu.step()
        self.assertEqual(cpu.d[0], 0xFFFFFFEC)  # -20

    def test_divu_divs(self):
        cpu, _ = make_cpu([0x80C1])           # divu.w d1,d0
        cpu.d[0] = 100
        cpu.d[1] = 7
        cpu.step()
        self.assertEqual(cpu.d[0], 0x0002000E)  # q=14, r=2

    def test_divzero_traps(self):
        cpu, bus = make_cpu([0x80C1], vectors={5: 0x3000})
        cpu.d[1] = 0
        cpu.step()
        self.assertEqual(cpu.pc, 0x3000)


class TestException(unittest.TestCase):

    def test_illegal(self):
        cpu, _ = make_cpu([0x4AFC], vectors={4: 0x3000})
        cpu.step()
        self.assertEqual(cpu.pc, 0x3000)
        self.assertEqual(cpu.s, 1)

    def test_privilege(self):
        # move sr,d0 (0x40C0) from user mode traps
        cpu, _ = make_cpu([0x40C0], vectors={8: 0x3000})
        cpu.s = 0
        cpu.step()
        self.assertEqual(cpu.pc, 0x3000)

    def test_trap(self):
        cpu, _ = make_cpu([0x4E41], vectors={33: 0x3000})  # trap #1
        cpu.step()
        self.assertEqual(cpu.pc, 0x3000)

    def test_lineA(self):
        cpu, _ = make_cpu([0xA000], vectors={10: 0x3000})
        cpu.step()
        self.assertEqual(cpu.pc, 0x3000)

    def test_interrupt_autovector(self):
        cpu, _ = make_cpu([0x4E71], vectors={26: 0x3000})  # level 2 -> vec 26
        cpu.pending_ipl = 2
        cpu.ipl_mask = 0
        # level 2 -> vector 26
        cpu.bus.mem[26 * 4:26 * 4 + 4] = bytes([0, 0, 0x30, 0x00])
        cpu.step()
        self.assertEqual(cpu.pc, 0x3000)
        self.assertEqual((cpu.sr >> 8) & 7, 2)  # mask raised to IRQ level

    def test_stop_wakes_on_interrupt(self):
        # Regression: STOP must wake when a level above the SR mask arrives.
        cpu, _ = make_cpu([0x4E72, 0x0000, 0x4E71], vectors={26: 0x3000})
        cpu.step()
        self.assertTrue(cpu.stopped)
        cpu.pending_ipl = 2
        cpu.ipl_mask = 0
        cpu.step()
        self.assertFalse(cpu.stopped)
        self.assertEqual(cpu.pc, 0x3000)

    def test_link_negative_displacement(self):
        # Regression: LINK used to ignore its extension word (always -4)
        # and apply the wrong sign.
        cpu, _ = make_cpu([0x4E50, 0xFFF8])     # link a0,#-8
        cpu.a[0] = 0x5000
        sp0 = cpu.a[7]
        cpu.step()
        self.assertEqual(cpu.a[0], sp0 - 4)     # a0 = sp after pushing old a0
        self.assertEqual(cpu.a[7], sp0 - 12)   # sp - 4 (push) - 8 (frame)

    def test_a7_byte_postinc_steps_two(self):
        # Regression: (a7)+ on byte size must keep SP word-aligned.
        cpu, _ = make_cpu([0x101F])             # move.b (a7)+,d0
        cpu.a[7] = 0x80000
        cpu.step()
        self.assertEqual(cpu.a[7], 0x80002)

    def test_address_error(self):
        cpu, _ = make_cpu([0x1010])           # move.b (a0),d0 is byte ok
        cpu.a[0] = 0x2000
        cpu.step()                            # fine
        cpu2, _ = make_cpu([0x3010])          # move.w (a0),d0 with odd a0
        cpu2.a[0] = 0x2001
        pc0, sr0 = cpu2.pc, cpu2.sr
        cpu2.step()
        self.assertEqual(cpu2.pc, cpu2.rd32(0x0C))  # vector 3 handler
        # [C: PRM] 68000 bus/address errors stack 14 bytes, not the
        # usual 6: status, fault address, instruction word, old SR, PC.
        sp = cpu2.a[7]
        self.assertEqual(cpu2.rd16(sp) & 0x10, 0x10)  # status: read
        self.assertEqual(cpu2.rd32((sp + 2) & 0xFFFFFFFF), 0x2001)
        self.assertEqual(cpu2.rd16((sp + 6) & 0xFFFFFFFF), 0x3010)
        self.assertEqual(cpu2.rd16((sp + 8) & 0xFFFFFFFF), sr0 & 0xFFFF)
        self.assertEqual(cpu2.rd32((sp + 10) & 0xFFFFFFFF), pc0)


class TestMisc(unittest.TestCase):

    def test_bitop_immediate_bit_number_is_low_byte(self):
        # Core bug 17 regression: the immediate bit number lives in the
        # LOW byte of the extension word [C: Minerva ROM $452C encodes
        # "bclr #pc..sclk,d2" as 0882 0001 and expects bit 1 cleared].
        cpu, _ = make_cpu([0x0882, 0x0001])    # bclr #1,d2
        cpu.d[2] = 0x03
        cpu.step()
        self.assertEqual(cpu.d[2] & 0xFFFFFFFF, 0x01)
        cpu, _ = make_cpu([0x0842, 0x0002])    # bchg #2,d2
        cpu.d[2] = 0x03
        cpu.step()
        self.assertEqual(cpu.d[2] & 0xFFFFFFFF, 0x07)
        cpu, _ = make_cpu([0x0802, 0x0005])    # btst #5,d2
        cpu.d[2] = 0x20
        cpu.step()
        self.assertEqual(cpu.sr & 0x04, 0)      # bit set: Z clear

    def test_swap_ext(self):
        cpu, _ = make_cpu([0x4840])           # swap d0
        cpu.d[0] = 0x12345678
        cpu.step()
        self.assertEqual(cpu.d[0], 0x56781234)
        cpu, _ = make_cpu([0x4880])           # ext.w d0
        cpu.d[0] = 0x80
        cpu.step()
        self.assertEqual(cpu.d[0] & 0xFFFF, 0xFF80)
        cpu, _ = make_cpu([0x48C0])           # ext.l d0
        cpu.d[0] = 0x8000
        cpu.step()
        self.assertEqual(cpu.d[0], 0xFFFF8000)

    def test_exg(self):
        cpu, _ = make_cpu([0xC141])           # exg d0,d1
        cpu.d[0], cpu.d[1] = 1, 2
        cpu.step()
        self.assertEqual((cpu.d[0], cpu.d[1]), (2, 1))
        cpu, _ = make_cpu([0xC149])           # exg a0,a1
        cpu.a[0], cpu.a[1] = 5, 6
        cpu.step()
        self.assertEqual((cpu.a[0], cpu.a[1]), (6, 5))

    def test_movem(self):
        cpu, bus = make_cpu([0x48E7, 0xFFFE])  # movem.l d0-d7/a0-a6,-(sp)
        vals = list(range(15))
        for i in range(8):
            cpu.d[i] = vals[i]
        for i in range(7):
            cpu.a[i] = vals[8 + i]
        sp0 = cpu.a[7]
        cpu.step()
        self.assertEqual(cpu.a[7], sp0 - 60)
        # pop them back with movem.l (sp)+,d0-d7/a0-a6 = 0x4CDF 7FFF
        bus.mem[cpu.pc] = 0x4C
        bus.mem[cpu.pc + 1] = 0xDF
        bus.mem[cpu.pc + 2] = 0x7F
        bus.mem[cpu.pc + 3] = 0xFF
        for i in range(8):
            cpu.d[i] = 0
        for i in range(7):
            cpu.a[i] = 0
        cpu.step()
        for i in range(8):
            self.assertEqual(cpu.d[i], vals[i], f'D{i}')
        for i in range(7):
            self.assertEqual(cpu.a[i], vals[8 + i], f'A{i}')

    def test_movem_predecrement_mask_reversed(self):
        # [C] ROM evidence, Minerva mt_trap: entry pushes 48E7 0106
        # (= movem.l d7/a5-a6,-(sp), mask bit-reversed), exit pops
        # 4CDF 6080 (= movem.l (sp)+,d7/a5-a6). Decoding 0106 with the
        # normal layout pushed D1/D2/A0 instead and the exit loaded A5
        # with stale D2 (the RAM-test pattern 0x4C024C02).
        cpu, bus = make_cpu([0x48E7, 0x0106])   # movem.l d7/a5-a6,-(sp)
        cpu.d[7] = 0x11111111
        cpu.a[5] = 0x00040000
        cpu.a[6] = 0x0002846E
        sp0 = cpu.a[7]
        cpu.step()
        self.assertEqual(cpu.a[7], sp0 - 12)
        def rd32(a):
            return (bus.read8(a) << 24) | (bus.read8(a + 1) << 16) | \
                   (bus.read8(a + 2) << 8) | bus.read8(a + 3)
        self.assertEqual(rd32(sp0 - 12), 0x11111111)  # D7 lowest
        self.assertEqual(rd32(sp0 - 8), 0x00040000)   # A5
        self.assertEqual(rd32(sp0 - 4), 0x0002846E)   # A6 highest
        # pop with the matching 4CDF 6080
        bus.mem[cpu.pc] = 0x4C
        bus.mem[cpu.pc + 1] = 0xDF
        bus.mem[cpu.pc + 2] = 0x60
        bus.mem[cpu.pc + 3] = 0x80
        cpu.d[7] = cpu.a[5] = cpu.a[6] = 0
        cpu.step()
        self.assertEqual(cpu.d[7], 0x11111111)
        self.assertEqual(cpu.a[5], 0x00040000)
        self.assertEqual(cpu.a[6], 0x0002846E)
        self.assertEqual(cpu.a[7], sp0)

    def test_movem_predecrement_load_is_illegal(self):
        # [C: PRM] Predecrement is register-to-memory only. The old core
        # accepted MOVEM.L -(A0),... and a test pinned that wrong behaviour.
        cpu, bus = make_cpu([0x4CE0, 0x0106], vectors={4: 0x2010})
        cpu.a[0] = 0x20000
        cpu.d[7] = 0x11111111
        cpu.step()
        self.assertEqual(cpu.pc, 0x2010)
        self.assertEqual(cpu.a[0], 0x20000)    # no side effects
        self.assertEqual(cpu.d[7], 0x11111111)

    def test_movem_store_postincrement_and_pc_rel_are_illegal(self):
        for op, ext, an in ((0x48D8, 0x0001, 0x20000),   # movem.l d0,(a0)+
                            (0x48BA, 0x0001, 0)):       # movem.l d0,(d16,pc)
            with self.subTest(op=hex(op)):
                cpu, _ = make_cpu([op, ext], vectors={4: 0x2010})
                cpu.a[0] = an
                cpu.step()
                self.assertEqual(cpu.pc, 0x2010)

    def test_move_to_absolute_long(self):
        # [C] ROM evidence: Minerva ss_int2 interrupt exit, 13C7 0001 8021
        # = move.b d7,($18021).L (ZX8302 acknowledge). Absolute .L is a
        # legal MOVE destination; only PC-relative and immediate are not.
        cpu, bus = make_cpu([0x13C7, 0x0001, 0x8021, 0x4E71], org=0x20000)
        cpu.d[7] = 0x10
        cpu.step()
        self.assertEqual(cpu.pc, 0x20006)
        self.assertEqual(bus.mem[0x18021], 0x10)
        # and the .W form, also a legal destination (positive 16-bit ext)
        cpu, bus = make_cpu([0x11C7, 0x2000, 0x4E71], org=0x20000)
        cpu.d[7] = 0x20
        cpu.step()
        self.assertEqual(bus.mem[0x2000], 0x20)
        # sign-extended negative absolute.W also lands correctly
        cpu, bus = make_cpu([0x11C7, 0x8021, 0x4E71], org=0x20000)
        cpu.d[7] = 0x21
        cpu.step()
        self.assertEqual(bus.mem[0xF8021], 0x21)

    def test_move_to_immediate_is_illegal(self):
        # reg 4 = immediate as destination: illegal, raises vector 4.
        # opcode 19C7 = move.b d7,(#$....) - dm=7, dr=4 (immediate dest)
        cpu, bus = make_cpu([0x19C7, 0x1234, 0x4E71], org=0x20000)
        bus.mem[0x10:0x14] = b'\x00\x00\x20\x10'   # vector 4 -> 0x2010
        cpu.step()
        self.assertEqual(cpu.pc, 0x2010)
        # PC-relative destination (reg 2) also illegal: 15C7 = move.b d7,(d16,PC)
        cpu, bus = make_cpu([0x15C7, 0x0004, 0x4E71], org=0x20000)
        bus.mem[0x10:0x14] = b'\x00\x00\x20\x10'
        cpu.step()
        self.assertEqual(cpu.pc, 0x2010)

    def test_link_unlk(self):
        cpu, _ = make_cpu([0x4E50, 0xFFFC])  # link a0,#-4
        cpu.a[0] = 0x5000
        sp0 = cpu.a[7]
        cpu.step()
        self.assertEqual(cpu.a[7], sp0 - 8)
        self.assertEqual(cpu.a[0], sp0 - 4)
        cpu, _ = make_cpu([0x4E58])           # unlk a0
        cpu.a[0] = 0x70000
        cpu.a[7] = 0x70000
        cpu.bus.mem[0x70000:0x70004] = b'\x00\x00\x80\x00'
        cpu.step()
        self.assertEqual(cpu.a[0], 0x8000)
        self.assertEqual(cpu.a[7], 0x70004)

    def test_move_usp(self):
        # 4E60-4E67 = MOVE An,USP (store); 4E68-4E6F = MOVE USP,An (load)
        # [C] cross-checked against jefftranter/68000 disassembler tables
        # and the Minerva 1.98 source/binary pair (moveop SS branch:
        # 4E68/D1C7/4E60 = load, relocate, store).
        cpu, _ = make_cpu([0x4E61])           # move a1,usp (store)
        cpu.s = 1
        cpu.a[1] = 0x1234
        cpu.step()
        self.assertEqual(cpu.usp, 0x1234)
        cpu, _ = make_cpu([0x4E69])           # move usp,a1 (load)
        cpu.s = 1
        cpu.usp = 0xABCD
        cpu.step()
        self.assertEqual(cpu.a[1], 0xABCD)

    def test_rte_swaps_a7_bank_on_user_return(self):
        # Core bug 16 regression: RTE dropping S must restore A7 from USP
        # and bank the supervisor SP away. Minerva's ss_rj0 dispatches job 0
        # with "move a1,usp" then RTE; the user code must run on the USP
        # stack, not on the supervisor stack.
        # 4E73 = RTE; build a supervisor stack frame: [pc, sr]
        cpu, _ = make_cpu([('b', bytes.fromhex('00ffc000') + bytes.fromhex('0000'))])
        # stack at sp: push happens downward; put frame at 0x800
        cpu, _ = make_cpu([0x4E73])
        # RTE frame on the supervisor stack: [sr=0][pc=0x1000]
        cpu.bus.mem[0x802:0x804] = bytes.fromhex('0000')
        cpu.bus.mem[0x804:0x808] = bytes.fromhex('00001000')
        cpu.s = 1
        cpu.a[7] = 0x802
        cpu.ssp = 0x802
        cpu.usp = 0x3FFFC
        cpu.pc = 0x1000  # execute the RTE at org
        cpu.step()
        self.assertEqual(cpu.s, 0)
        self.assertEqual(cpu.pc, 0x1000)
        self.assertEqual(cpu.a[7], 0x3FFFC)     # user stack restored
        self.assertEqual(cpu.ssp, 0x808)       # supervisor stack banked

    def test_exception_entry_swaps_a7_bank(self):
        # Entering an exception from user mode must bank the user SP into
        # USP and make A7 the supervisor stack (ssp), like real hardware.
        cpu, _ = make_cpu([0x4E73])
        cpu.s = 0
        cpu.a[7] = 0x3FFFC
        cpu.usp = 0x3FFFC
        cpu.ssp = 0x28480
        cpu.bus.mem[0:4] = bytes.fromhex('00001000')  # vector for v0
        cpu.exception(0)
        self.assertEqual(cpu.s, 1)
        self.assertEqual(cpu.a[7], 0x2847A)    # pushed 6-byte frame on SSP
        self.assertEqual(cpu.usp, 0x3FFFC)

    def test_stop_and_rte(self):
        cpu, _ = make_cpu([0x4E72, 0x0700])   # stop #$0700
        cpu.step()
        self.assertTrue(cpu.stopped)
        cpu.stopped = False
        cpu.s = 1
        cpu.a[7] = 0x80000
        cpu.push32(0x2000)                    # return PC
        cpu.push16(0x0000)                    # SR: supervisor clear -> user
        cpu.bus.mem[0x1000] = 0x4E
        cpu.bus.mem[0x1001] = 0x73            # rte
        cpu.pc = 0x1000
        cpu.step()
        self.assertEqual(cpu.pc, 0x2000)
        self.assertEqual(cpu.s, 0)

    def test_abcd_sbcd(self):
        cpu, _ = make_cpu([0xC101])           # abcd d1,d0
        cpu.d[0] = 0x25
        cpu.d[1] = 0x17
        cpu.x = 0
        cpu.step()
        self.assertEqual(cpu.d[0] & 0xFF, 0x42)
        cpu, _ = make_cpu([0x8101])           # sbcd d1,d0
        cpu.d[0] = 0x42
        cpu.d[1] = 0x17
        cpu.step()
        self.assertEqual(cpu.d[0] & 0xFF, 0x25)

    def test_addx_subx(self):
        cpu, _ = make_cpu([0xD180])           # addx.l d0,d0
        cpu.d[0] = 5
        cpu.x = 1
        cpu.step()
        self.assertEqual(cpu.d[0], 11)
        cpu, _ = make_cpu([0x9181])           # subx.l d1,d0
        cpu.d[0] = 11
        cpu.d[1] = 5
        cpu.x = 1
        cpu.step()
        self.assertEqual(cpu.d[0], 5)

    def test_addx_memory_form_is_mode_1(self):
        """ADDX/SUBX memory form is mode 001 (An direct, repurposed);
        mode 100 is the legal ADD.L Dn,-(An). ROM evidence: Minerva
        1.98a1 $42C2 = DFA1 = ADD.L D7,-(A1) must NOT touch A7."""
        cpu, bus = make_cpu([0xDFA1])         # add.l d7,-(a1)
        cpu.a[7] = 0x800
        cpu.a[1] = 0x500
        cpu.d[7] = 0x10
        bus.mem[0x4FC:0x500] = b'\x00\x00\x01\x00'
        cpu.step()
        self.assertEqual(cpu.a[7], 0x800)      # supervisor stack untouched
        self.assertEqual(cpu.a[1], 0x4FC)
        self.assertEqual(int.from_bytes(bus.mem[0x4FC:0x500], 'big'),
                         0x110)
        cpu, _ = make_cpu([0xD589])            # addx.l -(a1),-(a2)
        cpu.a[1] = 0x500
        cpu.a[2] = 0x400
        cpu.x = 0
        cpu.d[1] = 0
        cpu.d[2] = 0
        cpu.step()
        self.assertEqual((cpu.a[1], cpu.a[2]), (0x4FC, 0x3FC))

    def test_shifts(self):
        cpu, _ = make_cpu([0xE388])           # lsl.l #1,d0
        cpu.d[0] = 5
        cpu.step()
        self.assertEqual(cpu.d[0], 10)
        cpu, _ = make_cpu([0xE288])           # lsr.l #1,d0
        cpu.d[0] = 10
        cpu.step()
        self.assertEqual(cpu.d[0], 5)
        cpu, _ = make_cpu([0xE398])           # rol.l #1,d0
        cpu.d[0] = 0x80000001
        cpu.step()
        self.assertEqual(cpu.d[0], 0x00000003)
        cpu, _ = make_cpu([0xE280])           # asr.l #1,d0
        cpu.d[0] = 0x80000000
        cpu.step()
        self.assertEqual(cpu.d[0], 0xC0000000)

    def test_bitops(self):
        cpu, _ = make_cpu([0x0800, 0x0004, 0x0000])  # btst #4,d0
        cpu.d[0] = 0x10
        cpu.step()
        self.assertEqual(cpu.z, 0)
        cpu, _ = make_cpu([0x0840, 0x0004, 0x0000])  # bchg #4,d0
        cpu.d[0] = 0x10
        cpu.step()
        self.assertEqual(cpu.d[0], 0)
        cpu, _ = make_cpu([0x0880, 0x0004, 0x0000])  # bclr #4,d0
        cpu.d[0] = 0x10
        cpu.step()
        self.assertEqual(cpu.d[0], 0)
        cpu, _ = make_cpu([0x08C0, 0x0004, 0x0000])  # bset #4,d0
        cpu.d[0] = 0
        cpu.step()
        self.assertEqual(cpu.d[0], 0x10)

    def test_ori_to_ccr(self):
        cpu, _ = make_cpu([0x003C, 0x001F])   # ori.b #$1f,ccr
        cpu.step()
        self.assertEqual(cpu.ccr, 0x1F)

    def test_movep(self):
        cpu, bus = make_cpu([0x0108, 0x0000])  # movep.w (0,a0),d0
        cpu.a[0] = 0x2000
        bus.mem[0x2000] = 0x12
        bus.mem[0x2002] = 0x34
        cpu.step()
        self.assertEqual(cpu.d[0] & 0xFFFF, 0x1234)

    def test_cmpm(self):
        cpu, bus = make_cpu([0xB109])         # cmpm.b (a0)+,(a1)+
        cpu.a[0] = 0x2000
        cpu.a[1] = 0x3000
        bus.mem[0x2000] = 5
        bus.mem[0x3000] = 5
        cpu.step()
        self.assertEqual(cpu.z, 1)
        self.assertEqual((cpu.a[0], cpu.a[1]), (0x2001, 0x3001))

    def test_reset_vectors(self):
        cpu, bus = make_cpu([])
        bus.mem[0x00:0x04] = b'\x00\x08\x00\x00'
        bus.mem[0x04:0x08] = b'\x00\x01\x00\x00'
        cpu.reset()
        self.assertEqual(cpu.a[7], 0x80000)
        self.assertEqual(cpu.pc, 0x10000)

    def test_cycles_counted(self):
        cpu, _ = make_cpu([0x4E71])           # nop: opcode fetch = 2 bytes
        c0 = cpu.cycles
        cpu.step()
        self.assertEqual(cpu.cycles - c0, 2)


class TestShiftCarry(unittest.TestCase):
    """Core bug 14: LSL/ASL carry is the last bit shifted OUT, not a
    result bit. ROM evidence: Minerva ss_int2 LSL.B #4,D7 (E90F) on the
    $18021 pending byte, BCS->exint / BMI->frint dispatch."""

    def _run_op(self, opcode, d7):
        cpu, _ = make_cpu([opcode])
        cpu.d[7] = d7
        cpu.step()
        return cpu, cpu.d[7] & 0xFF

    def test_lsl4_carry_is_last_bit_out(self):
        # E90F = LSL.B #4,D7: $08 -> C must be 0 (bit 4 clear), N set
        cpu, res = self._run_op(0xE90F, 0x08)
        self.assertEqual(res, 0x80)
        self.assertEqual(cpu.sr & 1, 0)          # C clear
        self.assertEqual((cpu.sr >> 3) & 1, 1)   # N set
        # $18 -> bit 4 set: C set this time
        cpu, res = self._run_op(0xE90F, 0x18)
        self.assertEqual(res, 0x80)
        self.assertEqual(cpu.sr & 1, 1)

    def test_asl_carry_same_law(self):
        # E907 = ASL.B #4,D7 (bits 4-3 select ASx/LSx/ROXx/ROTx)
        cpu, res = self._run_op(0xE907, 0x08)
        self.assertEqual(res, 0x80)
        self.assertEqual(cpu.sr & 1, 0)
        cpu, res = self._run_op(0xE907, 0x18)
        self.assertEqual(cpu.sr & 1, 1)


class TestRotateFlags(unittest.TestCase):
    """Core bug 15: ROL/ROR must not touch X, and C is the last bit
    rotated OUT of the operand (not a bit of the result). ROM evidence:
    Minerva 1.98a1 ii_raw bus-init loop at $AFE0-$AFF8 (ror.b #8,d6 /
    rol.b d0,d6 / ror.b d0,d6 / roxl.b #2,d6 / bcs, from m/ii/drive.asm
    verlp) hung forever when ROL/ROR faked X:=C: the corrupted X fed
    wrong branches in the command-byte chain and the loop was entered
    with D6=$ff, so roxl.b #2 kept C set and it never fell through."""

    def _run_op(self, opcode, dval, dreg=6, x=0):
        cpu, _ = make_cpu([opcode])
        cpu.d[dreg] = dval
        cpu.x = x
        cpu.step()
        return cpu

    def test_ror8_c_is_last_bit_out_and_x_untouched(self):
        # E01E = ROR.B #8,D6 on $FF: value unchanged, C = last bit out
        # of the 8 single rotations = original bit 7 = 1; X untouched.
        cpu = self._run_op(0xE01E, 0xFF, x=0)
        self.assertEqual(cpu.d[6] & 0xFF, 0xFF)
        self.assertEqual(cpu.c, 1)
        self.assertEqual(cpu.x, 0)

    def test_rol_ror_one_carry(self):
        # E318 = ROL.B #1,D0: $80 -> $01, C = old bit 7 = 1
        cpu = self._run_op(0xE318, 0x80, dreg=0)
        self.assertEqual(cpu.d[0] & 0xFF, 0x01)
        self.assertEqual(cpu.c, 1)
        # E218 = ROR.B #1,D0: $01 -> $80, C = old bit 0 = 1
        cpu = self._run_op(0xE218, 0x01, dreg=0)
        self.assertEqual(cpu.d[0] & 0xFF, 0x80)
        self.assertEqual(cpu.c, 1)

    def test_roxl2_uses_x(self):
        # E516 = ROXL.B #2,D6 (the verlp opcode). $ff with X=0: the
        # zero enters the byte, result $fd, C=X=1.
        cpu = self._run_op(0xE516, 0xFF, x=0)
        self.assertEqual(cpu.d[6] & 0xFF, 0xFD)
        self.assertEqual(cpu.c, 1)
        self.assertEqual(cpu.x, 1)

    def test_ror_regcount_x_untouched(self):
        # E03E = ROR.B D0,D6 (register count, verlp opcode) with D0=11:
        # eleven single right rotations, C = original bit (11-1)%8 = 2.
        cpu, _ = make_cpu([0xE03E])
        cpu.d[6] = 0b00000100          # only bit 2 set
        cpu.d[0] = 11
        cpu.x = 0
        cpu.step()
        self.assertEqual(cpu.c, 1)
        self.assertEqual(cpu.x, 0)      # X untouched despite C set

    def test_verlp_exits_when_zero_returns_to_x(self):
        # Nine ROXL.B #2 rotations from $FF/X=0 bring the zero back to
        # X: the 9th clears C (verlp's exit condition, per drive.asm
        # "exec code 9 times").
        cpu, _ = make_cpu([0xE516])
        cpu.d[6] = 0xFF
        cpu.x = 0
        clears = 0
        for _ in range(9):
            cpu.pc = 0x1000
            cpu.step()
            if cpu.c == 0:
                clears += 1
        self.assertEqual(cpu.d[6] & 0xFF, 0xFF)   # data unchanged
        self.assertEqual(clears, 1)              # exactly one clear


class TestASLOverflowFlag(unittest.TestCase):
    """Core bug 18: ASL sets V if the MSB is changed at any time during
    the shift (PRM), it is not always cleared. ROM evidence: Minerva
    od/conx.asm io_edlin exit test "asl.l #8,d7; bvc.l ed_next" — the
    dis_entr ENTER-termination flag lives in bit 23 and must set V when
    it lands in bit 31, else ENTER never terminates a SuperBASIC line."""

    def _run_op(self, opcode, d7):
        cpu, _ = make_cpu([opcode])
        cpu.d[7] = d7
        cpu.step()
        return cpu

    def test_asl_l8_bit23_lands_in_msb_sets_v(self):
        # E187 = ASL.L #8,D7: bit 23 -> bit 31: V set, N set
        cpu = self._run_op(0xE187, 0x00800000)
        self.assertEqual(cpu.d[7], 0x80000000)
        self.assertEqual(cpu.v, 1)
        self.assertEqual(cpu.n, 1)

    def test_asl_l8_low_bits_v_clear(self):
        # $000000A5 << 8: MSB never changes: V clear
        cpu = self._run_op(0xE187, 0x000000A5)
        self.assertEqual(cpu.d[7], 0x0000A500)
        self.assertEqual(cpu.v, 0)

    def test_asl_l8_all_ones_v_clear(self):
        # $FFFFFFFF stays negative throughout: V clear
        cpu = self._run_op(0xE187, 0xFFFFFFFF)
        self.assertEqual(cpu.d[7], 0xFFFFFF00)
        self.assertEqual(cpu.v, 0)
        self.assertEqual(cpu.n, 1)

    def test_asl_l8_bit24_shifted_out_sets_v(self):
        # $01000000 << 8: MSB changes 0->1->...->0: V set (mid-shift)
        cpu = self._run_op(0xE187, 0x01000000)
        self.assertEqual(cpu.d[7], 0x00000000)
        self.assertEqual(cpu.v, 1)
        self.assertEqual(cpu.n, 0)

    def test_asl_b1_sign_change_sets_v(self):
        # E307 = ASL.B #1,D7: $40 -> $80 sign change: V set
        cpu = self._run_op(0xE307, 0x00000040)
        self.assertEqual(cpu.d[7] & 0xFF, 0x80)
        self.assertEqual(cpu.v, 1)

    def test_lsl_l8_v_always_clear(self):
        # E18F = LSL.L #8,D7 (logical): V always clear even on sign change
        cpu = self._run_op(0xE18F, 0x00800000)
        self.assertEqual(cpu.d[7], 0x80000000)
        self.assertEqual(cpu.v, 0)


class TestCPUCorrectness(unittest.TestCase):
    """Regressions for 68000 semantics fixed in the review pass."""

    def test_chk_compares_dn_to_upper_bound(self):
        # [C: PRM] CHK <ea>,Dn traps when Dn < 0 or Dn > <ea>; the old
        # core compared the other way round (EA value against Dn).
        cpu, _ = make_cpu([0x4181], vectors={6: 0x3000})  # chk d1,d0
        cpu.d[0], cpu.d[1] = 2, 3
        cpu.step()
        self.assertNotEqual(cpu.pc, 0x3000)     # in range: no trap
        cpu, _ = make_cpu([0x4181], vectors={6: 0x3000})
        cpu.d[0], cpu.d[1] = 5, 3
        cpu.step()
        self.assertEqual(cpu.pc, 0x3000)        # above upper bound: trap

    def test_chk_n_flag_from_tested_register(self):
        cpu, _ = make_cpu([0x4181, 0x4E71], vectors={6: 0x3000})
        cpu.d[0], cpu.d[1] = 0xFFFF, 3          # D0 = -1
        cpu.step()
        self.assertEqual(cpu.pc, 0x3000)
        self.assertEqual(cpu.n, 1)              # N reflects Dn, not EA

    def test_trap_stacks_instruction_end_pc(self):
        for op, vec in ((0x4181, 6), (0x4E76, 7), (0x80C1, 5)):
            with self.subTest(op=hex(op)):
                cpu, _ = make_cpu([op, 0x4E71], vectors={vec: 0x3000})
                if vec == 6:
                    cpu.d[0], cpu.d[1] = 5, 3
                elif vec == 7:
                    cpu.v = 1
                else:
                    cpu.d[1] = 0
                cpu.step()
                self.assertEqual(cpu.pc, 0x3000)
                sp = cpu.a[7]
                self.assertEqual(cpu.rd32((sp + 2) & 0xFFFFFFFF), 0x1002)

    def test_ipl7_is_never_masked(self):
        # [C: PRM] level 7 is non-maskable; the old `pending_ipl > mask`
        # test could never accept it with a 3-bit SR mask.
        cpu, _ = make_cpu([0x4E71], vectors={31: 0x3000})
        cpu.pending_ipl = 7
        cpu.ipl_mask = 7
        cpu.step()
        self.assertEqual(cpu.pc, 0x3000)
        self.assertEqual((cpu.sr >> 8) & 7, 7)

    def test_trace_stacks_next_instruction_pc(self):
        cpu, _ = make_cpu([0x4E71, 0x4E71], vectors={9: 0x3000})
        cpu.t = 1
        cpu.step()
        self.assertEqual(cpu.pc, 0x3000)
        sp = cpu.a[7]
        self.assertEqual(cpu.rd32((sp + 2) & 0xFFFFFFFF), 0x1002)

    def test_illegal_group4_ss3(self):
        # 0x42C0 used to be decoded as CLR on the 68000; ss=3 is illegal.
        cpu, _ = make_cpu([0x42C0, 0x4E71], vectors={4: 0x3000})
        cpu.step()
        self.assertEqual(cpu.pc, 0x3000)
        sp = cpu.a[7]
        self.assertEqual(cpu.rd32((sp + 2) & 0xFFFFFFFF), 0x1000)

    def test_unwritable_ea_is_illegal(self):
        # CLR.L A0 (address-register DIRECT, mode 1) has no writable EA;
        # it must vector 4, not corrupt A0 or raise a Python error.
        cpu, _ = make_cpu([0x4288, 0x4E71], vectors={4: 0x3000})
        cpu.a[0] = 0x2000
        cpu.step()
        self.assertEqual(cpu.pc, 0x3000)
        self.assertEqual(cpu.a[0], 0x2000)

    def test_movep_w_preserves_upper_word(self):
        cpu, bus = make_cpu([0x0108, 0x0000])  # movep.w (0,a0),d0
        cpu.a[0] = 0x2000
        cpu.d[0] = 0x12345678
        bus.mem[0x2000], bus.mem[0x2002] = 0xAA, 0xBB
        cpu.step()
        self.assertEqual(cpu.d[0], 0x1234AABB)

    def test_div_overflow_clears_carry(self):
        # [C: PRM] DIV overflow sets V and clears C (undefined on 68000
        # only for the Z/N flags; C must be clear for RTR/CHK sequences).
        for op, dst in ((0x80C1, 0x00010000), (0x81C1, 0x00010000)):
            with self.subTest(op=hex(op)):
                cpu, _ = make_cpu([op])
                cpu.d[0], cpu.d[1] = dst, 1
                cpu.c = 1
                cpu.step()
                self.assertEqual(cpu.v, 1)
                self.assertEqual(cpu.c, 0)

class TestSuiteRegressions(unittest.TestCase):
    """Regressions found by the SingleStepTests/680x0 suite (CC0, real 68000
    captures) via ql.tools.m68k_suite. Each case cites the suite evidence."""

    def test_abcd_register_form_decodes_and_adjusts(self):
        # 0xCD06 = ABCD D6,D6 (EA field 0 = Dn). The old classifier required
        # mode 4 and took this as illegal AND.
        cpu, _ = make_cpu([0xCD06])
        cpu.d[6] = 0x000000BD
        cpu.x = 0
        cpu.step()
        # 0xBD+0xBD: unadj=0x17A, lo=26>9 -> +6, top=0x160, >0x99 -> +0x60
        # result 0x1E0 -> res 0xE0, C=X=1, V=1 (bit7 of result set, unadj bit7 clear)
        self.assertEqual(cpu.d[6] & 0xFF, 0xE0)
        self.assertEqual((cpu.x, cpu.c, cpu.v), (1, 1, 1))

    def test_abcd_memory_form_source_first(self):
        # ABCD -(A5),-(A5) (0xCB0D): source EA decremented+read FIRST, then
        # destination; same An decremented twice. Suite case cb0d.
        cpu, bus = make_cpu([0xCB0D], org=0x1000)
        cpu.a[5] = 0x2000
        bus.mem[0x1FFF] = 0xD9   # read first (source) at a5-1
        bus.mem[0x1FFE] = 0x20   # then destination at a5-2
        cpu.x = 1
        cpu.step()
        self.assertEqual(cpu.a[5], 0x1FFE)
        # 0x20 + 0xD9 + 1 = 0xFA -> lo 10>9 +6, >0x99 +0x60 -> 0x160 -> res 0x60
        self.assertEqual(bus.mem[0x1FFE], 0x60)
        self.assertEqual((cpu.x, cpu.c), (1, 1))

    def test_sbcd_uses_hardware_formula(self):
        # SBCD D2,D6 = 0x8506: dest D2=0xE9, src D6=0x25 -> 0xC4, C=0, V=0, N=1
        cpu, _ = make_cpu([0x8506])
        cpu.d[2], cpu.d[6] = 0xE9, 0x25
        cpu.x = 0
        cpu.step()
        self.assertEqual(cpu.d[2] & 0xFF, 0xC4)
        self.assertEqual((cpu.c, cpu.v, cpu.n), (0, 0, 1))

    def test_nbcd(self):
        cpu, _ = make_cpu([0x4800])   # NBCD D0
        cpu.d[0] = 0x25
        cpu.x = 0
        cpu.step()
        # 0 - 0x25: unadj = -0x25; result = 0x75, C=X=1, N=0
        self.assertEqual(cpu.d[0] & 0xFF, 0x75)
        self.assertEqual((cpu.x, cpu.c), (1, 1))

    def test_addx_memory_source_first(self):
        # ADDX.b -(A5),-(A5) (0xDB0D): like ABCD, source -(A5) evaluated first.
        cpu, bus = make_cpu([0xDB0D], org=0x1000)
        cpu.a[5] = 0x2000
        bus.mem[0x1FFF] = 0x10
        bus.mem[0x1FFE] = 0x20
        cpu.x = 0
        cpu.step()
        self.assertEqual(cpu.a[5], 0x1FFE)
        self.assertEqual(bus.mem[0x1FFE], 0x30)

    def test_add_sets_x(self):
        # X extends C on ADD [C: PRM]: 0xFF + 1 -> C=X=1
        cpu, _ = make_cpu([0xD200])   # ADD.b D0,D2? use 0xD400 = ADD.b D0,D2
        cpu, _ = make_cpu([0xD400])
        cpu.d[0] = 0xFF
        cpu.d[2] = 0x01
        cpu.step()
        self.assertEqual(cpu.d[2] & 0xFF, 0x00)
        self.assertEqual((cpu.c, cpu.x), (1, 1))

    def test_cmp_leaves_x_untouched(self):
        cpu, _ = make_cpu([0xB400])   # CMP.b D0,D2 (computes D2-D0)
        cpu.d[0] = 0x05
        cpu.d[2] = 0x0A
        cpu.x = 1
        cpu.step()
        self.assertEqual(cpu.c, 0)          # 10-5: no borrow
        self.assertEqual(cpu.x, 1)          # X unchanged
        cpu, _ = make_cpu([0xB400])
        cpu.d[0] = 0x0A
        cpu.d[2] = 0x05
        cpu.x = 1
        cpu.step()
        self.assertEqual(cpu.c, 1)          # 5-10 borrows
        self.assertEqual(cpu.x, 1)          # still untouched

    def test_cmpm_same_register_sequential(self):
        # CMPM (A0)+,(A0)+ (0xB108): same An incremented twice; reads at
        # a0 and a0+1 [C: 680x0 suite b108].
        cpu, bus = make_cpu([0xB108], org=0x1000)
        cpu.a[0] = 0x2000
        bus.mem[0x2000] = 0x10
        bus.mem[0x2001] = 0x20
        cpu.step()
        self.assertEqual(cpu.a[0], 0x2002)

    def test_asr_count_beyond_width_clears_carry(self):
        # ASR.b by 12 of 0xF3: result 0xFF (sign fill), C=0 (bit 11 of the
        # unsigned byte is 0) [C: 680x0 suite ea23].
        cpu, _ = make_cpu([0xEA23])   # ASR.b D5,D3 (count in D5)
        cpu.d[3] = 0xF3
        cpu.d[5] = 12
        cpu.step()
        self.assertEqual(cpu.d[3] & 0xFF, 0xFF)
        self.assertEqual((cpu.c, cpu.x, cpu.v), (0, 0, 0))
        self.assertEqual(cpu.n, 1)

    def test_roxr_ring(self):
        # ROXR.b D1,D3 with count 12 (=3 mod 9) of 0x01, X=0 -> 0x40, C=X=0
        # [C: 680x0 suite e233].
        cpu, _ = make_cpu([0xE233])   # ROXR.b D1,D3
        cpu.d[3] = 0x01
        cpu.d[1] = 12
        cpu.x = 0
        cpu.step()
        self.assertEqual(cpu.d[3] & 0xFF, 0x40)
        self.assertEqual((cpu.c, cpu.x), (0, 0))

    def test_rox_zero_count_c_equals_x(self):
        # ROXL.b D2,D5 = 0xE535, count in D2 = 0: X unchanged, C := X
        # [C: 680x0 suite, count-0 ROX tests].
        cpu, _ = make_cpu([0xE535])
        cpu.d[5] = 0x80
        cpu.d[2] = 0
        cpu.x = 1
        cpu.step()
        self.assertEqual(cpu.d[5] & 0xFF, 0x80)
        self.assertEqual((cpu.x, cpu.c), (1, 1))
        self.assertEqual(cpu.n, 1)

    def test_link_a7_pushes_decremented_sp(self):
        # LINK A7,#0: SP decremented BEFORE An is read for the push, so the
        # stacked value is the decremented SP when An==A7 [C: 680x0 suite 4e57].
        cpu, bus = make_cpu([0x4E57, 0x0000], org=0x1000)
        cpu.s = 1
        cpu.a[7] = 0x800
        cpu.ssp = 0x800
        cpu.step()
        self.assertEqual(cpu.a[7], 0x7FC)
        self.assertEqual(int.from_bytes(bus.mem[0x7FC:0x800], 'big'), 0x7FC)

    def test_odd_pc_fetch_faults(self):
        # Branch to an odd address faults immediately (vector 3) [C: suite].
        cpu, bus = make_cpu([0x4E75], org=0x1000, vectors={3: 0x2000})  # RTS
        cpu.s = 1
        cpu.a[7] = 0x800
        bus.mem[0x802] = 0x10
        bus.mem[0x803] = 0x01   # popped PC = 0x1001 (odd)
        cpu.step()
        self.assertEqual(cpu.pc, 0x2000)

    def test_a7_byte_postincrement_steps_2(self):
        # (A7)+ with byte size advances SP by 2 [C: 680x0 suite].
        cpu, bus = make_cpu([0x101F], org=0x1000)  # MOVE.b (A7)+,D0? 0x101F = move.b (a7)+,d0
        cpu.s = 1
        cpu.a[7] = 0x800
        cpu.ssp = 0x800
        bus.mem[0x800] = 0x42
        cpu.step()
        self.assertEqual(cpu.d[0] & 0xFF, 0x42)
        self.assertEqual(cpu.a[7], 0x802)


if __name__ == '__main__':
    unittest.main()
