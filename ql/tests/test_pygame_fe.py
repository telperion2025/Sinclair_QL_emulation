# Copyright (c) 2026 Andrew Christison. MIT licence, see LICENSE.
"""Tests for the optional pygame front-end, using a tiny pygame shim."""
import unittest
from types import SimpleNamespace

from ql.frontends.pygame_fe import run_loop
from ql.ipc.ipc8049 import IPC8049, KEYPOS
from ql.sys.keyboard import Keyboard


class FakeEvent:
    def __init__(self, kind, key=0, unicode=''):
        self.type = kind
        self.key = key
        self.unicode = unicode


class FakeClock:
    def __init__(self):
        self.ticks = []

    def tick(self, hz):
        self.ticks.append(hz)


class FakeSurface:
    def __init__(self, log, payload):
        self.log = log
        self.payload = payload

    def blit(self, surf, pos):
        self.log.append((surf, pos))


class FakePygame:
    QUIT = 1
    KEYDOWN = 2
    KEYUP = 3
    K_F12 = 4
    NAMES = {16: 'left shift', 17: 'left ctrl', 65: 'a'}

    def __init__(self, frames):
        self.event_batches = iter(frames)
        self.modes = []
        self.blits = []
        self.flips = 0
        self.scales = []
        self.repeats = 0
        self.surface = FakeSurface(self.blits, 'screen')
        self.display = SimpleNamespace(
            set_mode=self._set_mode, flip=self._flip)
        self.event = SimpleNamespace(
            get=lambda: next(self.event_batches, []))
        self.image = SimpleNamespace(frombuffer=self._frombuffer)
        self.transform = SimpleNamespace(scale=self._scale)
        self.time = SimpleNamespace(Clock=FakeClock)
        self.key = SimpleNamespace(name=self.NAMES.get,
                                   set_repeat=self._set_repeat)

    def _set_mode(self, size):
        self.modes.append(size)
        return self.surface

    def _flip(self):
        self.flips += 1

    def _frombuffer(self, fb, size, fmt):
        return ('fb', bytes(fb), size, fmt)

    def _scale(self, surf, size):
        self.scales.append((surf, size))
        return ('scaled', size)

    def _set_repeat(self, *args):
        self.repeats += 1


class StubMachine:
    """Only the two attributes run_loop uses."""

    def __init__(self, frames, ipc=None):
        self.ipc = ipc or IPC8049()
        self.keyboard = Keyboard(self.ipc)
        self._frames = iter(frames)
        self.run_count = 0
        self._last = None

    def run_frame(self):
        try:
            self._last = next(self._frames)
        except StopIteration:
            pass                    # repeat the last frame for longer loops
        self.run_count += 1
        return self._last


def frame(w=4, h=2):
    return w, h, bytes(w * h * 3)


class TestKeyboardChords(unittest.TestCase):
    def setUp(self):
        self.kb = Keyboard(IPC8049())

    def test_char_chord_shifted_and_plain(self):
        self.assertEqual(self.kb.char_chord('a'), ('A', False, False))
        self.assertEqual(self.kb.char_chord('A'), ('A', True, False))
        self.assertEqual(self.kb.char_chord('!'), ('1', True, False))
        self.assertEqual(self.kb.char_chord('x', ctrl=True),
                         ('X', False, True))
        self.assertIsNone(self.kb.char_chord('😀'))

    def test_chord_preserves_physical_shift(self):
        self.kb.key_down('left shift')
        token = self.kb.press_chord(*self.kb.char_chord('A'))
        self.assertEqual(token, ('A', False, False))  # did not own SHIFT
        self.kb.release_chord(token)
        self.assertTrue(self.kb.is_down('SHIFT'))
        self.kb.key_up('left shift')
        self.assertFalse(self.kb.is_down('SHIFT'))


class TestRunLoop(unittest.TestCase):
    def test_printable_key_held_until_keyup(self):
        pg = FakePygame([
            [FakeEvent(FakePygame.KEYDOWN, 65, 'a')],
            [],
            [FakeEvent(FakePygame.KEYUP, 65)],
        ])
        m = StubMachine([frame()])
        loop_frames = run_loop(m, pg, max_frames=3)
        self.assertEqual(loop_frames, 3)
        self.assertEqual(m.run_count, 3)
        self.assertEqual(pg.repeats, 1)     # host repeat disabled
        self.assertEqual(pg.modes, [(4, 2)])
        self.assertEqual(pg.flips, 3)
        self.assertFalse(m.ipc.is_down('A'))
        code = (KEYPOS['A'][0] << 3) | KEYPOS['A'][1]
        self.assertIn((code, 0), m.ipc.keydefs)

    def test_shifted_char_does_not_release_held_shift(self):
        states = []
        batches = [
            [FakeEvent(FakePygame.KEYDOWN, 16)],
            [FakeEvent(FakePygame.KEYDOWN, 65, 'A')],
            [FakeEvent(FakePygame.KEYUP, 65)],
            [FakeEvent(FakePygame.KEYUP, 16)],
        ]

        def events():
            states.append(m.ipc.is_down('SHIFT'))
            return batches.pop(0)

        pg = FakePygame([[] for _ in range(4)])
        m = StubMachine([frame() for _ in range(4)])
        self.assertEqual(run_loop(m, pg, max_frames=4,
                                  event_source=events), 4)
        self.assertEqual(states, [False, True, True, True])
        self.assertFalse(m.ipc.is_down('SHIFT'))

    def test_mode8_resize_and_scaling(self):
        pg = FakePygame([[], []])
        m = StubMachine([frame(4, 2), frame(2, 2)])
        self.assertEqual(run_loop(m, pg, scale=2, max_frames=2), 2)
        self.assertEqual(pg.modes, [(8, 4), (4, 4)])
        self.assertEqual([size for _, size in pg.scales],
                         [(8, 4), (4, 4)])
        self.assertEqual(len(pg.blits), 2)

    def test_quit_events_stop_loop(self):
        for ev in (FakeEvent(FakePygame.QUIT),
                   FakeEvent(FakePygame.KEYDOWN, FakePygame.K_F12)):
            with self.subTest(ev=ev.type):
                pg = FakePygame([[ev]])
                m = StubMachine([frame()])
                self.assertEqual(run_loop(m, pg, max_frames=5), 0)
                self.assertEqual(m.run_count, 0)


if __name__ == '__main__':
    unittest.main()
