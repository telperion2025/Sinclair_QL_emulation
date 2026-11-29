"""mdvtool: inspect / build / repair .mdv microdrive cartridge images.

    python3 -m ql.tools.mdvtool info cart.mdv
    python3 -m ql.tools.mdvtool create cart.mdv
    python3 -m ql.tools.mdvtool repair in.mdv [out.mdv]

The .mdv format is a raw 686-byte-sector stream, 255 sectors,
174,930 bytes [C: sQLux mdv.c + Minerva md/formt.asm; see
docs/ql/mdv-format.md].
"""

import argparse
import sys

from ql.sys.mdv import (IMAGE_BYTES, SECTOR_BYTES, SECTORS,
                        MicrodriveCartridge, repair_image)


def main(argv=None):
    ap = argparse.ArgumentParser(description='QL microdrive image tool')
    ap.add_argument('command', choices=['info', 'create', 'repair'])
    ap.add_argument('path')
    ap.add_argument('out', nargs='?', help='repair: output path (default: in place)')
    args = ap.parse_args(argv)

    if args.command == 'repair':
        with open(args.path, 'rb') as f:
            data = f.read()
        fixed_data, n = repair_image(data)
        out = args.out or args.path
        with open(out, 'wb') as f:
            f.write(fixed_data)
        print('repaired %s -> %s: %d/%d structured sectors rewritten '
              'to the ROM checksum law' % (args.path, out, n,
                                           len(data) // SECTOR_BYTES))
        return 0

    if args.command == 'create':
        with open(args.path, 'wb') as f:
            f.write(b'\x00' * IMAGE_BYTES)
        print('created %s (%d bytes, %d sectors x %d bytes)'
              % (args.path, IMAGE_BYTES, SECTORS, SECTOR_BYTES))
        return 0

    with open(args.path, 'rb') as f:
        data = f.read()
    if len(data) % SECTOR_BYTES or not 0 < len(data) // SECTOR_BYTES <= SECTORS:
        print('%s: %d bytes (expected a whole number of %d-byte '
              'sectors, at most %d)' % (args.path, len(data),
                                        SECTOR_BYTES, SECTORS),
              file=sys.stderr)
        return 1
    print('%s: %d bytes (%d sectors x %d bytes, full image is %d)'
          % (args.path, len(data), len(data) // SECTOR_BYTES,
             SECTOR_BYTES, IMAGE_BYTES))
    if len(data) != IMAGE_BYTES:
        print('note: short tape (accepted, sQLux short-tape law)')

    cart = MicrodriveCartridge(data)
    for n in range(cart.n_sectors):
        mv = cart.raw_sector(n)
        print('pos %3d: sector=%3d name=%-10s blk_ck=%s data_ck=%s'
              % (n, cart.sector_number(n), cart.medium_name(n),
                 'ok' if cart.blk_ck_ok(n) else 'BAD',
                 'ok' if cart.data_ck_ok(n) else 'BAD'))
    return 0


if __name__ == '__main__':
    sys.exit(main())
