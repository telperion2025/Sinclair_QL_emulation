"""Pygame front-end (soft dependency). [S]

The emulator core is stdlib-only; pygame is optional. If missing, the
headless front-end still works. Keyboard events map through
ql.sys.keyboard; the display shows the ZX8301 framebuffer scaled 1x.
Audio: the IPC speaker bit drives a square-wave generator [TBD].
"""

import sys

from ql.sys.qlbus import QLMachine
from ql.sys.rom import load_rom


def _norm_key_name(name):
    """Normalise pygame.key.name() to the host names keyboard.py
    expects: pygame reports cursor keys as 'left arrow' etc, while
    HOST_KEYS maps 'left'. [S: pygame 2.x observed names]"""
    if name.endswith(' arrow'):
        return name[:-len(' arrow')]
    return name


def main(argv=None, *, event_get=None, max_frames=None):
    """Run the interactive front-end.

    Test seams (keyword-only, not CLI): event_get overrides
    pygame.event.get (returns the next event batch per frame);
    max_frames stops the loop after that many frames (None = run
    until QUIT/ESC). They exist so the display/keyboard loop can be
    smoke-tested without a real display (SDL dummy driver or a
    stub pygame)."""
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
    w, h, _ = m.zx8301.render()
    screen = pygame.display.set_mode((w * args.scale, h * args.scale))
    pygame.display.set_caption('Sinclair QL')
    clock = pygame.time.Clock()

    frames = 0
    running = True
    while running:
        for ev in (pygame.event.get() if event_get is None
                   else event_get()):
            if ev.type == pygame.QUIT:
                running = False
            elif ev.type == pygame.KEYDOWN:
                if ev.key == pygame.K_ESCAPE:
                    running = False
                elif ev.unicode and ev.unicode.isprintable():
                    # Modifier-aware: the host char decides SHIFT
                    # (type_char holds it only around the key press,
                    # so a physically held SHIFT stays held). [S]
                    m.keyboard.type_char(ev.unicode)
                else:
                    m.keyboard.key_down(
                        _norm_key_name(pygame.key.name(ev.key)))
            elif ev.type == pygame.KEYUP:
                m.keyboard.key_up(
                    _norm_key_name(pygame.key.name(ev.key)))
        w, h, fb = m.run_frame()
        surf = pygame.image.frombuffer(fb, (w, h), 'RGB')
        if args.scale != 1:
            surf = pygame.transform.scale(
                surf, (w * args.scale, h * args.scale))
        screen.blit(surf, (0, 0))
        pygame.display.flip()
        clock.tick(50)
        frames += 1
        if max_frames is not None and frames >= max_frames:
            running = False
    pygame.quit()
    return 0


if __name__ == '__main__':
    sys.exit(main())
