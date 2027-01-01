# Copyright (c) 2026 Andrew Christison. MIT licence, see LICENSE.
"""IPC 8049: keyboard, sound and serial-link functional model. [C]

Bit-granular 2-wire link protocol, per Minerva m/inc/ipcmd + m/ip/int.asm
(ip_adcmd/ip_cmd/ip_rdwr) and sQLux ipc.c (ZX8302 side):

  * The 68008 sends ONE bit per write to pc_ipcwr ($18003): the byte is
    %11x0 with the data bit in bit 1. Data is sent MSB first.
  * After each write, bit 6 of pc_ipcrd ($18020) reads busy; it clears
    when the IPC has consumed the bit. Bit 7 then holds the IPC's answer
    bit (the COMDATA line is a wired AND: while the ROM sends command or
    parameter bits the line reads 1).
  * Command grammar (4-bit command nibble, then params/answers):
      0  reset IPC software
      1  status      -> answer byte (b0 keyboard interrupt/buffer pending,
                        b1 sound, b2 SCA/shift state changed, b3 debounced
                        key held, b4/5 serial 1/2 data, b6 P2.6 high) [C]
      2-5 serial port open/close  -> no answer
      6-7 serial receive          -> answer byte 0x00 (no data queued)
      8  read keyboard -> nibble (b3: repeat-key flag, bits 2-0: count)
                        then per keydef: nibble 3210 = lsca
                        (lost, shift, ctrl, alt) + byte = key number
                        (bits 5-3 keyrow row, bits 2-0 bit within row)
      9  keyrow      -> 4-bit param n (drives P1 bit n, i.e. KEYROW row
                        7-n), answer byte = raw P0 pattern [C]
      10 sound on    -> 64 parameter bits
      11 sound off
      12 IPCSET      -> 4-bit parameter, no answer
      13 baud        -> 4-bit param
      14 random      -> 16-bit random answer
      15 test        -> 8-bit param, answers the same byte back

Keyboard key numbers follow the Minerva keytab (m/tb/kbd.asm): the ROM
encodes (key number, shift/ctrl/alt) into QDOS key codes itself, so this
model only supplies raw matrix positions. KEYROW is the physical matrix
from that table: keytab's dc.b lines are listed top-down with comments
"1 2 4 8 16 32 64 128" per line, so key number N = (7-line)*8+bit;
row 0 (keytab line 7) carries SHIFT/CTRL/ALT at key numbers 0-2 and
row 7 (line 0) carries F4/F1/5/F2/F3/F5/4/7 [C].

Timing: bits are instantaneous (no bit-clock delays) [S]; the ROM polls
the keyboard once per frame interrupt, so key delivery is frame-granular.
"""

from ql.sys.serial import SerialEndpoint
from ql.audio.mixer import BuzzerMixer

# Physical matrix from Minerva keytab [C]. KEYROW[row] = 8 names, bit order
# 0..7 = key number bits 2..0 within the row selected by key number bits
# 5-3. Row 0 is keytab line 7 (key numbers 0-7); row 7 its line 0.
KEYROW = [
    ['SHIFT', 'CTRL', 'ALT', 'X', 'V', 'SLASH', 'N', 'COMMA'],
    ['8', '2', '6', 'Q', 'E', '0', 'T', 'U'],
    ['9', 'W', 'I', 'TAB', 'R', 'MINUS', 'Y', 'O'],
    ['L', '3', 'H', '1', 'A', 'P', 'D', 'J'],
    ['[', 'CAPS', 'K', 'S', 'F', 'EQUAL', 'G', 'SEMICOLON'],
    [']', 'Z', 'DOT', 'C', 'B', 'GRAVE', 'M', 'QUOTE'],
    ['ENTER', 'LEFT', 'DOWN', 'ESC', 'RIGHT', 'BACKSLASH', 'SPACE', 'UP'],
    ['F4', 'F1', '5', 'F2', 'F3', 'F5', '4', '7'],
]

# name -> (row, bit) i.e. key number = row*8 + bit [C]
KEYPOS = {name: (row, bit)
          for row, keys in enumerate(KEYROW)
          for bit, name in enumerate(keys)}

MODIFIERS = ('SHIFT', 'CTRL', 'ALT')

# IPC command nibbles [C: Minerva m/inc/ipcmd]
CMD_RESET = 0
CMD_STATUS = 1
CMD_SER1_OPEN = 2
CMD_SER1_CLOSE = 3
CMD_SER2_OPEN = 4
CMD_SER2_CLOSE = 5
CMD_SER1_RECV = 6
CMD_SER2_RECV = 7
CMD_RDKB = 8
CMD_KBDR = 9
CMD_SOUND_ON = 10
CMD_SOUND_OFF = 11
CMD_IPCSET = 12
CMD_BAUD = 13
CMD_RANDOM = 14
CMD_TEST = 15

MAX_KEYDEFS = 7                       # keydef buffer depth [C: count is 3 bits]

# 16-bit LCG for the random command (the real 8049 uses its timer/
# ripple-counter; any changing value satisfies the ROM's use) [S]
_LCG_MULT = 0x43FD
_LCG_INC = 0x3039


class IPC8049:
    """Functional 8049: bit-granular link protocol + keyboard + speaker."""

    FPS = 50                                 # QL frame rate [C]

    def __init__(self, zx8302=None, repeat_delay=0.5, repeat_period=0.05,
                 serial1=None, serial2=None, mixer=None):
        self.zx8302 = zx8302
        # Autorepeat: the 8049 latches a held-key flag after 4 stable
        # scans [C: $562-$5BD]; QDOS owns the repeat timing (normally
        # SV.ARDEL=30, SV.ARFRO=4 ticks [C]). This functional model
        # re-emits keydefs with these constructor-time knobs, default
        # 0.5 s delay / 0.05 s period, as a host convenience [S].
        self.repeat_delay = repeat_delay
        self.repeat_period = repeat_period
        # link state, as seen through $18020
        self.busy = 0                 # bit 6: set while a bit is consumed
        self.bit_count = 0            # bits consumed (test/bit-clock hook)
        self.comdata = 1              # bit 7: answer line (idle high)
        # protocol parser
        self._state = 'cmd'           # 'cmd' | 'param' | 'answer'
        self._cmd_bits = []
        self._param_bits = []
        self._param_need = 0
        self._param_kind = None
        self._answer = []             # pending answer bits, MSB first
        # keyboard
        self.matrix = [0] * 8         # row -> bit mask of keys held
        self.keydefs = []              # pending (key number, sca) events
        self._lost = False             # keydefs dropped (overflow flag)
        self._last_code = None         # key number of last queued keydef
        self._mods = 0                 # shift<<2 | ctrl<<1 | alt
        self._sca_changed = False      # IPCSTAT b2, SCA state changed [C]
        self._repeat_pending = False   # IPCSTAT b3, debounced key held [C]
        # sound: command latch + host-side square-wave renderer [C/S]
        self.sound_on = False
        self.sound = mixer or BuzzerMixer()
        # autorepeat: key name -> frames held
        self._held = {}
        # serial / misc
        self.serial1 = serial1 or SerialEndpoint()
        self.serial2 = serial2 or SerialEndpoint()
        self.ser1_open = False
        self.ser2_open = False
        self.baud_code = 0
        self._rand = 0x2545            # 8049 random seed [S]
        self._rand_initialized = False

    # ---------------------------------------------------- link protocol
    def link_write(self, val):
        """Write to $18003: one data bit (bit 1 of the container).

        A write with bit 0 SET is NOT a data bit: the pattern is
        %000011x0, and the 8049 waits for COMDATA (bit 1) to go LOW
        before clocking a bit in, so writes like the boot-time $01
        init are ignored by the link receiver [C: 8049 code at $043/
        $74F; MAME ipc_command_w]."""
        if val & 1:
            return
        bit = (val >> 1) & 1
        self.busy = 2
        self.bit_count += 1
        if self._state == 'answer' and self._answer:
            self.comdata = self._answer.pop(0)
            if not self._answer:
                self._state = 'cmd'
        elif self._state == 'answer':
            # the ROM read more bits than the grammar provides
            self.comdata = 1
            self._state = 'cmd'
        elif self._state == 'cmd':
            self.comdata = 1
            self._cmd_bits.append(bit)
            if len(self._cmd_bits) >= 4:
                nib = 0
                for b in self._cmd_bits:
                    nib = (nib << 1) | b
                self._cmd_bits = []
                self._dispatch(nib)
        else:                                # 'param'
            self.comdata = 1
            self._param_bits.append(bit)
            if len(self._param_bits) >= self._param_need:
                bits, self._param_bits = self._param_bits, []
                self._param_done(bits)
        self.busy = 0                        # instantaneous [S]

    def _push_answer(self, value, nbits):
        """Queue an n-bit answer value, MSB first."""
        for i in range(nbits - 1, -1, -1):
            self._answer.append((value >> i) & 1)
        self._state = 'answer'

    def _push_answer_bytes(self, *values):
        for value in values:
            self._push_answer(value & 0xFF, 8)

    def _serial_recv(self, endpoint):
        # [C: firmware $289-$2C1] count byte = -SERxNUM (6-bit two's
        # complement), then that many buffered bytes, MSB-first per byte.
        count = min(len(endpoint.rx), 0x3F)
        data = [endpoint.read() for _ in range(count)]
        self._push_answer_bytes((-count) & 0x3F, *data)

    def _dispatch(self, nib):
        if nib == CMD_RESET:
            # [C: IPCinit $009-$041] clears IPC RAM ($20-$7F): keyboard
            # buffer, sound, baud and serial state; it stops the timers
            # but does NOT change the physical key matrix (held keys stay
            # down and their autorepeat counters restart).
            self.keydefs = []
            self._lost = False
            self._last_code = None
            self._sca_changed = False
            self._repeat_pending = False
            for name in self._held:
                self._held[name] = 0       # restart repeat delay
            self.sound_on = False
            self.sound.stop()
            self.serial1.reset()
            self.serial2.reset()
            self.ser1_open = False
            self.ser2_open = False
            self.baud_code = 3             # 9600 baud [C: IPCinit]
            self._rand = 0
            self._rand_initialized = False
            self._state = 'cmd'
        elif nib == CMD_STATUS:
            self._push_answer(self.status_byte(), 8)
        elif nib == CMD_SER1_OPEN:
            self.serial1.reset()
            self.ser1_open = True
            self._state = 'cmd'              # no answer [C]
        elif nib == CMD_SER2_OPEN:
            self.serial2.reset()
            self.ser2_open = True
            self._state = 'cmd'
        elif nib == CMD_SER1_CLOSE:
            self.serial1.rx.clear()
            self.ser1_open = False
            self._state = 'cmd'
        elif nib == CMD_SER2_CLOSE:
            self.serial2.rx.clear()
            self.ser2_open = False
            self._state = 'cmd'
        elif nib == CMD_SER1_RECV:
            self._serial_recv(self.serial1)
        elif nib == CMD_SER2_RECV:
            self._serial_recv(self.serial2)
        elif nib == CMD_RDKB:
            self._push_keyboard_answer()
        elif nib == CMD_KBDR:
            self._state = 'param'
            self._param_need = 4
            self._param_kind = 'kbdr'
        elif nib == CMD_SOUND_ON:
            self._state = 'param'
            self._param_need = 64
            self._param_kind = 'sound'
        elif nib == CMD_SOUND_OFF:
            self.sound_on = False
            self.sound.stop()
            self._state = 'cmd'
        elif nib == CMD_IPCSET:
            self._state = 'param'
            self._param_need = 4
            self._param_kind = 'ipcset'
        elif nib == CMD_BAUD:
            self._state = 'param'
            self._param_need = 4
            self._param_kind = 'baud'
        elif nib == CMD_RANDOM:
            # first use latches the seed, then a 16-bit LCG answer [S]
            if not self._rand_initialized:
                self._rand = 0x2545
                self._rand_initialized = True
            else:
                self._rand = (self._rand * _LCG_MULT + _LCG_INC) & 0xFFFF
            self._push_answer(self._rand, 16)
        elif nib == CMD_TEST:
            self._state = 'param'
            self._param_need = 8
            self._param_kind = 'test'
        else:
            self._state = 'cmd'              # unknown: ignore [S]

    def _param_done(self, bits):
        kind = self._param_kind
        self._param_kind = None
        val = 0
        for b in bits:
            val = (val << 1) | b
        if kind == 'kbdr':
            # [C: firmware $276-$285] the row nibble n drives P1 bit n
            # (A = 1<<n). Auto-scan drives P1 bit 7 first for the modifier
            # row, so the internal key-number matrix row is 7 - n. The old
            # code indexed matrix[n] and reported the wrong physical row.
            self._push_answer(self.matrix[7 - (val & 7)], 8)
        elif kind == 'sound':
            # [C: firmware $300-$31D] eight bytes land at RAM $3A-$41;
            # the command latch is set immediately, the waveform runs for
            # the decoded duration [S: timer tick model].
            self.sound.program(bytes((val >> shift) & 0xFF
                                     for shift in range(56, -1, -8)))
            self.sound_on = True
            self._state = 'cmd'
        elif kind == 'ipcset':
            self._state = 'cmd'              # 4-bit IPCSET param: no answer
        elif kind == 'baud':
            self.baud_code = val & 7
            self._state = 'cmd'
        elif kind == 'test':
            self._push_answer(val & 0xFF, 8)
        else:
            self._state = 'cmd'

    # ------------------------------------------------------- status/kbd
    def any_key_held(self):
        return any(self.matrix)

    def status_byte(self):
        # [C: firmware IPCOM 1 $228-$249, $510-$544; Minerva ipcmd] b0
        # is the keyboard interrupt (buffer data, forced high when b3
        # is set), b1 sound, b2 a change of the SCA/shift state, b3
        # the debounced held-key flag. None is a raw "any key held" bit.
        b = 0x40                            # P2.6 latched HIGH at IPC init
        if self.keydefs or self._repeat_pending:
            b |= 0x01                       # keyboard interrupt pending
        if self.sound_on:
            b |= 0x02                       # ipc..so
        if self._sca_changed:
            b |= 0x04                       # SCA/shift state changed
        if self._repeat_pending:
            b |= 0x08                       # debounced key held
        if self.ser1_open and self.serial1.rx_pending:
            b |= 0x10                       # SER1 data available [C]
        if self.ser2_open and self.serial2.rx_pending:
            b |= 0x20                       # SER2 data available [C]
        return b

    def _push_keyboard_answer(self):
        # [C: firmware $24D-$25B] the first nibble is
        # (nr_of_keys & 7) | (repeat_key << 3) -- NOT a "key held" bit.
        count = min(len(self.keydefs), MAX_KEYDEFS)
        nib = (1 if self._repeat_pending else 0) << 3 | count
        stream = [(nib >> 3) & 1, (nib >> 2) & 1, (nib >> 1) & 1, nib & 1]
        lost = self._lost
        self._lost = False
        for i in range(count):
            code, sca = self.keydefs[i]
            # the lost flag is reported on the last keydef only [C: ipcmd]
            n = (sca & 0x0F) | (0x08 if (lost and i == count - 1) else 0)
            stream += [(n >> 3) & 1, (n >> 2) & 1, (n >> 1) & 1, n & 1]
            stream += [(code >> i2) & 1 for i2 in range(7, -1, -1)]
        # any keydefs beyond the 7-keydef batch stay queued for the next
        # poll (the real IPC drops them, but the ROM re-polls anyway) [S]
        self.keydefs = self.keydefs[count:]
        self._answer = stream
        self._state = 'answer'

    # -------------------------------------------------------- keyboard
    def _queue_keydef(self, name):
        """Queue a keydef for a non-modifier key with current mods.
        Repeated keydefs reuse the matrix state (the key is already
        down) — the 8049 just reports it again [S]."""
        row, bit = KEYPOS[name]
        code = (row << 3) | bit
        self._last_code = code
        if len(self.keydefs) >= MAX_KEYDEFS:
            # [C: firmware $590-$5B5] a full buffer drops the NEW key
            # and sets OVF on the last stored SCA byte; it does not
            # evict the oldest entry.
            self._lost = True
            return
        self.keydefs.append((code, self._mods))

    def press(self, name):
        pos = KEYPOS.get(name)
        if pos is None:
            return
        row, bit = pos
        self.matrix[row] |= 1 << bit
        if name in MODIFIERS:
            if name == 'SHIFT':
                self._mods |= 0x04
            elif name == 'CTRL':
                self._mods |= 0x02
            else:
                self._mods |= 0x01
            self._sca_changed = True         # new SCA code [C: $510]
            return
        self._repeat_pending = False         # new key clears repeat flag [C]
        self._queue_keydef(name)
        self._held[name] = 0

    def release(self, name):
        pos = KEYPOS.get(name)
        if pos is None:
            return
        row, bit = pos
        self.matrix[row] &= ~(1 << bit)
        self._held.pop(name, None)
        self._repeat_pending = False         # key released: no held flag
        if name in MODIFIERS:
            if name == 'SHIFT':
                self._mods &= ~0x04
            elif name == 'CTRL':
                self._mods &= ~0x02
            else:
                self._mods &= ~0x01
            self._sca_changed = True         # new SCA code [C: $510]

    def advance(self, frames=1):
        """Per-frame autorepeat tick. Called by QLMachine.run_frame
        once per 50 Hz frame. After repeat_delay, a held non-modifier
        key is re-queued every repeat_period seconds with the CURRENT
        modifier state (the sca nibble is sampled at repeat time [S])."""
        # [C: firmware $562-$5BD] after four stable scans the IPC latches
        # its held-key flag (b3); it stays set until a new SCA/key is seen
        # and is re-armed each scan. QDOS owns the actual repeat rate, but
        # this functional model also re-emits keydefs for simple hosts [S].
        self._repeat_pending = False
        if not self._held:
            self._sca_changed = False         # no keys: IPCSTAT b2 clears [C]
            return
        delay = max(1, round(self.repeat_delay * self.FPS))
        period = max(1, round(self.repeat_period * self.FPS))
        for name in list(self._held):
            self._held[name] += frames
            t = self._held[name]
            if t >= delay:
                self._repeat_pending = True
                if (t - delay) % period == 0:
                    self._queue_keydef(name)

    def is_down(self, name):
        pos = KEYPOS.get(name)
        return pos is not None and bool(self.matrix[pos[0]] >> pos[1] & 1)

    # kept for the (unused) lost-keys flag: reported in the next keydef [C]
    def _current_lost(self):
        lost = self._lost
        self._lost = False
        return lost
