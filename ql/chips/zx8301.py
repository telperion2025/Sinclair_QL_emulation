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
        """Return (width, height, bytesRGB) framebuffer of the current mode."""
        if not self.display_on:
            return MODE4_W, MODE4_H, bytes(MODE4_W * MODE4_H * 3)
        base = self.base - 0x20000         # offset into ram
        if self.mode8:
            w, h = MODE8_W, MODE8_H
            fb = bytearray(w * h * 3)
            for y in range(h):
                row = self.ram[base + y * ROW_BYTES:
                               base + (y + 1) * ROW_BYTES]
                o = y * w * 3
                for x in range(w):
                    byte = row[x >> 1]
                    if x & 1:
                        c = byte & 0x0F
                    else:
                        c = byte >> 4
                    rgb = PALETTE[c & 7]
                    fb[o:o + 3] = bytes(rgb)
                    o += 3
            return w, h, bytes(fb)
        w, h = MODE4_W, MODE4_H
        fb = bytearray(w * h * 3)
        for y in range(h):
            row = self.ram[base + y * ROW_BYTES:
                           base + (y + 1) * ROW_BYTES]
            o = y * w * 3
            for x in range(w):
                byte = row[x >> 2]
                c = (byte >> (6 - 2 * (x & 3))) & 3
                rgb = PALETTE[c]
                fb[o:o + 3] = bytes(rgb)
                o += 3
        return w, h, bytes(fb)
