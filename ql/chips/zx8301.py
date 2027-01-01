# Copyright (c) 2026 Andrew Christison. MIT licence, see LICENSE.
"""ZX8301 display ULA: MODE 4 / MODE 8 planar shifter. [C]

Display control register (written at 0x18063):
  bit 1 = display off
  bit 3 = MODE 8 (256x256, 8 colours) vs MODE 4 (512x256, 4 colours)
  bit 7 = display base 0x28000 vs 0x20000 (RAM)

Both modes use 128 bytes (64 16-bit words) per row. The two bytes of a
word carry PLANE bits, not adjacent packed pixels [C: sQLux SDL2screen.c]:

  MODE 4: byte 0 = green plane, byte 1 = red plane, 8 pixels/word,
          colour = (green << 2) | (red << 1) | (green & red), so only
          black (0), red (2), green (4) and white (7) can appear.
  MODE 8: byte 0 = red + flash bit pairs, byte 1 = green + blue pairs,
          4 pixels/word, colour = (red << 2) | (green << 1) | blue.
          Flash bits bracket a run whose alternate colour is the first
          bracket pixel; sQLux shows it on (curframe & 0x20) phases.

QL palette indices 0-7: black, blue, red, magenta, green, cyan, yellow,
white [S]; exact RGB tints are configurable here.
"""

MODE4_W, MODE4_H = 512, 256
MODE8_W, MODE8_H = 256, 256
ROW_BYTES = 128

# QL colours, index 0-7: black, blue, red, magenta, green, cyan, yellow,
# white (QL order). [S] exact RGB tints configurable.
PALETTE = [
    (0x00, 0x00, 0x00), (0x00, 0xFF, 0x00), (0xFF, 0x00, 0x00),
    (0x00, 0x00, 0xFF), (0xFF, 0xFF, 0xFF), (0xFF, 0x00, 0xFF),
    (0x00, 0xFF, 0xFF), (0xFF, 0xFF, 0x00),
]

_PALETTE_BYTES = tuple(bytes(rgb) for rgb in PALETTE)


def _build_mode4_lut():
    """Word -> 24 bytes of RGB: the 8 planar pixels, plane MSB first.

    MODE 4 is a FOUR-colour mode: green-plane bit = green, red-plane
    bit = red, both bits = WHITE [C: ZX8301; QL MODE 4 colour law].
    Precomputing all 65536 words means a whole 128-byte screen row
    expands with a single join over the table instead of a per-pixel
    Python loop (~131k iterations per MODE 4 frame otherwise).
    """
    lut = []
    palette = _PALETTE_BYTES
    mode4 = (palette[0], palette[1], palette[2], palette[4])
    for word in range(0x10000):
        t1, t2 = word & 0xFF, word >> 8
        chunk = bytearray()
        for k in range(8):
            shift = 7 - k
            green = (t1 >> shift) & 1
            red = (t2 >> shift) & 1
            chunk += mode4[(red << 1) | green]
        lut.append(bytes(chunk))
    return lut


def _build_mode8_lut():
    """Word -> (12 RGB bytes, 4 packed colour|flash codes).

    The RGB half is the normal fast path; the 4 one-byte codes (colour
    index in bits 2-0, flash bit in bit 3) drive the small per-pixel
    MODE 8 flash path only when a row actually carries flash bits.
    """
    lut = []
    nibbles = []
    palette = _PALETTE_BYTES
    for word in range(0x10000):
        t1, t2 = word & 0xFF, word >> 8
        chunk = bytearray()
        codes = bytearray()
        for k in range(4):
            shift = 7 - 2 * k
            red = (t1 >> shift) & 1
            flash = (t1 >> (shift - 1)) & 1
            green = (t2 >> shift) & 1
            blue = (t2 >> (shift - 1)) & 1
            colour = (red << 2) | (green << 1) | blue
            chunk += palette[colour]
            codes.append(colour | (flash << 3))
        lut.append(bytes(chunk))
        nibbles.append(bytes(codes))
    return lut, nibbles


_MODE4_LUT = _build_mode4_lut()
_MODE8_LUT, _MODE8_NIBBLES = _build_mode8_lut()
# Flash bits live at t1 bit positions 6, 4, 2, 0 (mask 0x55 per byte).
_ROW_FLASH_MASK = int.from_bytes(b'\x55' * (ROW_BYTES // 2), 'little')


class ZX8301:
    def __init__(self, ram):
        """ram: the 128KB RAM bytearray the shifter fetches from."""
        self.ram = ram
        self.ctrl = 0x00                    # power-on [S]
        self.on_ctrl_change = None
        # sQLux-style frame clock: bit 5 selects the MODE 8 flash phase.
        # Public so the host frame loop can advance it once per frame.
        self.frame_count = 0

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

    # ------------------------------------------------------------ flash
    def next_frame(self):
        """Advance the flash-phase clock by one 50 Hz display frame."""
        self.frame_count = (self.frame_count + 1) & 0x3F

    @property
    def flash_active(self):
        """True while the sQLux (frame_count & 0x20) flash phase is on."""
        return bool(self.frame_count & 0x20)

    # ------------------------------------------------------------ render
    def render(self):
        """Return (width, height, bytesRGB) of the current mode."""
        w, h = ((MODE8_W, MODE8_H) if self.mode8
                else (MODE4_W, MODE4_H))
        if not self.display_on:
            return w, h, bytes(w * h * 3)
        base = self.base - 0x20000         # offset into ram
        fb = self._render_mode8(base) if self.mode8 else self._render_mode4(base)
        return w, h, bytes(fb)

    def _render_mode4(self, base):
        """64 words/row: t1 is the green plane, t2 the red plane."""
        w, h = MODE4_W, MODE4_H
        fb = bytearray(w * h * 3)
        row_rgb = w * 3
        ram, lut = self.ram, _MODE4_LUT
        for y in range(h):
            off = base + y * ROW_BYTES
            row = ram[off:off + ROW_BYTES]
            fb[y * row_rgb:(y + 1) * row_rgb] = b''.join(
                [lut[row[i] | (row[i + 1] << 8)]
                 for i in range(0, ROW_BYTES, 2)])
        return fb

    def _render_mode8(self, base):
        """32 words/row: 4 pixels/word, red/flash plane then green/blue."""
        w, h = MODE8_W, MODE8_H
        fb = bytearray(w * h * 3)
        row_rgb = w * 3
        ram, lut, nibbles = self.ram, _MODE8_LUT, _MODE8_NIBBLES
        flash_active = self.flash_active
        palette = _PALETTE_BYTES
        for y in range(h):
            off = base + y * ROW_BYTES
            row = ram[off:off + ROW_BYTES]
            row_slice = slice(y * row_rgb, (y + 1) * row_rgb)
            if not flash_active or not (
                    int.from_bytes(row[0::2], 'little') & _ROW_FLASH_MASK):
                fb[row_slice] = b''.join(
                    [lut[row[i] | (row[i + 1] << 8)]
                     for i in range(0, ROW_BYTES, 2)])
                continue
            # Flash path: per-line state, carried across words in the row.
            out = bytearray()
            flashon = False
            flashbg = 0
            for i in range(0, ROW_BYTES, 2):
                t1 = row[i]
                word = t1 | (row[i + 1] << 8)
                if not flashon and not (t1 & 0x55):
                    out += lut[word]
                    continue
                for code in nibbles[word]:
                    colour = code & 7
                    if code & 8:
                        if flashon:
                            flashon = False
                        else:
                            flashbg = colour
                            flashon = True
                    out += palette[flashbg if flashon else colour]
            fb[row_slice] = out
        return fb
