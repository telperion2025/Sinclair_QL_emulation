# QL Reference Data (S0 pass)

Facts gathered from primary sources (MAME `ql.cpp` / `zx8302.cpp`, the
Sinclair QL Service Manual at sinclairql.net, and the ST-NEWS 68000 opcode
tables). Confidence marks: **[C]** confirmed against source, **[S]** strongly
believed / functional approximation, **[TBD]** needs user input or a
conformance test. House rule: never guess past a TBD.

## Memory map [C]

| Region | Range | Notes |
|---|---|---|
| QDOS ROM | 0x00000-0x0BFFF | 16KB, mirrored 3x |
| Cartridge | 0x0C000-0x0FFFF | open bus when empty |
| ROM mirror | 0x10000-0x17BFF | |
| ZX8302 I/O | 0x18000-0x1BFFF | registers 0x18000-0x18063, mirrored |
| ROM mirror | 0x1C000-0x1FFFF | |
| RAM | 0x20000-0x3FFFF | 128KB; screen at 0x20000 or 0x28000 |

## ZX8302 registers [C]

| Address | Read | Write |
|---|---|---|
| 0x18000-0x18003 | RTC, 32-bit big-endian seconds (epoch 1979) | 0x18000/01 RTC set (see below) [C: Minerva m/inc/pc] |
| 0x18002 | | transmit control: baud = 19200 >> (v&7), bits 3-4 select SER1/SER2/MDV/NET |
| 0x18003 | | IPC command: bit0 start, bit1 data, bit2 stop |
| 0x18020 | status | microdrive control |
| 0x18021 | interrupt status | interrupt acknowledge |
| 0x18022 | microdrive track 1 data | transmit data |
| 0x18023 | microdrive track 2 data (read clears RX-full) | |
| 0x18063 | | ZX8301 display control |

Status register bits [C]: b0 net, b1 TX full, b2 RX full, b3 MDV GAP,
b4 SER1 DTR, b5 SER2 CTS, b6 IPC busy, b7 COMDATA.

Interrupt register [C]: read = masks (bits 7-5) | pending (bits 4-0);
write: bits 7-5 set masks, zero bits in 4-0 clear the matching pending flag.
Pending bits: b0 EXTERNAL, b1 GAP, b2 INTERFACE, b3 TRANSMIT, b4 FRAME.
Masks: 0x20 TRANSMIT, 0x40 FRAME, 0x80 EXTERNAL.

Interrupts go to the 68008 at level 2, autovector 26. [S] GAP level.

### RTC set handshake [C: Minerva m/inc/pc]

MAME's `zx8302_device::rtc_w` is an unimplemented TODO, so Minerva's own
`m/inc/pc` header is the ground truth:

- Writing **anything** to `pc_clock` ($18000) resets the running counter to
  zero.
- A byte written to `pc_clock+1` ($18001) increments selected bytes of the
  current time: a zero in **bit 4** increments the MSB (read back from
  $18000); zeros in bits 3, 2, 1 increment the bytes of lesser
  significance. Bits 7-5 and 0 are not significant.
- Carry law: *"As soon as the sign bit of a byte is set, the next more
  significant byte can no longer be incremented directly, only by
  propagation of carry."* Implemented as: a direct increment of byte n is
  ignored while byte n-1 has bit 7 set; overflow carry is plain binary
  (0xFF -> 0x00 + carry). The exact silicon carry chain past the sign-bit
  quirk stays [TBD] until a conformance ROM run exercises it (no QDOS or
  Minerva ROM code sets the clock; the famous QL limitation).
- Reads ($18000-$18003) compose the four bytes big-endian, unchanged.

## Timing [C/S]

- 68008 clock: 7.5 MHz. Video: 50 Hz. Frame budget: 150000 cycles.
- RTC: one second per 7.5M emulated clocks.
- Bus contention: exact stolen-slot ratio [S] (common lore ~50% while
  the display is active). Implemented as an optional, deterministic
  RAM-only wait-state model: `QLMachine(ram_contention=0.5)`. The
  default 0.0 keeps the original ROM-conformance timing calibration.
- IPC link clock: BAUDX4 (4x selected baud) [C]; opt-in bit-accurate
  mode at `QLMachine(bit_accurate=True)` clocks link bits at
  `7.5MHz / (4 * baud)` CPU cycles.
- MDV tape clock: two tracks shift one bit per 100 kHz tick, eight
  ticks per byte pair (80 us) [C: MAME microdrv.cpp]; the default
  pair-stepped model scales this for the CPU's bus-slot-only timing.

## ZX8301 display [C]

Control register 0x18063: bit 1 display off, bit 3 MODE 8, bit 7 base
0x28000 (else 0x20000). MODE 4: 512x256, 2bpp, 128 bytes/row. MODE 8:
256x256, 4bpp. Exact palette RGB values: [S].

## Keyboard [C]

8x8 matrix scanned by the 8049 IPC; row Y7 doubles SHIFT/CTRL/ALT.
Joystick shares rows Y0/Y1. QDOS key byte codes: [TBD] confirm from the
IPC ROM disassembly.

## 68008 opcode notes (from the ST-NEWS table) [C]

- Immediate ALU group (ORI/ANDI/SUBI/ADDI/EORI/CMPI) and shifts,
  ADDX/SUBX, bit-immediate: size field 00=B, 01=W, 10=L.
- ALU groups 8/B/C/D (OR/SUB/CMP/AND): 00=L, 01=B, 10=W.
- Shift register form: count bits 11-9 (0 means 8), bit 8 direction,
  bits 7-6 size, bit 5 immediate/register count, bits 4-3 family
  (00 arithmetic, 01 logical, 10 rotate-through-X, 11 rotate).
- Memory shifts: ss=11, family bits 8-6 of `(op>>8)&7` map
  0 ASR 1 ASL 2 LSR 3 LSL 4 ROXR 5 ROXL 6 ROR 7 ROL.
- SBCD 0x8100 dd/mm; ABCD 0xC100; EXG 0xC140 dd / 0xC148 aa / 0xC188 da;
  MOVEP group 0 with m==1; autovector = 24 + IPL level.
