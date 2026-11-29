"""Pygame front-end (soft dependency). [S]

The emulator core is stdlib-only; pygame is optional. If missing, the
headless front-end still works. The display follows the ZX8301 framebuffer,
including MODE 8 resolution changes. Keyboard events map through
ql.sys.keyboard; printable keys are held until KEYUP so the IPC sees a real
held key and drives autorepeat itself.

F12 or closing the window quits; Escape is the QL ESC key. The IPC speaker
drives a square-wave buffer (ql.audio.mixer) through pygame.mixer when
available [C/S].
"""

import sys

from ql.sys.qlbus import QLMachine
from ql.sys.rom import ROMError, load_rom, rom_name
from ql.audio.mixer import SAMPLE_RATE


def _pump_audio(m, pygame):
    """Play the frame's IPC speaker buffer if pygame has a mixer [S]."""
    mixer = getattr(pygame, 'mixer', None)
    if mixer is None:
        return
    chunk = getattr(m, 'audio_chunk', b'')
    if not chunk:
        return
    get_init = getattr(mixer, 'get_init', None)
    if get_init is not None and not get_init():
        return
    sound_cls = getattr(mixer, 'Sound', None)
    if sound_cls is None:
        return
    try:
        sound_cls(buffer=bytes(chunk)).play()
    except TypeError:                    # tiny test shims
        sound_cls(bytes(chunk)).play()


def _key_name(pygame, key):
    """Host key code -> abstract name, tolerating small pygame shims."""
    name_fn = getattr(pygame.key, 'name', None)
    if name_fn is None:
        return ''
    return name_fn(key)


def run_loop(m, pygame, scale=1, clock=None, max_frames=None,
             event_source=None):
    """Pump pygame events, run emulation frames and draw the screen.

    The pygame module is passed in so this loop can be tested without a
    GUI or a real pygame install. ``event_source`` defaults to
    ``pygame.event.get``; ``max_frames`` is useful for tests and for
    deterministic screenshot capture. Returns the number of frames run.
    """
    clock = clock or pygame.time.Clock()
    get_events = event_source or pygame.event.get
    # Host key-repeat would fight the IPC's own held-key autorepeat [S].
    set_repeat = getattr(pygame.key, 'set_repeat', None)
    if set_repeat is not None:
        set_repeat()

    screen = None
    screen_size = None
    held_chords = {}                 # host key code -> release token or None
    held_keys = set()                # host key codes for non-printable keys
    running = True
    frames = 0

    while running and (max_frames is None or frames < max_frames):
        for ev in get_events():
            if ev.type == pygame.QUIT:
                running = False
                continue

            key = getattr(ev, 'key', None)
            if ev.type == pygame.KEYDOWN:
                if key == getattr(pygame, 'K_F12', None):
                    running = False
                    continue
                unicode = getattr(ev, 'unicode', '') or ''
                if unicode and unicode.isprintable():
                    if key not in held_chords:
                        chord = m.keyboard.char_chord(unicode)
                        held_chords[key] = (
                            m.keyboard.press_chord(*chord)
                            if chord is not None else None)
                    continue
                name = _key_name(pygame, key)
                if name and key not in held_keys:
                    m.keyboard.key_down(name)
                    held_keys.add(key)
            elif ev.type == pygame.KEYUP:
                if key in held_chords:
                    chord = held_chords.pop(key)
                    if chord is not None:
                        m.keyboard.release_chord(chord)
                elif key in held_keys:
                    m.keyboard.key_up(_key_name(pygame, key))
                    held_keys.discard(key)

        if not running:
            break

        w, h, fb = m.run_frame()
        size = (w * scale, h * scale)
        if size != screen_size:
            screen = pygame.display.set_mode(size)
            screen_size = size
        surf = pygame.image.frombuffer(fb, (w, h), 'RGB')
        if scale != 1:
            surf = pygame.transform.scale(surf, size)
        screen.blit(surf, (0, 0))
        pygame.display.flip()
        _pump_audio(m, pygame)
        clock.tick(50)
        frames += 1

    return frames


def main(argv=None):
    try:
        import pygame
    except ImportError:
        print('pygame is not installed. Use the headless front-end:')
        print('    python3 -m ql.frontends.headless --rom roms/Minerva_1.98a1.bin')
        return 2

    import argparse
    ap = argparse.ArgumentParser(description='Sinclair QL emulator (pygame)')
    ap.add_argument('--rom', required=True)
    ap.add_argument('--scale', type=int, default=1)
    ap.add_argument('--allow-unknown-rom', action='store_true',
                    help='boot an un-pinned ROM image (MD5 not in KNOWN_ROMS)')
    ap.add_argument('--no-audio', action='store_true',
                    help='do not initialise pygame.mixer')
    args = ap.parse_args(argv)

    try:
        data, md5 = load_rom(args.rom, verify=True,
                             allow_unknown=args.allow_unknown_rom)
    except OSError as e:
        print('cannot read ROM: %s' % e, file=sys.stderr)
        return 2
    except ROMError as e:
        print('ROM verification failed: %s' % e, file=sys.stderr)
        return 2
    if rom_name(md5) is None:
        print('warning: using unknown ROM %s' % md5, file=sys.stderr)

    m = QLMachine()
    m.load_rom(data)
    m.boot()

    pygame.init()
    audio_ready = False
    if not args.no_audio:
        try:
            pygame.mixer.init(frequency=SAMPLE_RATE, size=-8, channels=1)
            audio_ready = True
        except Exception as exc:         # no sound device is not fatal [S]
            print('audio disabled: %s' % exc, file=sys.stderr)
    pygame.display.set_caption('Sinclair QL - F12 quits')
    try:
        run_loop(m, pygame, scale=args.scale)
    finally:
        if audio_ready:
            pygame.mixer.quit()
        pygame.quit()
    return 0


if __name__ == '__main__':
    sys.exit(main())
