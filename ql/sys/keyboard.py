"""Keyboard front-end glue: maps abstract key names to the IPC model.

The QL keyboard matrix is owned by the IPC (see ql/ipc/ipc8049.py; the
physical matrix comes from the Minerva keytab [C]). This module provides
a small typed API for frontends so they never touch matrix internals,
plus a host-key translation table. [S]

Shifted characters: the QL reports SHIFT in the keydef sca nibble and
the ROM does the shifting (Minerva tb_kbenc: letters eor $20; the
miscellany range goes through shftab). To type an uppercase letter or a
shifted punctuation a frontend must hold SHIFT while pressing the key —
type_char() below does that mapping for host characters.
"""

from ql.ipc.ipc8049 import IPC8049, KEYPOS   # re-export for convenience

# Host key name normalisation: pygame key -> QL key name [S]
HOST_KEYS = {
    'escape': 'ESC', 'space': 'SPACE', ' ': 'SPACE', 'spacebar': 'SPACE',
    'tab': 'TAB',
    'return': 'ENTER', 'enter': 'ENTER',
    'left shift': 'SHIFT', 'right shift': 'SHIFT',
    'left ctrl': 'CTRL', 'right ctrl': 'CTRL',
    'left alt': 'ALT', 'right alt': 'ALT', 'caps lock': 'CAPS',
    'left': 'LEFT', 'right': 'RIGHT', 'up': 'UP', 'down': 'DOWN',
    'f1': 'F1', 'f2': 'F2', 'f3': 'F3', 'f4': 'F4', 'f5': 'F5',
    '-': 'MINUS', '=': 'EQUAL',
    ';': 'SEMICOLON', "'": 'QUOTE', ',': 'COMMA', '.': 'DOT',
    '/': 'SLASH', '\\': 'BACKSLASH', '`': 'GRAVE',
}

# Host shifted character -> QL base key name.
# [C] Minerva tb/english/kbenc.asm shftab (English variant, the ROM our
# emulator runs): shift+digit row gives )!@#$%^&*( (NOT the UK layout),
# ,-./;='` give <_>?:+"~. The ROM produces the final character from the
# SHIFT keydef; this table only picks WHICH base key to press.
SHIFTED_HOST = {
    ')': '0', '!': '1', '@': '2', '#': '3', '$': '4', '%': '5',
    '^': '6', '&': '7', '*': '8', '(': '9',
    '<': 'COMMA', '_': 'MINUS', '>': 'DOT', '?': 'SLASH',
    ':': 'SEMICOLON', '+': 'EQUAL', '"': 'QUOTE', '~': 'GRAVE',
}


class Keyboard:
    def __init__(self, ipc):
        self.ipc = ipc

    def key_down(self, host_key):
        name = HOST_KEYS.get(host_key, host_key.upper())
        if name in KEYPOS:
            self.ipc.press(name)

    def key_up(self, host_key):
        name = HOST_KEYS.get(host_key, host_key.upper())
        if name in KEYPOS:
            self.ipc.release(name)

    def is_down(self, name):
        return self.ipc.is_down(name)

    # ---------------------------------------------------- char typing
    def type_char(self, ch, ctrl=False):
        """Type one host character as the QL ROM would receive it:
        resolve (base key, SHIFT needed), tap the key, and hold SHIFT
        around it only if we pressed it ourselves (a physically held
        SHIFT stays held). The ROM does the actual glyph from the
        keydef sca nibble [C: Minerva tb_kbenc]."""
        if len(ch) != 1:
            return
        if ch in SHIFTED_HOST:
            base, shift = SHIFTED_HOST[ch], True
        else:
            base = HOST_KEYS.get(ch, ch.upper())
            if base not in KEYPOS:
                return
            shift = ch.isalpha() and ch.isupper()
        own_shift = shift and not self.is_down('SHIFT')
        own_ctrl = ctrl and not self.is_down('CTRL')
        if own_shift:
            self.key_down('SHIFT')
        if own_ctrl:
            self.key_down('CTRL')
        self.key_down(base)
        self.key_up(base)
        if own_ctrl:
            self.key_up('CTRL')
        if own_shift:
            self.key_up('SHIFT')
