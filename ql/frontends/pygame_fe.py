# Copyright (c) 2026 Andrew Christison. MIT licence, see LICENSE.
"""Pygame front-end (soft dependency). [S]

The emulator core is stdlib-only; pygame is optional. If missing, the
headless front-end still works. Keyboard events map through the
ql.sys.keyboard chord model (printables hold until KEYUP so host
auto-repeat is irrelevant — host repeat is disabled); the display
follows the ZX8301 mode and re-sizes when the mode changes (MODE 8).
Audio: one frame of the IPC buzzer waveform (ql.audio.mixer, 8-bit
unsigned mono at 44100 Hz) is queued to pygame.mixer when the module
can be initialised; any mixer failure degrades to silent running [S].
"""

import sys

from ql.audio.mixer import SAMPLE_RATE
from ql.sys.qlbus import QLMachine
from ql.sys.rom import load_rom


def _norm_key_name(name):
    """Normalise pygame.key.name() to the host names keyboard.py
    expects: pygame reports cursor keys as 'left arrow' etc, while
    HOST_KEYS maps 'left'. [S: pygame 2.x observed names]"""
    if name.endswith(' arrow'):
        return name[:-len(' arrow')]
    return name


def _init_audio(pg):
    """Best-effort pygame.mixer setup for the buzzer waveform.

    The mixer renders unsigned 8-bit mono at 44100 Hz [C/S:
    ql.audio.mixer]; pygame.mixer must be initialised with the same
    format or Sound(buffer=) misinterprets the bytes. Returns a
    play(chunk) callable, or None when audio is unavailable (no
    mixer module, init failure, headless CI) — the loop then runs
    silently [S].
    """
    try:
        mixer = pg.mixer
        mixer.pre_init(SAMPLE_RATE, 8, 1, 512)
        mixer.init()
        def play(chunk):
            mixer.Sound(buffer=chunk).play()
        return play
    except Exception:
        return None


def run_loop(m, pg, scale=1, max_frames=None, event_source=None):
    """The display/keyboard loop, separated from main() so tests can
    drive it with a stub pygame (the stub only needs the attributes
    touched here: display.set_mode/flip, event.get, image.frombuffer,
    transform.scale, time.Clock, key.set_repeat/key.name, QUIT/
    KEYDOWN/KEYUP/K_F12 constants; a pg.mixer is optional — a missing
    or failing mixer just runs silent).

    Printable KEYDOWNs are pressed as chords and HELD until the
    matching KEYUP; other keys map through HOST_KEYS. QUIT and F12
    stop the loop (F12 because the QL ESC key is a real key the ROM
    needs, so ESC must not quit). Returns the number of frames run.
    """
    kb = m.keyboard
    pg.key.set_repeat()                    # disable host auto-repeat
    audio = _init_audio(pg)                # buzzer playback, or None
    clock = pg.time.Clock()
    chords = {}                            # ev.key -> chord token
    screen = None
    size = None
    frames = 0
    running = True
    while running:
        for ev in (event_source() if event_source is not None
                   else pg.event.get()):
            if ev.type == pg.QUIT or (ev.type == pg.KEYDOWN and
                                      ev.key == pg.K_F12):
                running = False
            elif ev.type == pg.KEYDOWN:
                if ev.unicode and ev.unicode.isprintable():
                    chord = kb.char_chord(ev.unicode)
                    if chord is not None:
                        chords[ev.key] = kb.press_chord(*chord)
                else:
                    kb.key_down(_norm_key_name(pg.key.name(ev.key)))
            elif ev.type == pg.KEYUP:
                chord = chords.pop(ev.key, None)
                if chord is not None:
                    kb.release_chord(chord)
                else:
                    kb.key_up(_norm_key_name(pg.key.name(ev.key)))
        if not running:
            break
        w, h, fb = m.run_frame()
        if audio is not None:
            chunk = getattr(m, 'audio_chunk', b'')
            if chunk:
                audio(chunk)
        new_size = (w * scale, h * scale)
        if new_size != size:               # MODE 4/8 mode change
            size = new_size
            screen = pg.display.set_mode(size)
        surf = pg.image.frombuffer(fb, (w, h), 'RGB')
        if scale != 1:
            surf = pg.transform.scale(surf, size)
        screen.blit(surf, (0, 0))
        pg.display.flip()
        clock.tick(50)
        frames += 1
        if max_frames is not None and frames >= max_frames:
            running = False
    return frames


def main(argv=None, *, event_source=None, max_frames=None):
    """Run the interactive front-end.

    Test seams (keyword-only, not CLI): event_source overrides
    pygame.event.get; max_frames stops the loop after that many
    frames. They exist so main() itself can be smoke-tested without a
    real display (SDL dummy driver or a stub pygame)."""
    try:
        import pygame
    except ImportError:
        print('pygame is not installed. Use the headless front-end:')
        print('    python3 -m ql.frontends.headless --rom roms/ql_jm.rom')
        return 2

    import argparse
    ap = argparse.ArgumentParser(description='Sinclair QL emulator (pygame)')
    ap.add_argument('--rom', required=True)
    ap.add_argument('--scale', type=int, default=1)
    args = ap.parse_args(argv)

    data, _ = load_rom(args.rom)
    m = QLMachine()
    m.load_rom(data)
    m.boot()

    pygame.init()
    pygame.display.set_caption('Sinclair QL')
    try:
        run_loop(m, pygame, scale=args.scale, max_frames=max_frames,
                 event_source=event_source)
    finally:
        pygame.quit()
    return 0


if __name__ == '__main__':
    sys.exit(main())
