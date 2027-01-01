# Copyright (c) 2026 Andrew Christison. MIT licence, see LICENSE.
"""Headless front-end: boot the QL from the CLI, no dependencies.

Usage:
    python3 -m ql.frontends.headless --rom roms/Minerva_1.98a1.bin --frames 50
    python3 -m ql.frontends.headless --rom roms/Minerva_1.98a1.bin --ppm shot.ppm
    # or a user-supplied Sinclair ROM: --rom roms/ql_jm.rom
"""

import argparse
import sys

from ql.sys.qlbus import QLMachine
from ql.sys.rom import ROMError, load_rom, rom_name


def main(argv=None):
    ap = argparse.ArgumentParser(description='Sinclair QL emulator (headless)')
    ap.add_argument('--rom', required=True, help='path to 16KB QL ROM')
    ap.add_argument('--frames', type=int, default=50,
                    help='frames to run (default 50 = 1 second)')
    ap.add_argument('--ppm', help='write a screenshot to this .ppm path')
    ap.add_argument('--mdv', help='.mdv cartridge image to insert')
    ap.add_argument('--allow-unknown-rom', action='store_true',
                    help='boot an un-pinned ROM image (MD5 not in KNOWN_ROMS)')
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
    if args.mdv:
        with open(args.mdv, 'rb') as f:
            m.attach_mdv(f.read())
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
