"""mdvtool: inspect / build .mdv microdrive cartridge images. [S]

    python3 -m ql.tools.mdvtool info cart.mdv
    python3 -m ql.tools.mdvtool create cart.mdv
"""

import argparse
import sys

from ql.sys.mdv import SECTOR_BYTES, SECTORS_PER_TRACK, TRACKS


def main(argv=None):
    ap = argparse.ArgumentParser(description='QL microdrive image tool')
    ap.add_argument('command', choices=['info', 'create'])
    ap.add_argument('path')
    args = ap.parse_args(argv)

    size = SECTOR_BYTES * SECTORS_PER_TRACK * TRACKS
    if args.command == 'create':
        with open(args.path, 'wb') as f:
            f.write(b'\x00' * size)
        print('created %s (%d bytes, %d tracks x %d sectors x %d bytes)'
              % (args.path, size, TRACKS, SECTORS_PER_TRACK, SECTOR_BYTES))
        return 0
    with open(args.path, 'rb') as f:
        data = f.read()
    print('%s: %d bytes (expected %d)' % (args.path, len(data), size))
    if len(data) != size:
        print('WARNING: size mismatch', file=sys.stderr)
        return 1
    # [TBD] sector header decode once the format tables are confirmed
    return 0


if __name__ == '__main__':
    sys.exit(main())
