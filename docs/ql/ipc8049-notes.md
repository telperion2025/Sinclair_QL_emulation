# IPC8049 notes (keyboard second processor)

Primary source: `ipc8049.zip` (JV 970715), Laurence Reeves' commented disassembly
of the QL's 8049 IPC firmware, obtained via the archive.org mirror of the
Sinclair QL Homepage (`docs/disassem/ipc8049.zip`, md5 889dc690e13e806dee4aabe6b5cefbe0).
The listing embeds the raw bytes, so the 2 KB 8049 firmware image can be
reconstructed exactly from the text (`ql/tools/ipcrom_extract.py`).

All facts below are [C] = confirmed against the disassembly source.

## Hardware wiring [C]

- 8049 runs at 11 MHz (XTAL); internal cycle = XTAL/15.
- **P2.7 = COMDATA**: the single bidirectional command/data line shared with
  the ZX8302 (open-collector style: 8049 drives it with ORL/ANL P2).
- **P2.2 = IPL0-2**, P2.3 = IPL1 (interrupt lines driven by IPC for
  keyboard-interrupt wakeup? P2.2 low = "int 5" per the ctrl-alt-7 reset path).
- **P2.1 = speaker** (bit low = sound on; init leaves it low = speaker active,
  update via `#22,b4` inverted at $3E4).
- P2.4 = CTSout, P2.5 = DTRout, P2.6 = "not connected; MDV writeprot never
  asserted" (IPCOM 1 folds P2.6 into the status byte).
- **P1 = keyboard row drive** (one bit high at a time, active high),
  **P0 = keyboard column read** (bit set = key pressed).
  `MOVX @R0,A` / `MOVX A,@R0` (the 8049's pseudo-bus, R0=bank) are used purely
  as handshake strobes (RDN/WRN pulses), no external memory.

## 2-wire IPC link protocol [C]

- **ZX8302 -> 8049 command nibble** (`$74F`): 8049 spins until COMDATA goes
  LOW (start), then reads P2 four times, one RLC per read, MSB-first into a
  nibble. Command = 4 bits, dispatched via `JMPP @A` on the table at $20C.
- **8049 -> ZX8302 nibble** (`$762`): spins until COMDATA goes HIGH, then
  drives COMDATA with 4 bits MSB-first, pulsing the WRN strobe per bit.
- Byte to ZX8302 (`$784`) = two nibble sends, high nibble first (the RL-by-4
  inside `$762` leaves the swapped nibble in A for the second call).
- "send A.lsb" (`$789`) = SWAP then one nibble send (low nibble only).
- Byte from ZX8302 (`$77C`) = two command-nibble reads, high nibble first.

## IPCOM command table (4-bit commands) [C]

| cmd | handler | meaning |
|-----|---------|---------|
| 0 | $009 | init IPC (full reset of IPC state) |
| 1 | $228 | get interrupt status byte (sent back) |
| 2/3 | $117 | open SER1 / SER2 |
| 4/5 | $127 | close SER1 / SER2 |
| 6/7 | $289 | SER1/SER2 receive (buffer count + bytes back) |
| 8 | $24D | read keyboard buffer |
| 9 | $276 | keyrow (scan one row, return 8-bit pattern) |
| A | $300 | set sound (reads 8 parameter bytes) |
| B | $31F | kill sound |
| C | $2C3? | set P2.3 |
| D | $2D9? | set serial baudrate |
| E | $2EE? | get random number |
| F | $2F4? | test |

## IPCOM 1: status byte [C]

`P2.6 | IPCSTAT(#20) & 0xCF` (clears ser1/2-open bits from the copy), plus:
- bit 0 = keyboard interrupt: IPCSTAT b0 (buffer data) OR b3 (held key)
- bit 1 = IPCSTAT b1, sound still being generated
- bit 2 = IPCSTAT b2, SCA (SHIFT/CTRL/ALT) state changed while scanning
- bit 3 = IPCSTAT b3, debounced/held/repeating key flag
- bit 4 set if SER1 data available, bit 5 if SER2 data available
- bit 6 = raw P2.6 (not connected on a stock QL; normally high)
Sent back as a byte. Minerva `M/inc/ipcmd` documents these same bits.

## IPCOM 8: read keyboard [C]

First byte: `(nr_of_keys & 7) | (repeat_key << 3)`; if count > 0, then per key
a pair of bytes:
- **SCA byte**: b3 = buffer overflow, b2 = SHIFT, b1 = CTRL, b0 = ALT
- **KEY byte**: raw matrix code 0-63 (see matrix below)
After reading, the keyboard-interrupt status bit is cleared and the buffer
pointer resets to $2C. Overflow (7th key) sets the OVF bit ($38).

## Keyboard matrix (8049 side) [C]

- Auto-scan (`$500`) drives P1 with $80 first, then RR A: $40, $20, $10, $08,
  $04, $02, $01 (8 rows, 8 passes).
- **The P1 bit-7 row ($80) is the modifier row**: P0 bit0 = SHIFT, bit1 =
  CTRL, bit2 = ALT (SCA code = SH<<2|CTRL<<1|ALT per the MOVP table at $5C0);
  its P0 bits 3-7 are treated as normal keys (mask $F8 at $521).
- Key code at $5D3-$5F8: `row_index * 8 + column` where row_index = 0 for
  P1 bit 7 (counting down R2 from 8: `(~(R2-1)) & 7`), column = P0 bit
  position (bit7 = 7 ... bit0 = 0; found by JB7 + RL A from bit 7, R4-1).
- Buffer stores (SCA, KEY) pairs at $2C-$39 (7 pairs max).
- Repeat: a key held for 5 scan passes gets the repeat-key flag set
  (keyboard-interrupt bit in status); key-press timing feeds the RANDOM
  generator ($27 KBDSEED -> $25/$26).
- IPCOM 9 keyrow: argument row nibble n (masked with 7) -> drives P1 bit n
  (`A = 1 << n`, loop count n+1); returns the raw P0 pattern byte. The
  modifier row is P1 bit 7 (KEYROW row 7), so the emulator's key-number
  matrix row is `7 - n` [C: firmware $276-$285].
- **Ctrl-Alt-7 magic**: SCA==3 and key==$3F (col 7 of the last row) pulls
  P2.2 low ("int 5"), disables interrupts, and JMPs to IPCinit (a soft
  reset used by Minerva for NMI/reset handling).

## Other [C]

- IPCOM A (sound) reads 8 parameter bytes ($3A-$41) and starts the pitch
  generator; speaker = P2.1 low-active, toggled from the timer ISR
  (STRC CNT with T=$FC: T1 counts 4 H->L transitions at the baud rate).
- IPCOM E returns RANDOM ($25/$26), a 16-bit LCG seeded by scan timing:
  `#26 = hi(mul8(#26, $8D) + #25 + $8B)`.
- RTC-set is NOT an 8049 function: the QL clock lives in the ZX8302; the
  8049 only handles the serial baud-rate timer. (The boot "RTC handshake"
  hypothesis from earlier sessions: the ZX8302 sends IPCOM 0/D/E during
  init; watch what Minerva actually sends.)
- 8049 RAM map (for the emulator): $20 IPCSTAT, $21.., $22 IOSTAT,
  $23-$24 BAUDRATE, $25/$26 RANDOM, $27 KBDSEED, $28 current SCA,
  $29 current KEY, $2A repeat counter, $2B keybuf write ptr, $2C-$39 keybuf,
  $3A-$41 sound params, $4B-$6A serial buffer pointers.

## Emulator decision [C]

Functional IPC (O1) cannot reproduce the auto-scan + IPCOM 8/9 protocol
faithfully without reimplementing most of this listing anyway, and the
listing gives us the exact firmware bytes. Decision: build a full MCS-48
core (O2) and run the genuine 8049 firmware. `ql/ipc/mcs48.py`.
