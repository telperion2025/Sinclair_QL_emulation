"""Headless front-end: boot the QL from the CLI, no dependencies.

Usage:
    python3 -m ql.frontends.headless --rom roms/ql_jm.rom --frames 50
    python3 -m ql.frontends.headless --rom roms/ql_jm.rom --ppm shot.ppm
"""

import argparse
import sys

from ql.sys.qlbus import QLMachine
from ql.sys.rom import load_rom


def main(argv=None):
    ap = argparse.ArgumentParser(description='Sinclair QL emulator (headless)')
    ap.add_argument('--rom', required=True, help='path to 16KB QL ROM')
    ap.add_argument('--frames', type=int, default=50,
                    help='frames to run (default 50 = 1 second)')
    ap.add_argument('--ppm', help='write a screenshot to this .ppm path')
    ap.add_argument('--mdv', help='.mdv cartridge image to insert')
    args = ap.parse_args(argv)

    try:
        data, _ = load_rom(args.rom)      # md5 checked against KNOWN_ROMS later
    except OSError as e:
        print('cannot read ROM: %s' % e, file=sys.stderr)
        return 2
    except Exception as e:
        print('%s' % e, file=sys.stderr)
        return 2

    m = QLMachine()
    m.load_rom(data)
    if args.mdv:
        from ql.sys.mdv import MicrodriveCartridge, Microdrive
        with open(args.mdv, 'rb') as f:
            cart = MicrodriveCartridge(f.read())
        m.zx8302.mdv = Microdrive(cart)
    m.boot()
    m.run(args.frames)
    if args.ppm:
        m.screenshot_ppm(args.ppm)
        print('screenshot written to %s' % args.ppm)
    print('ran %d frames, pc=0x%06x, cycles=%d'
          % (args.frames, m.cpu.pc, m.cpu.cycles))
    return 0


if __name__ == '__main__':
    sys.exit(main())
