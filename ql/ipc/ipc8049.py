"""IPC 8049: keyboard, sound and serial-link functional model. [C]

The real 8049 talks to the ZX8302 over a 2-wire bit protocol
(COMDATA / COMCTL, 5-bit frames: start, data, stop). This model implements
the protocol state machine at the bit level so QDOS's IPC driver behaviour
is exercised, but the 8049's internal ROM is modelled functionally, not
emulated. [S] bit timings are instantaneous (no bit-clock delays yet).

Keyboard matrix: 8 rows x 8 columns (MAME Y0-Y7). Row Y7 also carries
SHIFT/CTRL/ALT. The joystick shares rows Y0/Y1.
"""

# MAME ql.cpp keyboard rows Y0..Y7 [C]
MATRIX = [
    # Y0
    ['F1', 'F2', 'F3', 'F4', 'F5', 'ESC', 'LEFT', 'RIGHT'],
    # Y1
    ['ALT', 'DOWN', 'UP', '', '', 'SPACE', 'TAB', 'CTRL'],
    # Y2
    ['1', '2', '3', '4', '5', '6', '7', '8'],
    # Y3
    ['9', '0', 'MINUS', 'EQUAL', 'BACKSPACE', 'DELETE', '', ''],
    # Y4
    [',', '.', '/', 'SHIFT', 'CAPS', ';', "'", '\\'],
    # Y5
    ['N', 'M', 'COMMA', '.', '/', 'ENTER', 'LEFT', 'RIGHT'],
    # Y6
    ['Q', 'W', 'E', 'R', 'T', 'Y', 'U', 'I'],
    # Y7
    ['SHIFT', 'CTRL', 'ALT', 'X', 'V', '/', 'N', ','],
]
# NOTE: exact column assignment per row is [S]; codes below are placeholders
# pending the port-tables pass. Do not rely on the character labels yet.

KEY_BYTES = {
    'ESC': 0x00, 'F1': 0x01, 'F2': 0x02, 'F3': 0x03, 'F4': 0x04,
    'F5': 0x05, 'LEFT': 0x06, 'RIGHT': 0x07, 'DOWN': 0x08, 'UP': 0x09,
    'SPACE': 0x0A, 'TAB': 0x0B, 'CTRL': 0x0C, 'SHIFT': 0x0D, 'ALT': 0x0E,
    'CAPS': 0x0F,
}   # [TBD] QDOS key codes: to be confirmed against the IPC disassembly


class IPC8049:
    """Functional 8049: keyboard FIFO + 2-wire link protocol + speaker."""

    def __init__(self, zx8302=None):
        self.comdata = False               # ZX8302 status b7 (inverted sense [S])
        self.busy = False                   # status b6
        self.keys = set()                   # pressed key names
        self.key_queue = []                 # bytes waiting to be sent
        self.speaker = 0                    # buzzer level
        self._rx_bits = []                  # bits received from ZX8302
        self._rx_state = 'idle'             # idle/start/data/stop
        self._rx_byte = 0
        self._rx_n = 0
        self._tx_bit = 0                    # next bit index to serve
        self.zx8302 = zx8302

    # --------------------------------------------------- link protocol
    # ZX8302 -> IPC command write (0x18003): b0 start, b1 data, b2 stop. [C]
    def command(self, val):
        start = val & 1
        data = (val >> 1) & 1
        stop = (val >> 2) & 1
        if start:
            self._rx_state = 'data'
            self._rx_byte = 0
            self._rx_n = 0
        elif self._rx_state == 'data':
            self._rx_byte = (self._rx_byte << 1) | data
            self._rx_n += 1
            if self._rx_n >= 8:
                self._rx_state = 'stop'
        elif stop:
            self.handle(self._rx_byte)
            self._rx_state = 'idle'

    def handle(self, byte):
        """IPC command byte from QDOS. [S] only keyboard read implemented."""
        if byte & 0x20:
            # keyboard read request: reply with first queued key code
            code = self.key_queue.pop(0) if self.key_queue else 0x00
            self.send(code)

    def send(self, code):
        """Queue one byte toward the ZX8302 (COMDATA link)."""
        self._tx_pending = code
        self._tx_bit = 0
        self._serve_link()

    _tx_pending = None

    def _serve_link(self):
        """Functional shortcut: present the whole byte on COMDATA at once.

        The real protocol shifts one bit per IPC access; the bit-granular
        state machine is [TBD] until the conformance ROM tests run.
        """
        if self._tx_pending is not None:
            self.comdata = True
            if self.zx8302 is not None:
                # RX-full: byte available at 0x18023/track2 read path
                self.zx8302.status |= 0x04
                self.zx8302.rx_byte = self._tx_pending
            self._tx_pending = None

    # -------------------------------------------------------- keyboard
    def press(self, name):
        if name not in self.keys:
            self.keys.add(name)
            code = KEY_BYTES.get(name)
            if code is not None:
                self.key_queue.append(code)

    def release(self, name):
        self.keys.discard(name)

    def read_row(self, row):
        """Return 8-bit column mask of pressed keys in a matrix row."""
        mask = 0
        for col, name in enumerate(MATRIX[row]):
            if name and name in self.keys:
                mask |= 1 << col
        return mask
