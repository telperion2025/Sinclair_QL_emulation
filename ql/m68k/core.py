# Copyright (c) 2026 Andrew Christison. MIT licence, see LICENSE.
"""68008 CPU core for the Sinclair QL emulator.

House pattern (docs/ql/design-spec.md §4.1): standalone single-file core,
table-driven dispatch. The dispatch table is a lazy memo of per-opcode
bound handlers: the first execution of an opcode word resolves it through
the classify tree and caches a partially-applied handler, so subsequent
executions cost a single dict hit.

Timing is expressed in 4-cycle bus slots [S]: every byte read or written
costs one slot. QL DRAM/video contention is applied by the scheduler, not
here. The 68008 is internally a 68000 with a byte-wide bus and (on the QL)
a 20-bit address bus: byte-serialized accesses, big-endian, word-aligned.

Opcode field conventions used below (per the MC68000 PRM):
  - ALU groups (0,1,2,3,5,7,8,9,B,C,D): ss bits 00=L, 01=B, 10=W.
  - Single-operand/X forms (group 4, ADDX/SUBX): ss 00=B, 01=W, 10=L.
  - Shifts (group E reg form): ss 00=B, 01=W, 10=L; memory form ss=11.
Known approximations, to settle in the accuracy pass (design-spec S6):
per-instruction internal cycle costs, and flag edge cases on ROX count 0.
"""

import functools

BYTE, WORD, LONG = 1, 2, 4
S_1OP = {0: BYTE, 1: WORD, 2: LONG}        # bits 7-6: 00=B 01=W 10=L
# This map is shared by group 4, the immediate group, ADDX/SUBX,
# ADDQ/SUBQ and the register-ALU groups 8/9/B/C/D. Bit 8 of those
# opcodes is NOT part of the size: it selects the variant (ADDX vs
# ADD, CMPA.W vs CMPA.L, EOR direction, MUL/DIV), so the size is
# always bits 7-6 in the same B/W/L order. [C] verified against
# the PM ROM memory-test stream (CMP.L (A5)+,D2 = 0xB49D) and the
# JM disassembly in resources/.
MASK = {BYTE: 0xFF, WORD: 0xFFFF, LONG: 0xFFFFFFFF}

V_ADDRESS = 3
V_ILLEGAL = 4
V_ZERODIV = 5
V_CHK = 6
V_TRAPV = 7
V_PRIV = 8
V_TRACE = 9
V_LINEA = 10
V_LINEF = 11
V_TRAP0 = 32
AUTOVEC_BASE = 25   # autovector 24+level: level 1 -> 25


class AddressError(Exception):
    """A word/longword access to an odd address.

    Carries the fault address and access direction so the exception
    handler can stack the full 68000 address-error frame [C: PRM].
    """

    def __init__(self, addr, read=True):
        self.addr = addr & 0xFFFFFFFF
        self.read = read
        super().__init__('address error at 0x%06X (%s)'
                         % (self.addr, 'read' if read else 'write'))


class M68KError(Exception):
    pass


def s8(v):
    return v - 0x100 if v & 0x80 else v


def s16(v):
    return v - 0x10000 if v & 0x8000 else v


def s32(v):
    return v - 0x100000000 if v & 0x80000000 else v


def bitrev16(v):
    """Reverse the 16 bits of v. [C] The predecrement MOVEM register mask
    is bit-reversed: movem.l d0-a6,-(sp) assembles to 48E7 FFFE and the
    matching pop is 4CDF 7FFF."""
    r = 0
    for _ in range(16):
        r = (r << 1) | (v & 1)
        v >>= 1
    return r


class CPU:
    """One 68008. bus must provide read8(addr)/write8(addr, val)."""

    def __init__(self, bus, addr_bits=20):
        self.bus = bus
        self.addr_mask = (1 << addr_bits) - 1
        self.d = [0] * 8
        self.a = [0] * 8
        self.x = self.c = self.v = self.z = self.n = 0
        self.ipl_mask = 7
        self.s = 1
        self.t = 0
        self.pc = 0
        self.usp = 0
        self.ssp = 0   # banked supervisor stack pointer (A7 while S=1)
        self.pending_ipl = 0
        self.stopped = False
        self.cycles = 0
        self._dispatch = {}
        self.op_pc = 0              # address of the opcode being stepped
        self._fetch_count = 0       # words fetched by the current step
        self._vector_count = 0      # exception entries, for trace suppression

    # ---------------------------------------------------------------- SR

    def _set_s(self, new_s):
        """Switch the S bit, swapping the two A7 banks like real 68000
        hardware [C]. While S=1 the active A7 is the supervisor stack and
        the user stack lives in USP; while S=0 the active A7 is the user
        stack and the supervisor value is banked in self.ssp. Failing to
        swap on RTE left the supervisor SP active in user mode, which
        let a later exception overwrite USP with the system-area SP
        (core bug 16: Minerva's bunch walker then "relocated" a bogus
        $28xxx stack and mm_move wiped the system tables)."""
        new_s &= 1
        if new_s == self.s:
            return
        if new_s:
            self.usp = self.a[7]
            self.a[7] = self.ssp
        else:
            self.ssp = self.a[7]
            self.a[7] = self.usp
        self.s = new_s

    @property
    def sr(self):
        return (self.t << 15) | (self.s << 13) | (self.ipl_mask << 8) | \
            (self.x << 4) | (self.n << 3) | (self.z << 2) | (self.v << 1) | self.c

    @sr.setter
    def sr(self, v):
        self.t = (v >> 15) & 1
        self._set_s((v >> 13) & 1)
        self.ipl_mask = (v >> 8) & 7
        self.x = (v >> 4) & 1
        self.n = (v >> 3) & 1
        self.z = (v >> 2) & 1
        self.v = (v >> 1) & 1
        self.c = v & 1

    @property
    def ccr(self):
        return (self.x << 4) | (self.n << 3) | (self.z << 2) | (self.v << 1) | self.c

    @ccr.setter
    def ccr(self, v):
        self.x = (v >> 4) & 1
        self.n = (v >> 3) & 1
        self.z = (v >> 2) & 1
        self.v = (v >> 1) & 1
        self.c = v & 1

    # -------------------------------------------------------------- memory

    def rd8(self, addr):
        self.cycles += 1
        return self.bus.read8(addr & self.addr_mask) & 0xFF

    def wr8(self, addr, val):
        self.cycles += 1
        self.bus.write8(addr & self.addr_mask, val & 0xFF)

    def rd16(self, addr):
        if addr & 1:
            raise AddressError(addr, True)
        return (self.rd8(addr) << 8) | self.rd8(addr + 1)

    def wr16(self, addr, val):
        if addr & 1:
            raise AddressError(addr, False)
        self.wr8(addr, (val >> 8) & 0xFF)
        self.wr8(addr + 1, val & 0xFF)

    def rd32(self, addr):
        if addr & 1:
            raise AddressError(addr, True)
        return (self.rd16(addr) << 16) | self.rd16(addr + 2)

    def wr32(self, addr, val):
        if addr & 1:
            raise AddressError(addr, False)
        self.wr16(addr, (val >> 16) & 0xFFFF)
        self.wr16(addr + 2, val & 0xFFFF)

    def _rd(self, size, addr):
        return {BYTE: self.rd8, WORD: self.rd16, LONG: self.rd32}[size](addr)

    def _wr(self, size, addr, val):
        {BYTE: self.wr8, WORD: self.wr16, LONG: self.wr32}[size](addr, val)

    def fetch16(self):
        """Read the next instruction word and advance PC.

        PC always advances by 2 even for the one-word opcodes: any
        extension words were already consumed when the handler runs, so
        self.pc at handler time points at the *next* instruction. This is
        the convention behind every `push32(self.pc)` (BSR/JSR/TRAP) and
        `self.pc + off` (branches) in the handlers below.
        """
        v = self.rd16(self.pc)
        self.pc = (self.pc + 2) & 0xFFFFFFFF
        self._fetch_count += 1
        return v

    # --------------------------------------------------------------- stack

    def push16(self, val):
        self.a[7] = (self.a[7] - 2) & 0xFFFFFFFF
        self.wr16(self.a[7], val)

    def push32(self, val):
        self.a[7] = (self.a[7] - 4) & 0xFFFFFFFF
        self.wr32(self.a[7], val)

    def pop16(self):
        v = self.rd16(self.a[7])
        self.a[7] = (self.a[7] + 2) & 0xFFFFFFFF
        return v

    def pop32(self):
        v = self.rd32(self.a[7])
        self.a[7] = (self.a[7] + 4) & 0xFFFFFFFF
        return v

    # ---------------------------------------------------------- exceptions

    def exception(self, vector, pushed_pc=None, level=None, error_frame=None):
        """Enter an exception: push PC + old SR, switch to supervisor.

        `pushed_pc` is the program-counter value stacked as the return
        address. For traps that abort an instruction (illegal, privilege,
        CHK, TRAPV, zero divide, line A/F) it is the address AFTER the
        instruction, which is self.pc at handler time; for bus/address
        errors it is the faulting instruction's PC, captured by step().

        `level`, when given (autovectored interrupts), is written into the
        SR interrupt mask on entry, as the real 68000 does during interrupt
        acknowledgement. This prevents the same interrupt from re-firing
        while its handler runs.

        `error_frame`, when given, is (status, fault_address, instruction_word)
        for a 68000 bus/address error. Those exceptions stack 14 bytes, not
        the usual 6 [C: PRM]. Status bit 4 marks a read; other function-code
        bits are approximated [S].
        """
        old_sr = self.sr
        self._set_s(1)
        self.t = 0
        if level is not None:
            self.ipl_mask = level
        if pushed_pc is None:
            pushed_pc = self.pc
        if error_frame is not None:
            # 68000 bus/address-error frame [C: PRM], from low memory up:
            # access status (2), fault address (4), instruction word (2),
            # old SR (2), saved PC (4). Push it in reverse order.
            status, fault_addr, instr_word = error_frame
            self.push32(pushed_pc)
            self.push16(old_sr)
            self.push16(instr_word & 0xFFFF)
            self.push32(fault_addr)
            self.push16(status & 0xFFFF)
        else:
            self.push32(pushed_pc)
            self.push16(old_sr)
        self.pc = self.rd32(vector * 4)
        self._vector_count += 1

    def reset(self):
        """Hard reset: fetch SSP from vector 0 and PC from vector 4.

        The dispatch cache is cleared because nothing about the machine
        state survives a reset (and it keeps the dict bounded if a test
        harness resets repeatedly).
        """
        self.s = 1
        self.t = 0
        self.ipl_mask = 7                 # all interrupt levels masked off
        self.stopped = False
        self._dispatch.clear()
        self.a[7] = self.rd32(0)          # reset SSP (vector 0)
        self.ssp = self.a[7]
        self.pc = self.rd32(4)

    # -------------------------------------------------------- flag helpers

    def _setnz(self, res, mask):
        res &= mask
        self.n = 1 if res & ((mask >> 1) + 1) else 0
        self.z = 1 if res == 0 else 0

    def _flags_logic(self, res, mask):
        self._setnz(res, mask)
        self.c = 0
        self.v = 0

    def _flags_add(self, src, dst, mask):
        res = (src & mask) + (dst & mask)
        self._setnz(res, mask)
        self.c = 1 if res > mask else 0
        self.x = self.c                    # X extends C [C: PRM / 680x0 suite]
        sb = (mask >> 1) + 1
        self.v = 1 if ((src & sb) == (dst & sb)) and ((res & sb) != (src & sb)) else 0
        return res & mask

    def _flags_sub(self, src, dst, mask, keep_x=False):    # dst - src
        res = (dst & mask) - (src & mask)
        self._setnz(res, mask)
        self.c = 1 if (dst & mask) < (src & mask) else 0
        if not keep_x:
            self.x = self.c                # X extends C for SUB [C: PRM]; CMP leaves X alone
        sb = (mask >> 1) + 1
        self.v = 1 if ((src & sb) != (dst & sb)) and ((res & sb) != (dst & sb)) else 0
        return res & mask

    # ------------------------------------------------------------- EA model
    # Resolved EA: ('d', reg) | ('a', reg) | ('m', addr) | ('i', value)
    #
    # The resolver runs at handler time and consumes any extension words
    # (displacement, index, absolute) via fetch16, in PRM order. Addressing
    # modes with side effects (post/pre increment) mutate An here, so an EA
    # must be resolved exactly once per operand access. That is why e.g.
    # _op_move resolves source before destination: on the real chip the
    # effective address is also evaluated in that order.

    def ea_resolve(self, size, mode, reg):
        if mode == 0:
            return ('d', reg)
        if mode == 1:
            return ('a', reg)
        if mode == 2:
            return ('m', self.a[reg])
        if mode == 3:
            addr = self.a[reg]
            # A7 must stay word-aligned even on byte accesses (SP semantics);
            # every other An steps by the operand size.
            step = 2 if (reg == 7 and size == BYTE) else size
            # A word/long access at an odd address faults BEFORE An is
            # incremented - real 68000 leaves An unchanged on the fault
            # [C: 680x0 suite].
            if size != BYTE and (addr & 1):
                raise AddressError(addr, True)
            self.a[reg] = (self.a[reg] + step) & 0xFFFFFFFF
            return ('m', addr)
        if mode == 4:
            step = 2 if (reg == 7 and size == BYTE) else size
            # Pre-decrement updates An FIRST; a word/long access at the new
            # odd address then faults in the read/write itself (real 68000
            # leaves An decremented on the fault) [C: 680x0 suite].
            self.a[reg] = (self.a[reg] - step) & 0xFFFFFFFF
            return ('m', self.a[reg])
        if mode == 5:
            off = s16(self.fetch16())
            return ('m', (self.a[reg] + off) & 0xFFFFFFFF)
        if mode == 6:
            # Brief extension word: bits 15-12 = [D/A][reg num] with
            # bit 15 selecting DATA (0) vs ADDRESS (1) register [C] -
            # bit 12 belongs to the register NUMBER, not the D/A flag.
            # Bit 11 = index size: 0 = sign-extended word, 1 = long.
            ext = self.fetch16()
            idxreg = (ext >> 12) & 7
            idx = self.a[idxreg] if (ext >> 15) & 1 else self.d[idxreg]
            idx = s16(idx & 0xFFFF) if not ext & 0x800 else s32(idx)
            return ('m', (self.a[reg] + s8(ext & 0xFF) + idx) & 0xFFFFFFFF)
        # mode 7
        if reg == 0:
            return ('m', s16(self.fetch16()) & 0xFFFFFFFF)
        if reg == 1:
            hi = self.fetch16()
            return ('m', (hi << 16) | self.fetch16())
        if reg == 2:
            # (d16,PC): the displacement is measured from the ADDRESS OF
            # THE EXTENSION WORD, i.e. PC-of-ext, not PC-after-ext (PRM).
            off = s16(self.fetch16())
            return ('m', (self.pc - 2 + off) & 0xFFFFFFFF)
        if reg == 3:
            # (d8,PC,Xn): extension-word base; bit 15 of the ext word
            # selects data (0) vs address (1) index register [C].
            ext = self.fetch16()
            idxreg = (ext >> 12) & 7
            idx = self.a[idxreg] if (ext >> 15) & 1 else self.d[idxreg]
            idx = s16(idx & 0xFFFF) if not ext & 0x800 else s32(idx)
            return ('m', (self.pc - 2 + s8(ext & 0xFF) + idx) & 0xFFFFFFFF)
        if reg == 4:
            if size == LONG:
                return ('i', (self.fetch16() << 16) | self.fetch16())
            return ('i', self.fetch16() & MASK[size])
        raise M68KError('EA 7/%d' % reg)

    def read_ea(self, size, ea):
        kind, val = ea
        if kind == 'd':
            return self.d[val] & MASK[size]
        if kind == 'a':
            return self.a[val] & MASK[size]
        if kind == 'm':
            return self._rd(size, val)
        if kind == 'i':
            return val & MASK[size]
        raise M68KError('EA read')

    def write_ea(self, size, ea, value):
        kind, val = ea
        value &= MASK[size]
        if kind == 'd':
            self.d[val] = (self.d[val] & ~MASK[size]) | value
        elif kind == 'a':
            self.a[val] = value & 0xFFFFFFFF
        elif kind == 'm':
            self._wr(size, val, value)
        else:
            raise M68KError('EA write')

    def _wr_ea(self, size, ea, value):
        """Destination-aware write: An and immediate are illegal for the
        single-operand/bit/Scc/memory-shift groups [C: PRM]. Returns False
        after entering vector 4 when the EA is not writable.
        """
        if ea[0] in ('a', 'i'):
            self._op_illegal(0)
            return False
        self.write_ea(size, ea, value)
        return True

    # ------------------------------------------------------------ condition

    def cond(self, cc):
        """Evaluate a 4-bit condition code (cccc field of Bcc/Scc/DBcc).

        0=T, 1=F, 2..7 = HI,LS,CC,CS,NE,EQ, 8..13 = VC,VS,PL,MI,GE,LT,
        14/15 = GT,LE. Flags are read once up front; handlers may have
        side effects, so nothing here re-reads state mid-evaluation.
        """
        c, v, z, n = self.c, self.v, self.z, self.n
        if cc == 0:
            return True
        if cc == 1:
            return False
        if cc == 2:
            return not c and not z
        if cc == 3:
            return c or z
        if cc == 4:
            return not c
        if cc == 5:
            return c
        if cc == 6:
            return not z
        if cc == 7:
            return z
        if cc == 8:
            return not v
        if cc == 9:
            return v
        if cc == 10:
            return not n
        if cc == 11:
            return n
        if cc == 12:
            return (n and v) or (not n and not v)
        if cc == 13:
            return (n and not v) or (not n and v)
        if cc == 14:
            return not z and (n == v)
        return z or (n != v)

    # ------------------------------------------------------------- stepping

    def step(self):
        # Interrupts have priority over everything, including STOP: a level
        # higher than the SR mask is what wakes a stopped 68000. On entry,
        # the mask is raised to the interrupt's level (68000 semantics), so
        # the handler runs with equal-or-lower levels masked off.
        # IPL7 is non-maskable on the 68000/68008 [C: PRM]; a 3-bit SR
        # mask can never be smaller than 7, so it needs its own test.
        if self.pending_ipl > self.ipl_mask or self.pending_ipl == 7:
            self.stopped = False       # interrupt acknowledgement ends STOP
            self.exception(24 + self.pending_ipl, level=self.pending_ipl)
            return
        if self.stopped:
            self.cycles += 4
            return
        traced = self.t
        pc0 = self.pc
        self.op_pc = pc0
        self._fetch_count = 0
        vectors_before = self._vector_count
        if pc0 & 1:
            # Instruction fetch from an odd address is an address error on
            # the 68000/68008 (word fetch across an odd boundary) [C: 680x0
            # suite: Bcc/JSR/RTS to odd targets fault].
            self.exception(V_ADDRESS, pushed_pc=pc0,
                           error_frame=(0x0010, pc0, 0))
            return
        op = self.fetch16()
        fn = self._dispatch.get(op)
        if fn is None:
            fn = self._classify(op)
            self._dispatch[op] = fn
        faulted = False
        try:
            fn()
        except AddressError as err:
            # A word/longword access to an odd address is a group-0
            # address-error exception on the 68008, not a Python crash.
            # The full 14-byte frame includes the fault address and the
            # faulting instruction word [C].
            faulted = True
            self.exception(V_ADDRESS, pushed_pc=pc0,
                           error_frame=(0x0010 if err.read else 0x0000,
                                        err.addr, op))
        except M68KError:
            # Illegal effective-address encodings must vector to the
            # illegal-instruction handler, never escape as Python errors.
            faulted = True
            self.exception(V_ILLEGAL, pushed_pc=pc0)
        if not faulted and self._vector_count == vectors_before and (self.pc & 1):
            # A control transfer to an odd address faults immediately (the
            # 68000 prefetches the next instruction at the target during the
            # current one) [C: 680x0 suite: Bcc/JSR/RTS to odd targets].
            self.exception(V_ADDRESS, pushed_pc=pc0,
                           error_frame=(0x0010, self.pc, op))
        if traced and not faulted and self._vector_count == vectors_before:
            # Trace stacks the address where execution would continue:
            # the end of the instruction, or a taken branch destination.
            pc_after = (pc0 + 2 * self._fetch_count) & 0xFFFFFFFF
            self.exception(V_TRACE,
                           pushed_pc=self.pc if self.pc != pc_after else pc_after)

    def run(self, slots):
        target = self.cycles + slots
        while self.cycles < target:
            self.step()

    # -------------------------------------------------------- dispatch root

    def _classify(self, op):
        hi = op >> 12
        if hi == 0x0:
            return self._cls_group0(op)
        if hi == 0x1:
            return self._op_move(BYTE, op)
        if hi == 0x2:
            return self._op_move(LONG, op)
        if hi == 0x3:
            return self._op_move(WORD, op)
        if hi == 0x4:
            return self._cls_group4(op)
        if hi == 0x5:
            return self._cls_group5(op)
        if hi == 0x6:
            return functools.partial(self._op_bcc, op)
        if hi == 0x7:
            return functools.partial(self._op_moveq, op)
        if hi == 0x8:
            return self._cls_group8(op)
        if hi == 0x9:
            return self._cls_group9D(op, 'sub')
        if hi == 0xA:
            return functools.partial(self._op_lineA, op)
        if hi == 0xB:
            return self._cls_groupB(op)
        if hi == 0xC:
            return self._cls_groupC(op)
        if hi == 0xD:
            return self._cls_group9D(op, 'add')
        if hi == 0xE:
            return functools.partial(self._op_shift, op)
        return functools.partial(self._op_lineF, op)

    def _op_illegal(self, op):
        # Handlers may have consumed extension words before discovering an
        # illegal EA, so pc-2 is not necessarily the opcode address.
        self.exception(V_ILLEGAL, pushed_pc=self.op_pc)

    # ------------------------------------------------------------- group 0

    def _cls_group0(self, op):
        m, r = (op >> 3) & 7, op & 7
        if op & 0x0100:                      # bit ops Dn / MOVEP (bit8=1)
            if m == 1:                        # MOVEP territory
                return functools.partial(self._op_movep, op)
            ss = (op >> 6) & 3
            kind = ['t', 'g', 'c', 's'][ss]
            return functools.partial(self._op_bitdn, op, kind)
        sub = (op >> 9) & 7                   # 0 ORI, 1 ANDI, 2 SUBI, 3 ADDI,
        # 5 EORI, 6 CMPI                       # 4 is unused here
        if m == 7 and r == 4:                 # immediate to CCR/SR
            if op in (0x003C, 0x023C, 0x0A3C):
                return functools.partial(self._op_imm_sr, op, None, 'ccr')
            if op in (0x007C, 0x027C, 0x0A7C):
                return functools.partial(self._op_imm_sr, op, None, 'sr')
            return functools.partial(self._op_illegal, op)
        if m == 1:
            return functools.partial(self._op_illegal, op)
        if sub == 4:                          # immediate bit ops 0x08xx
            kind = ['t', 'g', 'c', 's'][(op >> 6) & 3]
            return functools.partial(self._op_bitimm, op, kind)
        if sub == 6:
            return functools.partial(self._op_cmpi, op)
        kind = {0: 'or', 1: 'and', 2: 'sub', 3: 'add', 5: 'eor'}[sub]
        return functools.partial(self._op_imm_alu, op, kind)

    def _op_imm_sr(self, op, _, target):
        # Privilege check BEFORE the immediate fetch: the 68000 aborts
        # the whole instruction, stacking the address of the OPCODE.
        if target == 'sr' and not self.s:
            self.exception(V_PRIV, pushed_pc=self.pc - 2)
            return
        imm = self.fetch16()
        kind = {0: 'or', 1: 'and', 2: 'sub', 3: 'add', 5: 'eor'}[(op >> 9) & 7]
        if target == 'sr':
            cur = self.sr
        else:
            cur = self.ccr
            imm &= 0x1F
        if kind == 'or':
            new = cur | imm
        elif kind == 'and':
            new = cur & imm
        else:
            new = cur ^ imm
        if target == 'sr':
            self.sr = new
        else:
            self.ccr = new

    def _imm_word(self, size):
        if size == LONG:
            return (self.fetch16() << 16) | self.fetch16()
        if size == BYTE:
            return self.fetch16() & 0xFF
        return self.fetch16()

    def _op_imm_alu(self, op, kind):
        size = S_1OP[(op >> 6) & 3]           # immediate group: 00=B,01=W,10=L
        imm = self._imm_word(size)
        ea = self.ea_resolve(size, (op >> 3) & 7, op & 7)
        dst = self.read_ea(size, ea)
        mask = MASK[size]
        if kind == 'sub':
            res = self._flags_sub(imm, dst, mask)
        elif kind == 'add':
            res = self._flags_add(imm, dst, mask)
        else:
            res = {'or': imm | dst, 'and': imm & dst, 'eor': imm ^ dst}[kind]
            self._flags_logic(res, mask)
        self.write_ea(size, ea, res)

    def _op_cmpi(self, op):
        size = S_1OP[(op >> 6) & 3]
        imm = self._imm_word(size)
        ea = self.ea_resolve(size, (op >> 3) & 7, op & 7)
        dst = self.read_ea(size, ea)
        self._flags_sub(imm, dst, MASK[size], keep_x=True)   # CMPI: X unaffected

    def _op_bitdn(self, op, kind):
        dn = (op >> 9) & 7
        m = (op >> 3) & 7
        size = LONG if m == 0 else BYTE
        ea = self.ea_resolve(size, m, op & 7)
        self._bitop(size, self.d[dn], ea, kind)

    def _op_bitimm(self, op, kind):
        # Bit number is in the LOW byte of the extension word
        # (bits 15-8 zero) [C: Minerva ROM $452C "bclr #pc..sclk,d2"
        # encodes 0882 0001 and expects bit 1 cleared; PRM BTST et al].
        num = self.fetch16() & 0xFF
        m = (op >> 3) & 7
        size = LONG if m == 0 else BYTE
        ea = self.ea_resolve(size, m, op & 7)
        self._bitop(size, num, ea, kind)

    def _bitop(self, size, num, ea, kind):
        val = self.read_ea(size, ea)
        nbits = 8 if size == BYTE else 32
        bv = 1 << (num % nbits)
        self.z = 0 if (val & bv) else 1
        if kind == 't':
            return
        if kind == 'c':
            val &= ~bv
        elif kind == 'g':
            val ^= bv
        else:
            val |= bv
        self._wr_ea(size, ea, val & MASK[size])

    def _op_movep(self, op):
        to_reg = not op & 0x0080
        size = LONG if op & 0x0040 else WORD
        an = op & 7
        dn = (op >> 9) & 7
        addr = (self.a[an] + s16(self.fetch16())) & 0xFFFFFFFF
        if to_reg:
            # MOVEP.W leaves the upper word of Dn unchanged [C: PRM].
            v = (self.d[dn] & 0xFFFF0000) if size == WORD else 0
            for i in range(size):
                v |= self.rd8(addr + 2 * i) << (8 * (size - 1 - i))
            self.d[dn] = v & 0xFFFFFFFF
        else:
            v = self.d[dn]
            for i in range(size):
                self.wr8(addr + 2 * i, (v >> (8 * (size - 1 - i))) & 0xFF)

    # --------------------------------------------------------------- MOVE

    def _op_move(self, size, op):
        def h():
            sm, sr_ = (op >> 3) & 7, op & 7
            dm, dr_ = (op >> 6) & 7, (op >> 9) & 7
            src = self.ea_resolve(size, sm, sr_)
            val = self.read_ea(size, src)
            if dm == 1:                       # MOVEA
                if size == BYTE:
                    self._op_illegal(op)
                    return
                if size == WORD:
                    val = s16(val) & 0xFFFFFFFF
                self.a[dr_] = val & 0xFFFFFFFF
                return
            if dm == 7 and dr_ in (2, 3, 4):
                # Destination mode 7 subcases [C]: absolute .W (reg 0) and
                # absolute .L (reg 1) are legal MOVE destinations; the
                # PC-relative forms (reg 2, 3) and immediate (reg 4) are
                # not. ROM evidence: Minerva ss_int2's interrupt exit is
                # 13C7 0001 8021 = move.b d7,($18021).L, the ZX8302
                # acknowledge write - treating abs.L as illegal sent every
                # frame interrupt into the ROM's illegal-instruction
                # redirect and nested until the stack overflowed.
                self._op_illegal(op)
                return
            dst = self.ea_resolve(size, dm, dr_)
            self.write_ea(size, dst, val)
            self._flags_logic(val, MASK[size])
        return h

    # ------------------------------------------------------------ group 4

    def _cls_group4(self, op):
        m = (op >> 3) & 7
        ss = (op >> 6) & 3
        nib = (op >> 8) & 0xF
        if (op & 0xFF00) == 0x4E00:
            return self._cls_group4E(op)
        if nib == 0x0:                        # NEGX / MOVE from SR
            if ss == 3:
                return functools.partial(self._op_move_sr_from, op, False)
            return functools.partial(self._op_negx, op)
        if nib & 1:                           # CHK / LEA: bits 9-8 carry
            # the *destination register*, not a size, so every ODD
            # nibble (0x4100, 0x4300, ... 0x4F00) belongs to this
            # pair. CHK uses ss==2, LEA ss==3; anything else is
            # illegal on the 68000.
            if ss == 2:
                return functools.partial(self._op_chk, op)
            if ss == 3:
                return functools.partial(self._op_lea, op)
            return functools.partial(self._op_illegal, op)
        if nib == 0x2:                         # CLR; ss=3 is illegal on the 68000
            if ss == 3:
                return functools.partial(self._op_illegal, op)
            return functools.partial(self._op_clr, op)
        if nib == 0x4:                         # NEG / MOVE to CCR
            if ss == 3:
                return functools.partial(self._op_move_sr_to, op, True)
            return functools.partial(self._op_neg, op)
        if nib == 0x6:                         # NOT / MOVE to SR
            if ss == 3:
                return functools.partial(self._op_move_sr_to, op, False)
            return functools.partial(self._op_not, op)
        if nib == 0x8:                         # NBCD/SWAP/PEA/EXT/MOVEM-store
            if ss == 0:
                return functools.partial(self._op_nbcd, op)
            if ss == 1:
                if m == 0:
                    return functools.partial(self._op_swap, op)
                return functools.partial(self._op_pea, op)
            if m == 0:
                return functools.partial(self._op_ext, op, WORD if ss == 2 else LONG)
            return functools.partial(self._op_movem, op, True)
        if nib == 0xA:                         # TST / TAS (0x4AFC = ILLEGAL)
            if op == 0x4AFC:
                return functools.partial(self._op_illegal, op)
            if ss == 3:
                return functools.partial(self._op_tas, op)
            return functools.partial(self._op_tst, op)
        if nib == 0xC:                         # MOVEM load
            if ss in (2, 3):
                return functools.partial(self._op_movem, op, False)
            return functools.partial(self._op_illegal, op)
        return functools.partial(self._op_illegal, op)

    def _cls_group4E(self, op):
        if 0x4E50 <= op <= 0x4E57:
            return functools.partial(self._op_link, op)
        if 0x4E58 <= op <= 0x4E5F:
            return functools.partial(self._op_unlk, op)
        # MOVE USP direction [C]: bit 3 clear (4E60-4E67) = MOVE An,USP
        # (store); bit 3 set (4E68-4E6F) = MOVE USP,An (load). Verified
        # against jefftranter/68000 disassembler (toolchain/disasm) and the
        # Minerva 1.98 source/binary pair: moveop's SS branch is
        # "move usp,a0 / adda.l d7,a0 / move a0,usp" (M/bv/chstk.asm),
        # encoded 4E68/D1C7/4E60 at $42DA in Minerva_1.98a1.bin.
        if 0x4E60 <= op <= 0x4E67:
            return functools.partial(self._op_moveusp, op, True)
        if 0x4E68 <= op <= 0x4E6F:
            return functools.partial(self._op_moveusp, op, False)
        if op == 0x4E70:
            return functools.partial(self._op_reset, op)
        if op == 0x4E71:
            return functools.partial(self._op_nop, op)
        if 0x4E40 <= op <= 0x4E4F:            # TRAP #0..15
            return functools.partial(self._op_trap, op)
        if op == 0x4E72:
            return functools.partial(self._op_stop, op)
        if op == 0x4E73:
            return functools.partial(self._op_rte, op)
        if op == 0x4E75:
            return functools.partial(self._op_rts, op)
        if op == 0x4E76:
            return functools.partial(self._op_trapv, op)
        if op == 0x4E77:
            return functools.partial(self._op_rtr, op)
        if (op & 0xFFC0) == 0x4E80 and ((op >> 3) & 7) != 1:
            return functools.partial(self._op_jsr, op)
        if (op & 0xFFC0) == 0x4EC0 and ((op >> 3) & 7) != 1:
            return functools.partial(self._op_jmp, op)
        return functools.partial(self._op_illegal, op)

    def _op_negx(self, op):
        size = S_1OP[(op >> 6) & 3]
        ea = self.ea_resolve(size, (op >> 3) & 7, op & 7)
        val = self.read_ea(size, ea)
        mask = MASK[size]
        res = (-val - self.x) & mask
        self.c = 0 if (val == 0 and self.x == 0) else 1
        self.x = self.c
        self.v = 1 if (val & (mask >> 1) + 1) and (res & (mask >> 1) + 1) else 0
        self.n = 1 if res & ((mask >> 1) + 1) else 0
        self.z = 0 if res else self.z
        self._wr_ea(size, ea, res)

    def _op_clr(self, op):
        size = S_1OP[(op >> 6) & 3]
        ea = self.ea_resolve(size, (op >> 3) & 7, op & 7)
        self._wr_ea(size, ea, 0)
        self._flags_logic(0, MASK[size])

    def _op_neg(self, op):
        size = S_1OP[(op >> 6) & 3]
        ea = self.ea_resolve(size, (op >> 3) & 7, op & 7)
        val = self.read_ea(size, ea)
        self._flags_sub(val, 0, MASK[size])
        self.x = self.c
        self._wr_ea(size, ea, (-val) & MASK[size])

    def _op_not(self, op):
        # NOT <ea>: logical complement. C and V are always cleared;
        # X is NOT affected (unlike NEG).
        size = S_1OP[(op >> 6) & 3]
        ea = self.ea_resolve(size, (op >> 3) & 7, op & 7)
        val = self.read_ea(size, ea)
        res = (~val) & MASK[size]
        self._flags_logic(res, MASK[size])
        self._wr_ea(size, ea, res)

    def _op_swap(self, op):
        r = op & 7
        self.d[r] = ((self.d[r] & 0xFFFF) << 16) | ((self.d[r] >> 16) & 0xFFFF)
        self._flags_logic(self.d[r], 0xFFFFFFFF)

    def _op_pea(self, op):
        m, r = (op >> 3) & 7, op & 7
        if m in (0, 1) or (m == 7 and r == 4):
            self._op_illegal(op)
            return
        ea = self.ea_resolve(LONG, m, r)
        self.push32(ea[1] & 0xFFFFFFFF)

    def _op_nbcd(self, op):
        # NBCD = SBCD with destination 0, using the same hardware formula
        # as _op_bcd's subtract path [C: 680x0 suite, real 68000].
        ea = self.ea_resolve(BYTE, (op >> 3) & 7, op & 7)
        val = self.read_ea(BYTE, ea)
        unadj = -val - self.x
        lo = -(val & 0x0F) - self.x
        if lo & 0xF0:
            lo_c = lo - 6
            xc = (unadj - 6) & 0x300
        else:
            lo_c = lo
            xc = unadj & 0x300
        top = -(val & 0xF0)
        if unadj & 0x100:
            top -= 0x60
        result = lo_c + top
        res = result & 0xFF
        self.z = 0 if res else self.z
        self.n = 1 if res & 0x80 else 0
        self.v = 1 if (unadj & ~result & 0x80) else 0
        self.c = self.x = 1 if xc != 0 else 0
        self._wr_ea(BYTE, ea, res)

    def _op_ext(self, op, size):
        r = op & 7
        if size == WORD:
            v = self.d[r] & 0xFF
            self.d[r] = (self.d[r] & 0xFFFF0000) | (0xFF00 if v & 0x80 else 0) | v
            self._flags_logic(self.d[r] & 0xFFFF, 0xFFFF)
        else:
            v = self.d[r] & 0xFFFF
            self.d[r] = (0xFFFF0000 if v & 0x8000 else 0) | v
            self._flags_logic(self.d[r], 0xFFFFFFFF)

    def _op_movem(self, op, store):
        """MOVEM register<->memory block move.

        The 16-bit register mask is a bitmap: bit i = D_i for i<8, A_(i-8)
        otherwise. A7 is never transferred by MOVEM (mask bit 15 is
        ignored); our loops simply never see it set for A7 in practice.
        Order rules that trip real implementations, both implemented here:
          - control-mode predecrement -(An) STORE walks registers A6..D0
            (descending), decrementing An once per register, so the first
            register listed lands at the lowest address;
          - predecrement LOAD and postincrement STORE are illegal [C: PRM];
          - all other modes walk D0..A6 ascending from the base address.
        """
        size = LONG if op & 0x0040 else WORD
        mask = self.fetch16()
        m, reg = (op >> 3) & 7, op & 7
        if store:
            # Register-to-memory: control-alterable or predecrement only.
            # Postincrement and PC-relative are illegal [C: PRM].
            if m in (0, 1, 3) or (m == 7 and reg in (2, 3, 4)):
                self._op_illegal(op)
                return
            if m == 4:                        # -(An): reversed mask, desc order
                # [C] The -(An) register mask is BIT-REVERSED (bit 15 = D0
                # ... bit 0 = A7) and registers transfer in DESCENDING order
                # (A7..D0), decrementing An before each transfer. ROM
                # evidence: Minerva mt_trap entry is 48E7 0106 =
                # movem.l d7/a5-a6,-(sp) (0106 is the bit-reversal of 6080)
                # and its exit pops 4CDF 6080 = movem.l (sp)+,d7/a5-a6.
                # Decoding 0106 with the normal layout pushed D1/D2/A0,
                # so the exit loaded A5 with a stale D2 (RAM-test pattern
                # 0x4C024C02) and the boot died in ss_init's A5 arithmetic.
                rm = bitrev16(mask)
                addr = self.a[reg]
                for i in range(15, -1, -1):
                    if rm & (1 << i):
                        v = self.a[i - 8] if i >= 8 else self.d[i]
                        addr = (addr - size) & 0xFFFFFFFF
                        if size == WORD:
                            self.wr16(addr, v & 0xFFFF)
                        else:
                            self.wr32(addr, v)
                self.a[reg] = addr
                return
            ea = self.ea_resolve(size, m, reg)
            if ea[0] != 'm':
                self._op_illegal(op)
                return
            addr = ea[1]
            for i in range(16):
                if mask & (1 << i):
                    v = self.a[i - 8] if i >= 8 else self.d[i]
                    if size == WORD:
                        self.wr16(addr, v & 0xFFFF)
                        addr += 2
                    else:
                        self.wr32(addr, v)
                        addr += 4
        else:
            # Memory-to-register: control or postincrement only;
            # predecrement and immediate are illegal [C: PRM].
            if m in (0, 1, 4) or (m == 7 and reg == 4):
                self._op_illegal(op)
                return
            ea = self.ea_resolve(size, m, reg)
            if ea[0] != 'm':
                self._op_illegal(op)
                return
            addr = ea[1]
            for i in range(16):
                if mask & (1 << i):
                    if size == WORD:
                        v = s16(self.rd16(addr))
                        addr += 2
                    else:
                        v = self.rd32(addr)
                        addr += 4
                    if i >= 8:
                        self.a[i - 8] = v & 0xFFFFFFFF
                    else:
                        self.d[i] = v & 0xFFFFFFFF
            if m == 3:
                # [C] postincrement advances An by the full block
                self.a[reg] = addr & 0xFFFFFFFF

    def _op_move_sr_from(self, op, ccr):
        if not ccr and not self.s:
            # stack the faulting OPCODE address; no side effects.
            self.exception(V_PRIV, pushed_pc=self.pc - 2)
            return
        if (op & 0x38) == 0x08:               # An destination illegal
            self._op_illegal(op)
            return
        ea = self.ea_resolve(WORD, (op >> 3) & 7, op & 7)
        if ea[0] == 'a':
            self._op_illegal(op)
            return
        self.write_ea(WORD, ea, self.ccr if ccr else self.sr)

    def _op_move_sr_to(self, op, ccr):
        if not ccr and not self.s:
            self.exception(V_PRIV, pushed_pc=self.pc - 2)
            return
        ea = self.ea_resolve(WORD, (op >> 3) & 7, op & 7)
        val = self.read_ea(WORD, ea)
        if ccr:
            self.ccr = val
        else:
            self.sr = val

    def _op_chk(self, op):
        # CHK <ea>,Dn: the EA is the signed UPPER BOUND and Dn is the
        # tested value. N reflects the tested value [C: PRM]. The stacked
        # return PC is the address after the instruction, not its opcode.
        ea = self.ea_resolve(WORD, (op >> 3) & 7, op & 7)
        bound = s16(self.read_ea(WORD, ea))
        reg = (op >> 9) & 7
        val = s16(self.d[reg] & 0xFFFF)
        self.n = 1 if val < 0 else 0
        self.v = 0
        self.c = 0                     # CHK: N from the tested value, V/C cleared [C: 680x0 suite]
        if val < 0 or val > bound:
            self.exception(V_CHK)

    def _op_lea(self, op):
        m, r = (op >> 3) & 7, op & 7
        if m in (0, 1) or (m == 7 and r == 4):
            self._op_illegal(op)
            return
        ea = self.ea_resolve(LONG, m, r)
        self.a[(op >> 9) & 7] = ea[1] & 0xFFFFFFFF

    def _op_tst(self, op):
        size = S_1OP[(op >> 6) & 3]
        ea = self.ea_resolve(size, (op >> 3) & 7, op & 7)
        self._flags_logic(self.read_ea(size, ea), MASK[size])

    def _op_tas(self, op):
        ea = self.ea_resolve(BYTE, (op >> 3) & 7, op & 7)
        val = self.read_ea(BYTE, ea)
        self._flags_logic(val, 0xFF)
        self._wr_ea(BYTE, ea, val | 0x80)

    def _op_link(self, op):
        # LINK An,#<displacement>: push An, An = SP, SP -= displacement.
        # The displacement is a sign-extended 16-bit word in the extension;
        # it is a multiple of 2 (the stack stays word-aligned).
        r = op & 7
        disp = s16(self.fetch16())
        # SP is decremented BEFORE An is read for the push: when An is A7
        # (the usual case) the value stacked is the already-decremented SP,
        # as real hardware does [C: 680x0 suite, LINK A7 tests].
        self.a[7] = (self.a[7] - 4) & 0xFFFFFFFF
        self.wr32(self.a[7], self.a[r])
        self.a[r] = self.a[7]
        # SP advances by the SIGNED displacement: negative values allocate
        # the frame, positive values are legal but rare.
        self.a[7] = (self.a[7] + disp) & 0xFFFFFFFF

    def _op_unlk(self, op):
        r = op & 7
        self.a[7] = self.a[r]
        self.a[r] = self.pop32()

    def _op_moveusp(self, op, to_usp):
        if not self.s:
            self.exception(V_PRIV, pushed_pc=self.pc - 2)
            return
        r = op & 7
        if to_usp:
            self.usp = self.a[r]
        else:
            self.a[r] = self.usp

    def _op_reset(self, op):
        if not self.s:
            self.exception(V_PRIV, pushed_pc=self.pc - 2)
            return
        if hasattr(self.bus, 'reset_devices'):
            self.bus.reset_devices()

    def _op_nop(self, op):
        pass

    def _op_trap(self, op):
        self.exception(V_TRAP0 + (op & 0xF))

    def _op_stop(self, op):
        if not self.s:
            self.exception(V_PRIV, pushed_pc=self.pc - 2)
            return
        self.sr = self.fetch16()
        self.stopped = True

    def _op_rte(self, op):
        if not self.s:
            self.exception(V_PRIV, pushed_pc=self.pc - 2)
            return
        sr = self.pop16()
        pc = self.pop32()
        self.sr = sr
        self.pc = pc

    def _op_rts(self, op):
        self.pc = self.pop32()

    def _op_rtr(self, op):
        self.ccr = self.pop16()
        self.pc = self.pop32()

    def _op_trapv(self, op):
        if self.v:
            self.exception(V_TRAPV)

    def _op_jsr(self, op):
        m, r = (op >> 3) & 7, op & 7
        if m in (0, 1, 3) or (m == 7 and r == 4):
            self._op_illegal(op)
            return
        ea = self.ea_resolve(LONG, m, r)
        self.push32(self.pc)
        self.pc = ea[1] & 0xFFFFFFFF

    def _op_jmp(self, op):
        m, r = (op >> 3) & 7, op & 7
        if m in (0, 1, 3) or (m == 7 and r == 4):
            self._op_illegal(op)
            return
        ea = self.ea_resolve(LONG, m, r)
        self.pc = ea[1] & 0xFFFFFFFF

    # ------------------------------------------------------------ group 5

    def _cls_group5(self, op):
        if (op & 0x00C0) == 0x00C0:           # ss=11: Scc / DBcc
            if (op >> 3) & 7 == 1:
                return functools.partial(self._op_dbcc, op)
            return functools.partial(self._op_scc, op)
        if op & 0x0100:                       # SUBQ
            return functools.partial(self._op_q, op, False)
        return functools.partial(self._op_q, op, True)   # ADDQ

    def _op_q(self, op, add):
        data = ((op >> 9) & 7) or 8
        size = S_1OP[(op >> 6) & 3]
        m, reg = (op >> 3) & 7, op & 7
        if m == 1:                            # to An: no flags, whole reg
            if add:
                self.a[reg] = (self.a[reg] + data) & 0xFFFFFFFF
            else:
                self.a[reg] = (self.a[reg] - data) & 0xFFFFFFFF
            return
        ea = self.ea_resolve(size, m, reg)
        val = self.read_ea(size, ea)
        mask = MASK[size]
        if add:
            res = self._flags_add(data, val, mask)
        else:
            res = self._flags_sub(data, val, mask)
        self.x = self.c
        self.write_ea(size, ea, res)

    def _op_scc(self, op):
        cc = (op >> 8) & 0xF
        ea = self.ea_resolve(BYTE, (op >> 3) & 7, op & 7)
        self._wr_ea(BYTE, ea, 0xFF if self.cond(cc) else 0)

    def _op_dbcc(self, op):
        # [C] DBcc's 16-bit displacement is measured from the ADDRESS
        # OF THE EXTENSION WORD (not from the following instruction,
        # as Bcc is): "DBF Dn,self" therefore encodes as FFFE. Verified
        # against Minerva's TIMER-style delay loops (51CF FFFE at $42C,
        # self-loop) and the JM listing's "041A TIMER3 DBF D0,TIMER3".
        cc = (op >> 8) & 0xF
        r = op & 7
        off = s16(self.fetch16())
        if not self.cond(cc):
            v = (self.d[r] - 1) & 0xFFFF
            self.d[r] = (self.d[r] & 0xFFFF0000) | v
            if v != 0xFFFF:
                self.pc = (self.pc - 2 + off) & 0xFFFFFFFF

    # ------------------------------------------------------ group 6 (Bcc)

    def _op_bcc(self, op):
        """Bcc/BSR with the two 68000 displacement forms.

        [C] The displacement base is the word immediately FOLLOWING the
        opcode word — for the 8-bit form that is simply PC-after-opcode;
        for the 16-bit form it is the ADDRESS OF THE EXTENSION WORD
        (i.e. PC-after-opcode again), NOT the word after it. Verified
        against PM's BRA.W at $50 (ext 00E8 -> $13A = CHKRAMEX, whose
        TST.L bytes match the JM listing) and BEQ.W at $140 (ext FF12 ->
        $54, a SUBI/BNE/ADDQ/RTE exception tail); executing either with
        a +2 base lands mid-instruction. DBcc uses the same base.

        Branch targets are NOT pc-relative to the instruction end: the
        8-bit and 16-bit forms share the base rule above.
        """
        cc = (op >> 8) & 0xF
        off = op & 0xFF
        base = self.pc                        # word after the opcode
        if off == 0:
            off = s16(self.fetch16())
        else:
            off = s8(off)
        if cc == 1:                           # BSR
            self.push32(self.pc)              # return addr = instruction end
            self.pc = (base + off) & 0xFFFFFFFF
            return
        if self.cond(cc):
            self.pc = (base + off) & 0xFFFFFFFF

    # ---------------------------------------------------------- group 7

    def _op_moveq(self, op):
        if op & 0x0100:
            self._op_illegal(op)
            return
        v = s8(op & 0xFF) & 0xFFFFFFFF
        self.d[(op >> 9) & 7] = v
        self._flags_logic(v, 0xFFFFFFFF)

    # ------------------------------------------------------------ group 8

    def _cls_group8(self, op):
        ss = (op >> 6) & 3
        m = (op >> 3) & 7
        dirbit = (op >> 8) & 1
        if ss == 3:                           # DIVU / DIVS
            return functools.partial(self._op_div, op, bool(dirbit))
        if dirbit and ss == 0 and m in (0, 1):   # SBCD (EA field: 0=Dn, 1=-(An))
            return functools.partial(self._op_bcd, op, False)
        if dirbit:
            return functools.partial(self._op_dir, op, 'or')
        return functools.partial(self._op_ea_dn, op, 'or')

    # --------------------------------------------------------- groups 9/D

    def _cls_group9D(self, op, kind):
        ss = (op >> 6) & 3
        m = (op >> 3) & 7
        dirbit = (op >> 8) & 1
        if ss == 3:                           # ADDA/SUBA (bit8: W/L)
            return functools.partial(self._op_adda, op, kind)
        if dirbit and m in (0, 1):            # ADDX / SUBX (memory form
            # is mode 001 - An direct is illegal for ADD Dn,<ea> and the
            # 68000 repurposes it for ADDX/SUBX -(Ay),-(Ax). Mode 100 is
            # the legal ADD.L Dn,-(An). ROM evidence: Minerva 1.98a1 ROM1
            # $42C2 = DFA1 = ADD.L D7,-(A1) (SuperBASIC bv bunch-chain
            # walk) decoded as ADDX decremented A7 4 bytes per loop
            # iteration; the leaked supervisor stack made the block's
            # final RTE pop PC $43F00000 and the boot died in an illegal-
            # instruction loop. [C]
            return functools.partial(self._op_addx, op, kind == 'add')
        if dirbit:
            return functools.partial(self._op_dir, op, kind)
        return functools.partial(self._op_ea_dn, op, kind)

    def _op_ea_dn(self, op, kind):
        size = S_1OP[(op >> 6) & 3]
        dn = (op >> 9) & 7
        # Mode 1 (An) is a legal *source* for the data ALU groups:
        # SUB.L A6,D0 = 0x908E reads the full register. Only An as a
        # destination is illegal, handled in _op_dir.
        ea = self.ea_resolve(size, (op >> 3) & 7, op & 7)
        val = self.read_ea(size, ea)
        reg = self.d[dn] & MASK[size]
        mask = MASK[size]
        if kind == 'cmp':
            self._flags_sub(val, reg, mask, keep_x=True)  # CMP: X unaffected [C: 680x0 suite]
            return
        if kind == 'add':
            res = self._flags_add(val, reg, mask)
            self.x = self.c
        elif kind == 'sub':
            res = self._flags_sub(val, reg, mask)
            self.x = self.c
        else:
            res = {'or': val | reg, 'and': val & reg}[kind]
            self._flags_logic(res, mask)
        self.d[dn] = (self.d[dn] & ~mask) | res

    def _op_dir(self, op, kind):
        size = S_1OP[(op >> 6) & 3]
        dn = (op >> 9) & 7
        m, reg = (op >> 3) & 7, op & 7
        if m == 1:
            self._op_illegal(op)
            return
        val = self.d[dn] & MASK[size]
        ea = self.ea_resolve(size, m, reg)
        dst = self.read_ea(size, ea)
        mask = MASK[size]
        if kind == 'add':
            res = self._flags_add(val, dst, mask)
            self.x = self.c
        elif kind == 'sub':
            res = self._flags_sub(val, dst, mask)
            self.x = self.c
        else:
            res = {'or': val | dst, 'and': val & dst, 'eor': val ^ dst}[kind]
            self._flags_logic(res, mask)
        self.write_ea(size, ea, res)

    def _op_adda(self, op, kind):
        size = LONG if op & 0x0100 else WORD
        an = (op >> 9) & 7
        ea = self.ea_resolve(size, (op >> 3) & 7, op & 7)
        val = self.read_ea(size, ea)
        if size == WORD:
            val = s16(val) & 0xFFFFFFFF
        if kind == 'add':
            self.a[an] = (self.a[an] + val) & 0xFFFFFFFF
        else:
            self.a[an] = (self.a[an] - val) & 0xFFFFFFFF

    def _op_addx(self, op, add):
        """ADDX/SUBX with the two modes: register-register or memory-memory.

        In memory mode both An are PREdecremented (unlike normal -(An)
        addressing, which the EA resolver would handle) before each byte,
        so the operands stream backwards - the standard multi-precision
        idiom. Z is only CLEARED by a non-zero result (never set), so a
        multi-word compare chain can test Z once at the end.
        """
        size = S_1OP[(op >> 6) & 3]
        rx, ry = (op >> 9) & 7, op & 7
        mode = (op >> 3) & 7
        mask = MASK[size]
        if mode == 0:
            dx = self.d[rx] & mask
            dy = self.d[ry] & mask
        else:
            # Source -(An) is evaluated (decremented + read) before the
            # destination -(An), same as ABCD/SBCD; A7 byte steps by 2.
            def predec(r):
                step = 2 if (r == 7 and size == BYTE) else size
                self.a[r] = (self.a[r] - step) & 0xFFFFFFFF
                return self._rd(size, self.a[r])
            dy = predec(ry)
            dx = predec(rx)
        sb = (mask >> 1) + 1
        if add:
            raw = dx + dy + self.x
            self.c = 1 if raw > mask else 0
            self.v = 1 if (dx & sb) == (dy & sb) and ((raw & sb) != (dx & sb)) else 0
        else:
            raw = dx - dy - self.x
            self.c = 1 if (dx & mask) < ((dy & mask) + self.x) else 0
            self.v = 1 if (dx & sb) != (dy & sb) and ((raw & sb) != (dx & sb)) else 0
        res = raw & mask
        self.x = self.c
        self.n = 1 if res & sb else 0
        self.z = 0 if res else self.z
        if mode == 0:
            self.d[rx] = (self.d[rx] & ~mask) | res
        else:
            self._wr(size, self.a[rx], res)

    def _op_bcd(self, op, add):
        # ABCD/SBCD allow only EA modes 0 (Dn) and 1 (-(An)); the classifier
        # already restricted us to those. A7 byte pre-decrement steps by 2
        # to keep the SP word-aligned [C: 680x0 suite, real 68000].
        rx, ry = (op >> 9) & 7, op & 7
        mode = (op >> 3) & 7
        if mode == 0:
            dx = self.d[rx] & 0xFF
            dy = self.d[ry] & 0xFF
        else:
            # Source EA -(An) is evaluated (decremented + read) BEFORE the
            # destination -(An); when both use the same An it is decremented
            # twice [C: 680x0 suite]. A7 byte pre-decrement steps by 2.
            def predec(r):
                step = 2 if r == 7 else 1
                self.a[r] = (self.a[r] - step) & 0xFFFFFFFF
                return self.rd8(self.a[r])
            dy = predec(ry)
            dx = predec(rx)
        # The 68000's BCD adjust, confirmed 100% against real-hardware
        # vectors [C: jscrane/r65emu#208 formula; verified on the 680x0
        # suite]: result = lo_c + top + 0x60-if-unadjusted>0x99, where
        # lo_c adds 6 when the unmasked low-nibble sum exceeds 9.
        # V = (~unadjusted) & result & 0x80 (add) / unadjusted & ~result
        # & 0x80 (sub); C = X = decimal carry/borrow.
        if add:
            unadj = dx + dy + self.x
            lo = (dx & 0x0F) + (dy & 0x0F) + self.x
            lo_c = lo + 6 if lo > 9 else lo
            top = (dx & 0xF0) + (dy & 0xF0)
            result = lo_c + top + (0x60 if unadj > 0x99 else 0)
            res = result & 0xFF
            self.v = 1 if ((~unadj) & result & 0x80) else 0
            self.c = self.x = 1 if unadj > 0x99 else 0
        else:
            unadj = dx - dy - self.x
            lo = (dx & 0x0F) - (dy & 0x0F) - self.x
            if lo & 0xF0:
                lo_c = lo - 6
                xc = (unadj - 6) & 0x300
            else:
                lo_c = lo
                xc = unadj & 0x300
            top = (dx & 0xF0) - (dy & 0xF0)
            if unadj & 0x100:
                top -= 0x60
            result = lo_c + top
            res = result & 0xFF
            self.v = 1 if (unadj & ~result & 0x80) else 0
            self.c = self.x = 1 if xc != 0 else 0
        self.z = 0 if res else self.z
        self.n = 1 if res & 0x80 else 0
        if mode == 0:
            self.d[rx] = (self.d[rx] & 0xFFFFFF00) | res
        else:
            self.wr8(self.a[rx], res)

    def _op_cmpm(self, op):
        size = S_1OP[(op >> 6) & 3]
        rx, ry = (op >> 9) & 7, op & 7
        # Evaluate both (An)+ sequentially: when both operands use the same
        # register, the second read sees the already-incremented pointer
        # [C: 680x0 suite]. A7 byte post-increment steps by 2 (SP stays
        # word-aligned).
        step_x = 2 if (rx == 7 and size == BYTE) else size
        step_y = 2 if (ry == 7 and size == BYTE) else size
        ax = self.a[rx]
        vx = self._rd(size, ax)
        self.a[rx] = (ax + step_x) & 0xFFFFFFFF
        ay = self.a[ry]
        vy = self._rd(size, ay)
        self.a[ry] = (ay + step_y) & 0xFFFFFFFF
        # CMPM computes mem[Ax]+ - mem[Ay]+ (not the other way round)
        # [C: 680x0 suite]; X unaffected.
        self._flags_sub(vy, vx, MASK[size], keep_x=True)

    def _op_div(self, op, signed):
        """DIVU/DIVS.W <ea>,Dn: 32-bit dividend, 16-bit divisor.

        Result: quotient in the low word, remainder in the high word
        (remainder carries the dividend's sign for DIVS). Overflow (V=1,
        operands unchanged) when the quotient does not fit 16 bits.
        Division by zero raises the trap immediately, per the PRM.
        """
        ea = self.ea_resolve(WORD, (op >> 3) & 7, op & 7)
        src = self.read_ea(WORD, ea)
        dn = (op >> 9) & 7
        if src == 0:
            self.c = 0
            self.exception(V_ZERODIV)
            return
        dst = self.d[dn]
        if signed:
            num, den = s32(dst), s16(src)
            q = abs(num) // abs(den)
            if (num < 0) != (den < 0):
                q = -q
            r = num - q * den
            if q > 0x7FFF or q < -0x8000:
                self.v = 1
                self.c = 0
                return
            self.d[dn] = ((r & 0xFFFF) << 16) | (q & 0xFFFF)
            self.z = 1 if q == 0 else 0
            self.n = 1 if q & 0x8000 else 0
        else:
            q, r = divmod(dst & 0xFFFFFFFF, src)
            if q > 0xFFFF:
                self.v = 1
                self.c = 0
                return
            self.d[dn] = ((r & 0xFFFF) << 16) | (q & 0xFFFF)
            self.z = 1 if q == 0 else 0
            self.n = 1 if q & 0x8000 else 0
        self.c = self.v = 0

    # ------------------------------------------------------------ group B

    def _cls_groupB(self, op):
        ss = (op >> 6) & 3
        m = (op >> 3) & 7
        dirbit = (op >> 8) & 1
        if ss == 3:                            # CMPA
            return functools.partial(self._op_cmpa, op)
        if not dirbit:                         # CMP <ea>,Dn
            return functools.partial(self._op_ea_dn, op, 'cmp')
        if m == 1:                             # CMPM
            return functools.partial(self._op_cmpm, op)
        return functools.partial(self._op_dir, op, 'eor')   # EOR Dn,<ea>

    def _op_cmpa(self, op):
        size = LONG if op & 0x0100 else WORD
        an = (op >> 9) & 7
        ea = self.ea_resolve(size, (op >> 3) & 7, op & 7)
        val = self.read_ea(size, ea)
        if size == WORD:
            val = s16(val) & 0xFFFFFFFF
        self._flags_sub(val, self.a[an] & 0xFFFFFFFF, 0xFFFFFFFF, keep_x=True)  # CMPA: X unaffected

    # ------------------------------------------------------------ group C

    def _cls_groupC(self, op):
        ss = (op >> 6) & 3
        m = (op >> 3) & 7
        dirbit = (op >> 8) & 1
        if ss == 3 and not dirbit:             # MULU
            return functools.partial(self._op_mul, op, False)
        if ss == 3 and dirbit:                 # MULS
            return functools.partial(self._op_mul, op, True)
        if dirbit and ss == 0 and m in (0, 1):  # ABCD (EA field: 0=Dn, 1=-(An))
            return functools.partial(self._op_bcd, op, True)
        if (op & 0xF1F8) == 0xC140:
            return functools.partial(self._op_exg, op, 'dd')
        if (op & 0xF1F8) == 0xC148:
            return functools.partial(self._op_exg, op, 'aa')
        if (op & 0xF1F8) == 0xC188:
            return functools.partial(self._op_exg, op, 'da')
        if dirbit:
            return functools.partial(self._op_dir, op, 'and')
        return functools.partial(self._op_ea_dn, op, 'and')

    def _op_mul(self, op, signed):
        ea = self.ea_resolve(WORD, (op >> 3) & 7, op & 7)
        src = self.read_ea(WORD, ea)
        dn = (op >> 9) & 7
        dst = self.d[dn] & 0xFFFF
        res = (s16(src) * s16(dst)) if signed else (src * dst)
        self.d[dn] = res & 0xFFFFFFFF
        self.z = 1 if res == 0 else 0
        self.n = 1 if res & 0x80000000 else 0
        self.c = self.v = 0

    def _op_exg(self, op, which):
        rx, ry = (op >> 9) & 7, op & 7
        if which == 'dd':
            self.d[rx], self.d[ry] = self.d[ry], self.d[rx]
        elif which == 'aa':
            self.a[rx], self.a[ry] = self.a[ry], self.a[rx]
        else:
            self.d[rx], self.a[ry] = self.a[ry], self.d[rx]

    # ---------------------------------------------------------- group E

    _MEMSHIFT = {0: 'ASR', 1: 'ASL', 2: 'LSR', 3: 'LSL',
                 4: 'ROXR', 5: 'ROXL', 6: 'ROR', 7: 'ROL'}

    def _op_shift(self, op):
        if (op >> 6) & 3 == 3:                 # memory form (word, count 1)
            name = self._MEMSHIFT[(op >> 8) & 7]
            ea = self.ea_resolve(WORD, (op >> 3) & 7, op & 7)
            val = self.read_ea(WORD, ea)
            self._wr_ea(WORD, ea, self._shift_do(name, val, 1, WORD))
            return
        size = S_1OP[(op >> 6) & 3]
        left = op & 0x0100
        rotx = op & 0x0010
        logical = op & 0x0008
        if left:
            name = 'LSL' if logical else 'ASL'
            if rotx:
                name = 'ROL' if logical else 'ROXL'
        else:
            name = 'LSR' if logical else 'ASR'
            if rotx:
                name = 'ROR' if logical else 'ROXR'
        if op & 0x0020:                        # count in register
            count = self.d[(op >> 9) & 7] & 0x3F
        else:
            count = ((op >> 9) & 7) or 8
        r = op & 7
        val = self.d[r] & MASK[size]
        self.d[r] = (self.d[r] & ~MASK[size]) | self._shift_do(name, val, count, size)

    def _shift_do(self, name, val, count, size):
        """Apply one shift/rotate and set flags. `count` is pre-masked.

        Flag notes that differ per family: C/X take the last bit shifted
        out; for rotates, C copies the wrapped bit and X only follows C
        in the ROX family (ROL/ROR leave X alone - approximated here as
        X:=C, a documented [S] simplification pending S6 timing/flag
        work). LSx/ASR clear V always; ASL sets V if the MSB changed at
        any time during the shift [C: PRM].
        """
        mask = MASK[size]
        width = mask.bit_length() - 1         # 7 / 15 / 31
        w = width + 1                         # 8 / 16 / 32
        if count == 0:
            # Zero count: N/Z from the value, V/C cleared - except ROX,
            # where C := X and X is left unchanged [C: 680x0 suite].
            self._flags_logic(val, mask)
            if name in ('ROXL', 'ROXR'):
                self.c = self.x
            return val
        sb = 1 << width
        if name == 'ASL':
            res = val << count
            # C = the LAST bit shifted out: bit (w - count) of the value
            # (0 if the count exceeds the operand width). ROM evidence
            # (core bug 14): Minerva ss_int2 does LSL.B #4,D7 (E90F) on the
            # $18021 pending byte and branches BCS->exint / BMI->frint; a
            # result-bit carry sent the frame interrupt to the EXTERNAL
            # handler and no keyboard poll ever ran.
            self.c = (val >> (w - count)) & 1 if count <= w else 0
            self.x = self.c
            res &= mask
            # [C] PRM: ASL sets V if the MSB is CHANGED at any time
            # during the shift (not always cleared). Minerva od/conx.asm
            # io_edlin exit test "asl.l #8,d7; bvc.l ed_next" relies on
            # the dis_entr termination flag (bit 23) landing in bit 31
            # to set V; without it ENTER never terminates a SuperBASIC
            # line (core bug 18).
            msb0 = (val >> width) & 1
            self.v = 0
            for j in range(1, count + 1):
                bj = (val >> (width - j)) & 1 if j <= width else 0
                if bj != msb0:
                    self.v = 1
                    break
            self._setnz(res, mask)
            return res
        if name == 'ASR':
            sv = s8(val) if size == BYTE else (s16(val) if size == WORD else s32(val))
            # C takes bit (count-1) of the UNSIGNED operand: for count beyond
            # the operand width the hardware reads 0, not the sign fill
            # [C: 680x0 suite, real 68000]
            self.c = (val >> (count - 1)) & 1
            self.x = self.c
            res = (sv >> count) & mask
            self.v = 0
            self._setnz(res, mask)
            return res
        if name == 'LSL':
            res = val << count
            # C = the last bit shifted out (see the ASL note above)
            self.c = (val >> (w - count)) & 1 if count <= w else 0
            self.x = self.c
            res &= mask
            self.v = 0
            self._setnz(res, mask)
            return res
        if name == 'LSR':
            self.c = (val >> (count - 1)) & 1
            self.x = self.c
            res = (val >> count) & mask
            self.v = 0
            self._setnz(res, mask)
            return res
        if name == 'ROXL':
            v = (val & mask) | (self.x << w)
            sh = count % (w + 1)
            if sh:
                v = ((v << sh) | (v >> (w + 1 - sh))) & ((1 << (w + 1)) - 1)
            self.x = self.c = (v >> w) & 1
            res = v & mask
            self.v = 0
            self._setnz(res, mask)
            return res
        if name == 'ROXR':
            # Rotate right through X: ring of w+1 bits (operand + X at bit w).
            # Result = low w bits of the rotated ring; C = X = the original
            # ring bit (count-1) mod (w+1) = the last bit rotated out [C].
            ring = w + 1
            v = (val & mask) | (self.x << w)
            sh = count % ring
            vp = ((v >> sh) | (v << (ring - sh))) & ((1 << ring) - 1) if sh else v
            res = vp & mask
            self.c = self.x = (v >> ((count - 1) % ring)) & 1
            self.v = 0
            self._setnz(res, mask)
            return res
        if name == 'ROL':
            # C = the LAST bit rotated out of the MSB: for k single left
            # rotations the bits out are b7,b6,..., so C = original bit
            # (w-k)%w (0 when k%w==0). X is NOT affected by ROL/ROR [C:
            # 68000 PRG]; faking X:=C broke Minerva's I2C "verlp" bus
            # init in m/ii/drive.asm, which rotates $ff through X nine
            # times and exits only when the initial X=0 comes back round
            # (core bug 15).
            sh = count % w
            res = (((val << sh) | (val >> (w - sh))) & mask) if sh else val
            self.c = (val >> ((w - sh) % w)) & 1
            self.v = 0
            self._setnz(res, mask)
            return res
        # ROR: bits out are b0,b1,... so C = original bit (count-1)%w.
        # X untouched (see the ROL note).
        sh = count % w
        res = (((val >> sh) | (val << (w - sh))) & mask) if sh else val
        self.c = (val >> ((sh + w - 1) % w)) & 1
        self.v = 0
        self._setnz(res, mask)
        return res

    # --------------------------------------------------- line-A/F, traps

    def _op_lineA(self, op):
        self.exception(V_LINEA, pushed_pc=self.pc - 2)

    def _op_lineF(self, op):
        self.exception(V_LINEF, pushed_pc=self.pc - 2)

    def trap(self, n):
        self.exception(V_TRAP0 + (n & 0xF))
