"""Keyboard front-end glue: maps abstract key names to the IPC model.

The QL keyboard matrix is owned by the IPC (see ql/ipc/ipc8049.py).
This module provides a small typed API for frontends so they never touch
matrix internals, plus a host-key translation table. [S]
"""

from ql.ipc.ipc8049 import IPC8049   # re-export for convenience

# Host key name normalisation: pygame key -> QL key name [S]
HOST_KEYS = {
    'escape': 'ESC', 'space': 'SPACE', 'tab': 'TAB',
    'return': 'ENTER', 'enter': 'ENTER', 'backspace': 'BACKSPACE',
    'delete': 'DELETE', 'left shift': 'SHIFT', 'right shift': 'SHIFT',
    'left ctrl': 'CTRL', 'right ctrl': 'CTRL',
    'left alt': 'ALT', 'right alt': 'ALT', 'caps lock': 'CAPS',
    'left': 'LEFT', 'right': 'RIGHT', 'up': 'UP', 'down': 'DOWN',
}


class Keyboard:
    def __init__(self, ipc):
        self.ipc = ipc

    def key_down(self, host_key):
        name = HOST_KEYS.get(host_key, host_key.upper())
        self.ipc.press(name)

    def key_up(self, host_key):
        name = HOST_KEYS.get(host_key, host_key.upper())
        self.ipc.release(name)

    def is_down(self, name):
        return name in self.ipc.keys
