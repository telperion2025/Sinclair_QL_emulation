"""Keyboard front-end glue: maps abstract key names to the IPC model.

The QL keyboard matrix is owned by the IPC (see ql/ipc/ipc8049.py; the
physical matrix comes from the Minerva keytab [C]). This module provides
a small typed API for frontends so they never touch matrix internals,
plus a host-key translation table. [S]

Shifted characters: the QL reports SHIFT in the keydef sca nibble and the
ROM does the shifting, so to type an uppercase letter a frontend must
hold SHIFT while pressing the letter.
"""

from ql.ipc.ipc8049 import IPC8049, KEYPOS   # re-export for convenience

# Host key name normalisation: pygame key -> QL key name [S]
HOST_KEYS = {
    'escape': 'ESC', 'space': 'SPACE', 'tab': 'TAB',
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
