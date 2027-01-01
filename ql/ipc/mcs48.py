# Copyright (c) 2026 Andrew Christison. MIT licence, see LICENSE.
"""MCS-48 (8048/8049) CPU core for the QL IPC second processor.

Table-driven core in the house style (see ql/m68k/core.py). Encodings and
cycle counts cross-checked against the Intel MCS-48 opcode matrix
(reference: MAME src/devices/cpu/mcs48/mcs48.cpp, reference-only per house
rules) and against the QL IPC8049 firmware itself (resources/ipc8049.txt,
JV 970715 disassembly), which exercises almost the entire instruction set.

Machine model (8049 as used in the QL IPC):
  - 2 KB internal program memory, 11-bit PC. JMP/CALL embed the target
    256-byte page in the OPCODE high nibble (04 = page 0, 24 = page 1,
    ... F4 = page 7); MOVP/JMPP stay inside the current page.
  - 128 bytes internal RAM: R0-R7 bank0 at $00-$07, the 8-level stack
    at $08-$17 (2 bytes/level, wraps on SP bits 0-2), R0-R7 bank1 at
    $18-$1F, scratch $20-$7F.
  - PSW: b7 CY, b6 AC, b5 F0, b4 BS (bank select), b3 reads as 1,
    b2-b0 SP.  RETR restores bits 4-7 from the pushed stack byte.
  - One cycle = 15 oscillator periods (11 MHz crystal -> 1.3636 us).
  - 8-bit timer: STRT T counts every 32 cycles, STRT CNT counts T1
    falling edges, STOP TCNT halts; overflow sets TF (JTF clears it)
    and requests the timer interrupt (vector $007) if EN TCNTI.
  - External INT (vector $003) if EN I, active low, edge latched.
  - No interrupt nesting; RETR re-arms (ISRs must end in RETR).
    External INT has priority over timer overflow [C: MAME mcs48.cpp];
    an overflow while interrupts are disabled sets TF for JTF but is
    not latched as a future IRQ.
  - IN A,Pp ANDs the pins with the port latch (quasi-bidirectional
    open-drain read-back); ANL/ORL Pp,#n read-modify-write the latch.

Host interface hooks (all optional callables):
  port_in(p, latch)   -> pins level for P1/P2 (default: latch)
  port_out(p, value)  -> called when the P1/P2 latch changes
  bus_in()            -> BUS read strobe (INS A,BUS)
  bus_out(v)          -> BUS write strobe (OUTL BUS,A)
  t1_level()          -> T1 pin level (default high)
  int_level()         -> INT pin level (default high, active low)
"""

import sys


class MCS48:
    """8049 CPU state + fetch/decode/execute. One step() = one instruction."""

    def __init__(self, rom, port_in=None, port_out=None, bus_in=None,
                 bus_out=None, t1_level=None, int_level=None):
        self.rom = bytes(rom)
        if len(self.rom) < 0x800:
            self.rom = self.rom + bytes(0x800 - len(self.rom))
        self.ram = bytearray(128)
        self.a = 0
        self.pc = 0
        self.psw = 0x08          # SP=0, BS=0, b3 reads 1
        self.f1 = 0
        self.t = 0
        self.timer_mode = 0      # 0 stopped, 1 timer (cycle/32), 2 counter
        self.timer_prescale = 0
        self.tf = 0
        self.timer_pending = 0   # overflow latched only while EN TCNTI [C: MAME]
        self.en_i = 0
        self.en_tcnti = 0
        self.int_pending = 0     # ext INT edge latched
        self.in_isr = 0
        self.p1 = 0xFF           # port latches
        self.p2 = 0xFF
        self.bus = 0xFF
        self.cycles = 0
        # host hooks
        self.port_in = port_in or (lambda p, latch: latch)
        self.port_out = port_out or (lambda p, value: None)
        self.bus_in = bus_in or (lambda: 0xFF)
        self.bus_out = bus_out or (lambda v: None)
        self.t1_level = t1_level or (lambda: 1)
        self.int_level = int_level or (lambda: 1)
        self._t1_last = 1

    # --- PSW helpers -------------------------------------------------
    @property
    def cy(self):
        return (self.psw >> 7) & 1

    @property
    def ac(self):
        return (self.psw >> 6) & 1

    @property
    def f0(self):
        return (self.psw >> 5) & 1

    @property
    def bs(self):
        return (self.psw >> 4) & 1

    @property
    def sp(self):
        return self.psw & 0x07

    def _psw_set(self, bit, val):
        self.psw = (self.psw & ~(1 << bit)) | ((1 if val else 0) << bit)

    # --- registers ----------------------------------------------------
    def _rbase(self):
        return 0x18 if self.bs else 0x00

    def r(self, i):
        return self.ram[self._rbase() + i]

    def set_r(self, i, v):
        self.ram[self._rbase() + i] = v & 0xFF

    # --- stack --------------------------------------------------------
    def _push(self, psw_pc_hi, pcl):
        slot = 0x08 + self.sp * 2
        self.ram[slot] = pcl
        self.ram[slot + 1] = psw_pc_hi
        self.psw = (self.psw & 0xF8) | ((self.sp + 1) & 0x07)

    def _pop(self):
        self.psw = (self.psw & 0xF8) | ((self.sp - 1) & 0x07)
        slot = 0x08 + self.sp * 2
        return self.ram[slot + 1], self.ram[slot]

    # --- flags --------------------------------------------------------
    def _add(self, b, carry=0):
        s = self.a + b + carry
        self._psw_set(7, 1 if s > 0xFF else 0)                     # CY
        self._psw_set(6, 1 if (self.a & 0x0F) + (b & 0x0F) + carry > 0x0F else 0)  # AC
        self.a = s & 0xFF

    def _da(self):
        # standard 8048 decimal adjust
        carry = self.cy
        if (self.a & 0x0F) > 9 or self.ac:
            self.a += 0x06
            if self.a > 0xFF:
                carry = 1
            self.a &= 0xFF
        if carry or (self.a >> 4) > 9:
            self.a = (self.a + 0x60) & 0xFF
            carry = 1
        self._psw_set(7, carry)

    # --- fetch --------------------------------------------------------
    def _fetch(self):
        b = self.rom[self.pc & 0x7FF]
        self.pc = (self.pc + 1) & 0x7FF
        return b

    def _imm(self):
        return self._fetch()

    # --- timer / interrupts -------------------------------------------
    def _tick_timer(self, cycles):
        """Advance the timer/counter by the cycles just burned [C: MAME].

        Timer mode accumulates ALL instruction cycles through the /32
        prescaler; counter mode samples T1 once per cycle so a falling
        edge between two instructions is never missed. The old core
        ticked a fixed one cycle per instruction, which made the 8049
        timer (and therefore the speaker/baud generator) ~1.5x too slow.
        """
        if self.timer_mode == 1:
            self.timer_prescale += cycles
            while self.timer_prescale >= 32:
                self.timer_prescale -= 32
                self._tinc()
        elif self.timer_mode == 2:
            for _ in range(cycles):
                lvl = self.t1_level() & 1
                if self._t1_last == 1 and lvl == 0:
                    self._tinc()
                self._t1_last = lvl

    def _tinc(self):
        self.t = (self.t + 1) & 0xFF
        if self.t == 0:
            self.tf = 1
            # [C: MAME] an overflow with interrupts disabled is visible
            # to JTF but is NOT latched as an interrupt request.
            if self.en_tcnti:
                self.timer_pending = 1

    def _poll_interrupts(self):
        if self.int_level() == 0:
            self.int_pending = 1
        if self.in_isr:
            return False
        # [C: MAME] external INT has priority over timer overflow.
        if self.en_i and self.int_pending:
            self.int_pending = 0
            self.in_isr = 1
            self._vector(0x003)
            return True
        if self.en_tcnti and self.timer_pending:
            self.timer_pending = 0
            self.in_isr = 1
            self._vector(0x007)
            return True
        return False

    def _vector(self, target):
        # interrupt = forced CALL: push PC + PSW high nibble
        self._push((self.psw & 0xF0) | ((self.pc >> 8) & 0x07), self.pc & 0xFF)
        self.pc = target

    # --- ports --------------------------------------------------------
    def _port_read(self, p):
        latch = self.p1 if p == 1 else self.p2
        return self.port_in(p, latch) & latch   # quasi-bidirectional read

    def _port_write(self, p, v):
        v &= 0xFF
        if p == 1:
            self.p1 = v
        else:
            self.p2 = v
        self.port_out(p, v)

    # --- execution -----------------------------------------------------
    def step(self):
        """Execute one instruction; returns its cycle count (1 or 2)."""
        if self._poll_interrupts():
            self.cycles += 2
            self._tick_timer(2)      # interrupt acknowledgement burns cycles
            return 2
        op = self._fetch()
        cyc = 1
        hi, lo = op >> 4, op & 0x0F
        r = op & 7

        # -- opcode matrix (rows hi=0..F, cols lo=0..F) ------------------
        if op == 0x00:                                   # NOP
            pass
        elif op == 0x02:                                  # OUTL BUS,A
            self.bus = self.a
            self.bus_out(self.a)
            cyc = 2
        elif op in (0x03, 0x13):                          # ADD/ADDC A,#n
            self._add(self._imm(), self.cy if op == 0x13 else 0)
            cyc = 2
        elif lo == 0x4:                                    # JMP or CALL
            page = hi >> 1
            a8 = self._imm()
            # hi even -> JMP (04,24,..E4); hi odd -> CALL (14,34,..F4):
            # CALL pushes the return address (PC past the operand byte)
            # with the PSW high nibble.
            if hi & 1:
                self._push((self.psw & 0xF0) | ((self.pc >> 8) & 0x07),
                           self.pc & 0xFF)
            self.pc = (page << 8) | a8
            cyc = 2
        elif op == 0x05:                                  # EN I
            self.en_i = 1
        elif op == 0x07:                                  # DEC A
            self.a = (self.a - 1) & 0xFF
        elif op == 0x08:                                  # INS A,BUS
            self.a = self.bus_in() & 0xFF
            cyc = 2
        elif op in (0x09, 0x0A):                          # IN A,P1/P2
            self.a = self._port_read(1 if op == 0x09 else 2)
            cyc = 2
        elif hi == 0x1:
            if op in (0x10, 0x11):                        # INC @R0/@R1
                a = self.r(op & 1)
                self.ram[a] = (self.ram[a] + 1) & 0xFF
            elif op == 0x15:                              # DIS I
                self.en_i = 0
            elif op == 0x17:                              # INC A
                self.a = (self.a + 1) & 0xFF
            else:                                         # 18-1F INC Rr
                self.set_r(r, self.r(r) + 1)
        elif hi == 0x2:
            if op in (0x20, 0x21):                        # XCH A,@R0/@R1
                a = self.r(op & 1)
                self.a, self.ram[a] = self.ram[a], self.a
            elif op == 0x23:                              # MOV A,#n
                self.a = self._imm()
                cyc = 2
            elif op == 0x25:                              # EN TCNTI
                self.en_tcnti = 1
            elif op == 0x27:                             # CLR A
                self.a = 0
            else:                                         # 28-2F XCH A,Rr
                v = self.r(r)
                self.set_r(r, self.a)
                self.a = v
        elif hi == 0x3:
            if op in (0x30, 0x31):                        # XCHD A,@R0/@R1
                a = self.r(op & 1)
                lo4, hi4 = self.ram[a] & 0x0F, self.a & 0x0F
                self.ram[a] = (self.ram[a] & 0xF0) | hi4
                self.a = (self.a & 0xF0) | lo4
            elif op == 0x35:                              # DIS TCNTI
                self.en_tcnti = 0
            elif op == 0x37:                              # CPL A
                self.a ^= 0xFF
            elif op == 0x39:                              # OUTL P1,A
                self._port_write(1, self.a)
                cyc = 2
            elif op == 0x3A:                              # OUTL P2,A
                self._port_write(2, self.a)
                cyc = 2
            elif op in (0x34, 0x3B, 0x3C, 0x3D, 0x3E, 0x3F, 0x33, 0x38):
                raise ValueError('unimplemented 0x%02X' % op)
        elif hi == 0x4:
            if op in (0x40, 0x41):                        # ORL A,@R0/@R1
                self.a |= self.ram[self.r(op & 1)]
            elif op == 0x42:                              # MOV A,T
                self.a = self.t
            elif op == 0x43:                              # ORL A,#n
                self.a |= self._imm()
                cyc = 2
            elif op == 0x45:                              # STRT CNT
                self.timer_mode = 2
                self.timer_prescale = 0
                self._t1_last = self.t1_level() & 1      # [C: MAME]
            elif op == 0x47:                              # SWAP A
                self.a = (self.a >> 4) | (self.a << 4) & 0xFF
            elif lo >= 8:                                 # ORL A,Rr
                self.a |= self.r(r)
        elif hi == 0x5:
            if op in (0x50, 0x51):                        # ANL A,@R0/@R1
                self.a &= self.ram[self.r(op & 1)]
            elif op == 0x53:                              # ANL A,#n
                self.a &= self._imm()
                cyc = 2
            elif op == 0x55:                              # STRT T
                self.timer_mode = 1
                self.timer_prescale = 0
            elif op == 0x57:                              # DA A
                self._da()
            elif lo >= 8:                                 # ANL A,Rr
                self.a &= self.r(r)
        elif hi == 0x6:
            if op in (0x60, 0x61):                        # ADD A,@R0/@R1
                self._add(self.ram[self.r(op & 1)])
            elif op == 0x62:                              # MOV T,A
                self.t = self.a
            elif op == 0x65:                              # STOP TCNT
                self.timer_mode = 0
            elif op == 0x67:                              # RRC A
                c = self.a & 1
                self.a = (self.a >> 1) | (self.cy << 7)
                self._psw_set(7, c)
            elif lo >= 8:                                 # ADD A,Rr
                self._add(self.r(r))
        elif hi == 0x7:
            if op in (0x70, 0x71):                        # ADDC A,@R0/@R1
                self._add(self.ram[self.r(op & 1)], self.cy)
            elif op == 0x75:                              # ENT0 CLK (unused)
                pass
            elif op == 0x77:                              # RR A
                self.a = (self.a >> 1) | (self.a << 7) & 0xFF
            elif lo >= 8:                                 # ADDC A,Rr
                self._add(self.r(r), self.cy)
        elif hi == 0x8:
            if op in (0x80, 0x81):                        # MOVX A,@R0/@R1
                self.a = self.bus_in() & 0xFF
                cyc = 2
            elif op == 0x83:                              # RET
                h, l = self._pop()
                self.pc = ((h & 0x07) << 8) | l
                cyc = 2
            elif op == 0x85:                              # CLR F0
                self._psw_set(5, 0)
            elif op == 0x88:                              # ORL BUS,#n
                self.bus |= self._imm()
                self.bus_out(self.bus)
                cyc = 2
            elif op in (0x89, 0x8A):                      # ORL P1/P2,#n
                p = 1 if op == 0x89 else 2
                self._port_write(p, (self.p1 if p == 1 else self.p2) | self._imm())
                cyc = 2
        elif hi == 0x9:
            if op in (0x90, 0x91):                        # MOVX @R0/@R1,A
                self.bus_out(self.a)
                cyc = 2
            elif op == 0x93:                              # RETR
                h, l = self._pop()
                self.pc = ((h & 0x07) << 8) | l
                self.psw = (self.psw & 0x0F) | (h & 0xF0)
                self.in_isr = 0
                cyc = 2
            elif op == 0x95:                              # CPL F0
                self._psw_set(5, 0 if self.f0 else 1)
            elif op == 0x97:                              # CLR C
                self._psw_set(7, 0)
            elif op == 0x98:                              # ANL BUS,#n
                self.bus &= self._imm()
                self.bus_out(self.bus)
                cyc = 2
            elif op in (0x99, 0x9A):                      # ANL P1/P2,#n
                p = 1 if op == 0x99 else 2
                self._port_write(p, (self.p1 if p == 1 else self.p2) & self._imm())
                cyc = 2
        elif hi == 0xA:
            if op in (0xA0, 0xA1):                        # MOV @R0/@R1,A
                self.ram[self.r(op & 1)] = self.a
            elif op == 0xA3:                              # MOVP A,@A
                self.a = self.rom[(self.pc & 0x700) | self.a]
                cyc = 2
            elif op == 0xA5:                              # CLR F1
                self.f1 = 0
            elif op == 0xA7:                              # CPL C
                self._psw_set(7, 0 if self.cy else 1)
            elif lo >= 8:                                 # MOV Rr,A
                self.set_r(r, self.a)
        elif hi == 0xB:
            if op in (0xB0, 0xB1):                        # MOV @R0/@R1,#n
                self.ram[self.r(op & 1)] = self._imm()
                cyc = 2
            elif op == 0xB3:                              # JMPP @A
                self.pc = (self.pc & 0x300) | self.rom[(self.pc & 0x700) | self.a]
                cyc = 2
            elif op == 0xB5:                              # CPL F1
                self.f1 ^= 1
            elif lo >= 8:                                 # MOV Rr,#n
                self.set_r(r, self._imm())
                cyc = 2
        elif hi == 0xC:
            if op == 0xC5:                                # SEL RB0
                self._psw_set(4, 0)
            elif op == 0xC7:                              # MOV A,PSW
                # [C: MAME] bit 3 always reads 1; F1 is a separate flag
                # and is NOT returned here.
                self.a = (self.psw | 0x08) & 0xFF
            elif lo >= 8:                                 # DEC Rr
                self.set_r(r, self.r(r) - 1)
        elif hi == 0xD:
            if op in (0xD0, 0xD1):                        # XRL A,@R0/@R1
                self.a ^= self.ram[self.r(op & 1)]
            elif op == 0xD3:                              # XRL A,#n
                self.a ^= self._imm()
                cyc = 2
            elif op == 0xD5:                              # SEL RB1
                self._psw_set(4, 1)
            elif op == 0xD7:                              # MOV PSW,A
                # [C: MAME mcs48.cpp mov_psw_a] A7-4 -> flags, A2-0 -> SP;
                # bit 3 is forced 0 internally (it reads as 1 via MOV A,PSW)
                # and F1 is untouched. The old code zeroed SP and loaded
                # F1 from A3, corrupting both on firmware RETR paths.
                self.psw = self.a & ~0x08
            elif lo >= 8:                                 # XRL A,Rr
                self.a ^= self.r(r)
        elif hi == 0xE:
            if op == 0xE3:                                # MOVP3 A,@A
                self.a = self.rom[0x300 | self.a]
                cyc = 2
            elif op == 0xE5:                              # SEL MB0 (no-op, 2K)
                pass
            elif op == 0xE7:                              # RL A
                self.a = ((self.a << 1) | (self.a >> 7)) & 0xFF
            elif lo >= 8:                                 # DJNZ Rr
                a8 = self._imm()
                self.set_r(r, self.r(r) - 1)
                cyc = 2
                if self.r(r) != 0:
                    self.pc = (self.pc & 0x700) | a8
        elif hi == 0xF:
            if op in (0xF0, 0xF1):                        # MOV A,@R0/@R1
                self.a = self.ram[self.r(op & 1)]
            elif op == 0xF5:                              # SEL MB1 (no-op, 2K)
                pass
            elif op == 0xF7:                              # RLC A
                c = self.a >> 7
                self.a = ((self.a << 1) & 0xFF) | self.cy
                self._psw_set(7, c)
            elif lo >= 8:                                 # MOV A,Rr
                self.a = self.r(r)

        # -- conditional jumps (2-byte, page-local) ----------------------
        if op in (0x12, 0x32, 0x52, 0x72, 0x92, 0xB2, 0xD2, 0xF2,
                  0x16, 0x26, 0x36, 0x46, 0x56, 0x76, 0x86,
                  0x96, 0xB6, 0xC6, 0xE6, 0xF6):
            a8 = self._imm()
            cyc = 2
            bit = (op >> 5) & 7
            cond = False
            if op in (0x12, 0x32, 0x52, 0x72, 0x92, 0xB2, 0xD2, 0xF2):
                cond = (self.a >> bit) & 1                # JBb
            elif op == 0x16:                              # JTF
                cond = self.tf
                self.tf = 0
            elif op == 0x26:
                cond = False                              # JNT0 (T0 not wired)
            elif op == 0x36:
                cond = False                              # JT0
            elif op == 0x46:
                cond = False                              # JNT1 (T1 not tested)
            elif op == 0x56:
                cond = False                              # JT1
            elif op == 0x76:                              # JF1
                cond = bool(self.f1)
            elif op == 0x86:                              # JNI
                cond = self.int_pending != 0 or self.int_level() == 0
            elif op == 0x96:                              # JNZ
                cond = self.a != 0
            elif op == 0xB6:                              # JF0
                cond = bool(self.f0)
            elif op == 0xC6:                              # JZ
                cond = self.a == 0
            elif op == 0xE6:                              # JNC
                cond = not self.cy
            elif op == 0xF6:                              # JC
                cond = bool(self.cy)
            if cond:
                self.pc = (self.pc & 0x700) | a8

        self.cycles += cyc
        self._tick_timer(cyc)        # actual instruction length, not 1
        return cyc

    def run(self, n):
        for _ in range(n):
            self.step()


if __name__ == '__main__':  # pragma: no cover
    print('MCS-48 core; import from ql.ipc', file=sys.stderr)
