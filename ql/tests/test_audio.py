# Copyright (c) 2026 Andrew Christison. MIT licence, see LICENSE.
"""Tests for the IPC piezo sound parameter decode and waveform. [C/S]"""

import unittest

from ql.audio.mixer import (BuzzerMixer, LEVEL_HIGH, LEVEL_LOW,
                            LEVEL_SILENT, parse_sound_params, pitch_hz)
from ql.ipc.ipc8049 import IPC8049


def _beep_params(duration=100, pitch1=60, pitch2=80, interval=10,
                 step=0x08, wrap=2, fuzz=0, random_=0):
    return bytes([pitch1, pitch2,
                  interval & 0xFF, (interval >> 8) & 0xFF,
                  duration & 0xFF, (duration >> 8) & 0xFF,
                  (step << 4) | wrap, (fuzz << 4) | random_])


class TestSoundParams(unittest.TestCase):
    def test_parse_ipcom_bytes(self):
        p = parse_sound_params(_beep_params(duration=0x1234,
                                            interval=-2,
                                            step=0x09, wrap=3,
                                            fuzz=8, random_=0x0C))
        self.assertEqual(p['pitch1'], 60)
        self.assertEqual(p['pitch2'], 80)
        self.assertEqual(p['interval'], -2)
        self.assertEqual(p['duration'], 0x1234)
        self.assertEqual(p['step'], 9)
        self.assertEqual(p['wrap'], 3)
        self.assertEqual(p['fuzz'], 8)
        self.assertEqual(p['random'], 0x0C)

    def test_parse_rejects_wrong_length(self):
        with self.assertRaises(ValueError):
            parse_sound_params(b'123')

    def test_pitch_frequency_law(self):
        # 11447 / (10.6 + pitch) Hz [C: QL manual beeps.pdf]
        self.assertAlmostEqual(pitch_hz(0), 1080.0, places=0)
        self.assertLess(pitch_hz(1), pitch_hz(0))
        self.assertGreater(pitch_hz(255), 40.0)


class TestBuzzerMixer(unittest.TestCase):
    def test_silence_when_not_programmed(self):
        m = BuzzerMixer(sample_rate=100)
        self.assertEqual(m.render(10), bytes([LEVEL_SILENT]) * 10)

    def test_square_wave_and_duration(self):
        # 100 * 72us = 7.2 ms; 100 samples at 10 kHz = 10 ms. The
        # last samples are silent once the duration has expired [C].
        m = BuzzerMixer(sample_rate=10000)
        m.program(_beep_params(duration=100, pitch1=60, interval=0))
        chunk = m.render(100)
        self.assertIn(LEVEL_HIGH, chunk[:60])
        self.assertIn(LEVEL_LOW, chunk[:60])
        self.assertEqual(chunk[-1], LEVEL_SILENT)
        self.assertFalse(m.active)

    def test_stop_kills_waveform(self):
        m = BuzzerMixer(sample_rate=10000)
        m.program(_beep_params(duration=1000))
        self.assertTrue(m.active)
        m.stop()
        self.assertFalse(m.active)
        self.assertIsNone(m.params)
        self.assertEqual(m.render(4), bytes([LEVEL_SILENT]) * 4)

    def test_step_direction_and_pitch_update(self):
        m = BuzzerMixer(sample_rate=10000)
        # Descending from pitch2; pitch must move towards pitch1.
        m.program(_beep_params(duration=5000, pitch1=60, pitch2=80,
                               interval=3, step=0x09, wrap=0))
        self.assertEqual(m.pitch, 80)
        m.render(40)                      # 4 ms: two 216us steps
        self.assertLess(m.pitch, 80)

    def test_render_is_deterministic(self):
        a = BuzzerMixer(sample_rate=10000)
        b = BuzzerMixer(sample_rate=10000)
        params = _beep_params(duration=500, fuzz=9, random_=8)
        a.program(params)
        b.program(params)
        self.assertEqual(a.render(60), b.render(60))


class TestIPCSoundIntegration(unittest.TestCase):
    def setUp(self):
        self.mixer = BuzzerMixer(sample_rate=10000)
        self.ipc = IPC8049(mixer=self.mixer)

    def _send_nibble(self, nib):
        for i in (3, 2, 1, 0):
            self.ipc.link_write(((nib >> i) & 1) << 1)

    def test_sound_on_programs_mixer_with_eight_bytes(self):
        self._send_nibble(10)             # inso_cmd
        params = _beep_params(duration=1234, pitch1=55, pitch2=77)
        for byte in params:
            for i in (7, 6, 5, 4, 3, 2, 1, 0):
                self.ipc.link_write(((byte >> i) & 1) << 1)
        self.assertTrue(self.ipc.sound_on)
        self.assertTrue(self.mixer.active)
        self.assertEqual(self.mixer.params['pitch1'], 55)
        self.assertEqual(self.mixer.params['pitch2'], 77)
        self.assertEqual(self.mixer.params['duration'], 1234)

    def test_sound_off_and_reset_stop_mixer(self):
        self._send_nibble(10)
        for byte in _beep_params(duration=1000):
            for i in range(7, -1, -1):
                self.ipc.link_write(((byte >> i) & 1) << 1)
        self._send_nibble(11)             # kiso_cmd
        self.assertFalse(self.ipc.sound_on)
        self.assertFalse(self.mixer.active)
        self._send_nibble(10)
        for byte in _beep_params(duration=1000):
            for i in range(7, -1, -1):
                self.ipc.link_write(((byte >> i) & 1) << 1)
        self._send_nibble(0)              # IPC reset
        self.assertFalse(self.mixer.active)


if __name__ == '__main__':
    unittest.main()
