"""Pygame front-end (soft dependency). [S]

The emulator core is stdlib-only; pygame is optional. If missing, the
headless front-end still works. Keyboard events map through
ql.sys.keyboard; the display shows the ZX8301 framebuffer scaled 1x.
Audio: the IPC speaker bit drives a square-wave generator [TBD].
"""

import sys

from ql.sys.qlbus import QLMachine
from ql.sys.rom import load_rom


def main(argv=None):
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

    running = True
    while running:
        for ev in pygame.event.get():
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
                    m.keyboard.key_down(pygame.key.name(ev.key))
            elif ev.type == pygame.KEYUP:
                m.keyboard.key_up(pygame.key.name(ev.key))
        w, h, fb = m.run_frame()
        surf = pygame.image.frombuffer(fb, (w, h), 'RGB')
        if args.scale != 1:
            surf = pygame.transform.scale(
                surf, (w * args.scale, h * args.scale))
        screen.blit(surf, (0, 0))
        pygame.display.flip()
        clock.tick(50)
    pygame.quit()
    return 0


if __name__ == '__main__':
    sys.exit(main())
