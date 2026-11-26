"""ZX8301 display ULA: MODE 4 / MODE 8 shifter. [C]

Display control register (written at 0x18063):
  bit 1 = display off
  bit 3 = MODE 8 (256x256, 4bpp, 8 colours) vs MODE 4 (512x256, 2bpp, 4 colours)
  bit 7 = display base 0x28000 vs 0x20000 (RAM)

MODE 4: 256 rows x 128 bytes/row, 4 pixels/byte, MSB-first 2bpp.
MODE 8: 256 rows x 128 bytes/row, 2 pixels/byte (4bpp), MSB-first.

QL 4-colour palette (green, red, blue, white as RGB approximations) [S].
"""

MODE4_W, MODE4_H = 512, 256
MODE8_W, MODE8_H = 256, 256
ROW_BYTES = 128

# QL colours, index 0-3 (MODE 4) / 8 (MODE 8): black, green, red, blue,
# white, magenta, cyan, yellow (QL order). [S] exact RGB tints configurable.
PALETTE = [
    (0x00, 0x00, 0x00), (0x00, 0xFF, 0x00), (0xFF, 0x00, 0x00),
    (0x00, 0x00, 0xFF), (0xFF, 0xFF, 0xFF), (0xFF, 0x00, 0xFF),
    (0x00, 0xFF, 0xFF), (0xFF, 0xFF, 0x00),
]


def _build_mode4_lut():
    """Byte -> 12 bytes of RGB: the 4 2bpp pixels, MSB pair first.

    Precomputing the expansion table means a whole 128-byte screen row
    converts with a single join over the table instead of a per-pixel
    Python loop (~131k iterations per MODE 4 frame otherwise).
    """
    lut = []
    for b in range(256):
        chunk = b''
        for i in range(4):
            c = (b >> (6 - 2 * i)) & 3
            chunk += bytes(PALETTE[c])
        lut.append(chunk)
    return lut


def _build_mode8_lut():
    """Byte -> 6 bytes of RGB: high nibble pixel then low nibble pixel."""
    lut = []
    for b in range(256):
        lut.append(bytes(PALETTE[(b >> 4) & 7]) + bytes(PALETTE[b & 7]))
    return lut


_MODE4_LUT = _build_mode4_lut()
_MODE8_LUT = _build_mode8_lut()


class ZX8301:
    def __init__(self, ram):
        """ram: the 128KB RAM bytearray the shifter fetches from."""
        self.ram = ram
        self.ctrl = 0x00                    # power-on [S]
        self.on_ctrl_change = None

    # ------------------------------------------------------------- ctrl
    def write_ctrl(self, val):
        self.ctrl = val
        if self.on_ctrl_change is not None:
            self.on_ctrl_change(val)

    @property
    def display_on(self):
        return not (self.ctrl & 0x02)

    @property
    def mode8(self):
        return bool(self.ctrl & 0x08)

    @property
    def base(self):
        return 0x28000 if (self.ctrl & 0x80) else 0x20000

    # ------------------------------------------------------------ render
    def render(self):
        """Return (width, height, bytesRGB) of the current mode.

        Uses per-byte LUT expansion: one source byte covers 4 pixels in
        MODE 4 or 2 in MODE 8, so the inner loop runs over 128 bytes/row
        instead of 512 or 256 pixels.
        """
        if not self.display_on:
            return MODE4_W, MODE4_H, bytes(MODE4_W * MODE4_H * 3)
        base = self.base - 0x20000         # offset into ram
        if self.mode8:
            w, h, lut = MODE8_W, MODE8_H, _MODE8_LUT
            row_bytes = ROW_BYTES
        else:
            w, h, lut = MODE4_W, MODE4_H, _MODE4_LUT
            row_bytes = ROW_BYTES
        fb = bytearray(w * h * 3)
        row_rgb = w * 3                    # RGB bytes produced per screen row
        for y in range(h):
            row = self.ram[base + y * row_bytes:base + (y + 1) * row_bytes]
            # Expand one shifter row into the framebuffer slice for it.
            fb[y * row_rgb:(y + 1) * row_rgb] = b''.join([lut[b] for b in row])
        return w, h, bytes(fb)
