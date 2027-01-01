# Copyright (c) 2026 Andrew Christison. MIT licence, see LICENSE.
"""IPC piezo buzzer: parameter decode + square-wave waveform. [C/S]

The QL has one bit-driven piezo speaker. Minerva's `bp/beep.asm` sends an
IPCOM sound-on command followed by eight parameter bytes [C]. The 8049
firmware (`resources/ipc8049.txt` $300-$414) stores them at RAM $3A-$41 and
toggles P2.1 from a timer interrupt; this module is the host-side renderer
of that same square wave.

Parameter bytes (in IPCOM order, $3A..$41) [C: QBITS parameter table +
IPC firmware offsets]:
    0   pitch1      (1 = high, 255 = low)
    1   pitch2      (second pitch for the bounce)
    2-3 interval between pitch steps, signed 16-bit (72 us units) [S]
    4-5 duration, unsigned 16-bit (72 us units) [C: beeps.pdf]
    6   high nibble = pitch step (bit 3 = descending), low nibble = wrap
    7   high nibble = fuzz, low nibble = randomness

Pitch -> frequency and duration units come from the QL manual/beeps.pdf:
    f ~= 11447 / (10.6 + pitch) Hz, duration = n * 72 us [C].

Fuzz/random and the exact interval tick law are approximations [S]; the
waveform is deterministic and stdlib-only so it can be unit-tested and fed
to an optional pygame mixer buffer.
"""

SAMPLE_RATE = 44100
SAMPLES_PER_FRAME = SAMPLE_RATE // 50     # 882 at 50 Hz [C]
DURATION_UNIT = 72e-6                     # seconds [C: beeps.pdf]

LEVEL_HIGH = 192                          # unsigned 8-bit mono [S]
LEVEL_LOW = 64
LEVEL_SILENT = 128


def signed16(lo, hi):
    """Two's-complement little-endian QDOS word [C]."""
    v = lo | (hi << 8)
    return v - 0x10000 if v & 0x8000 else v


def pitch_hz(pitch):
    """QL pitch number -> approximate square-wave frequency [C]."""
    return 11447.0 / (10.6 + max(0, min(255, pitch)))


def parse_sound_params(data):
    """Decode the eight IPCOM parameter bytes into a dict [C]."""
    if len(data) != 8:
        raise ValueError('sound command needs 8 parameter bytes')
    b = bytes(data)
    step_wrap = b[6]
    return {
        'pitch1': b[0],
        'pitch2': b[1],
        'interval': signed16(b[2], b[3]),
        'duration': b[4] | (b[5] << 8),
        'step': step_wrap >> 4,
        'wrap': step_wrap & 0x0F,
        'fuzz': b[7] >> 4,
        'random': b[7] & 0x0F,
    }


class BuzzerMixer:
    """Deterministic square-wave generator driven by IPCOM sound packets.

    ``render(n)`` returns ``n`` unsigned 8-bit mono samples at
    ``SAMPLE_RATE``. QLMachine calls it once per 50 Hz frame; the pygame
    frontend plays the returned buffer when a mixer is available.
    """

    def __init__(self, sample_rate=SAMPLE_RATE):
        self.sample_rate = sample_rate
        self.params = None
        self.active = False
        self.elapsed = 0.0
        self.phase = 0.0
        self.pitch = 0
        self.step_dir = 1
        self._since_step = 0.0
        self._wrap_left = 0
        self._seed = 1
        self.last_chunk = b''

    # --------------------------------------------------------- control
    def program(self, data):
        """Start a new sound from eight IPCOM bytes [C]."""
        self.params = parse_sound_params(data)
        self.active = self.params['duration'] > 0
        self.elapsed = 0.0
        self.phase = 0.0
        self._since_step = 0.0
        self._wrap_left = self.params['wrap']
        step = self.params['step']
        self.step_dir = -1 if step & 0x08 else 1
        self.pitch = self.params['pitch2'] if self.step_dir < 0 \
            else self.params['pitch1']
        # Deterministic jitter source for fuzz/random [S].
        self._seed = (self.params['pitch1'] * 0x43FD
                      + self.params['duration'] * 0x3039) & 0xFFFF or 1
        self.last_chunk = b''

    def stop(self):
        """Kill the sound (bare BEEP / kiso_cmd) [C]."""
        self.active = False
        self.params = None
        self.last_chunk = b''

    # --------------------------------------------------------- pitch
    def _rand(self):
        self._seed = (self._seed * 0x43FD + 0x3039) & 0xFFFF
        return self._seed

    def _advance_pitch(self, dt):
        p = self.params
        if not p['interval']:
            return
        self._since_step += dt
        interval = abs(p['interval']) * DURATION_UNIT
        if interval <= 0 or self._since_step < interval:
            return
        steps = int(self._since_step / interval)
        self._since_step -= steps * interval
        magnitude = p['step'] & 0x07 or 8
        low, high = sorted((p['pitch1'], p['pitch2']))
        for _ in range(steps):
            nxt = self.pitch + self.step_dir * magnitude
            if nxt < low or nxt > high:
                if self._wrap_left:
                    self._wrap_left -= 1
                    self.pitch = high if self.step_dir < 0 else low
                else:
                    # Bounce between the two pitches once wrap expires [S].
                    self.step_dir = -self.step_dir
                    self.pitch = min(high, max(low, nxt))
            else:
                self.pitch = nxt

    # --------------------------------------------------------- samples
    def render(self, n):
        """Render n samples, advancing the sound clock by n/sample_rate."""
        n = max(0, int(n))
        if not self.active or self.params is None:
            self.last_chunk = bytes([LEVEL_SILENT]) * n
            return self.last_chunk

        dt = 1.0 / self.sample_rate
        total = self.params['duration'] * DURATION_UNIT
        out = bytearray()
        fuzz = self.params['fuzz'] & 0x07
        rnd = self.params['random'] & 0x07
        for _ in range(n):
            if self.elapsed >= total:
                out.append(LEVEL_SILENT)
                continue
            self.elapsed += dt
            self._advance_pitch(dt)
            pitch = self.pitch
            if fuzz:
                pitch += ((self._rand() >> 8) % (2 * fuzz + 1)) - fuzz
            if rnd and (self._rand() & 0xFF) < rnd:
                pitch += self.step_dir
            freq = pitch_hz(pitch)
            self.phase += freq * dt
            half = self.phase % 1.0
            out.append(LEVEL_HIGH if half < 0.5 else LEVEL_LOW)
        if self.elapsed >= total:
            # The IPC drops ipc..so and idles the speaker at end of
            # duration [C: firmware $32F-$337].
            self.active = False
        self.last_chunk = bytes(out)
        return self.last_chunk
