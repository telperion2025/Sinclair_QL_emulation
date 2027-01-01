# Copyright (c) 2026 Andrew Christison. MIT licence, see LICENSE.
"""mdvtool: inspect / build / repair / extract / inject .mdv images.

    python3 -m ql.tools.mdvtool info cart.mdv
    python3 -m ql.tools.mdvtool create cart.mdv
    python3 -m ql.tools.mdvtool repair in.mdv [out.mdv]
    python3 -m ql.tools.mdvtool extract cart.mdv SECTOR [out.bin] [--raw] [--position]
    python3 -m ql.tools.mdvtool inject cart.mdv SECTOR in.bin [--raw] [--position]

The .mdv format is a raw 686-byte-sector stream, 255 sectors,
174,930 bytes [C: sQLux mdv.c + Minerva md/formt.asm; see
docs/ql/mdv-format.md]. Sector numbers in headers are SCATTERED, so
SECTOR is a LOGICAL sector number by default; --position addresses the
physical tape position instead. By default extract/inject move the 512
data bytes and keep the sector header/preambles intact; --raw moves all
686 bytes verbatim.
"""

import argparse
import sys

from ql.sys.mdv import (DATA, DAT_CK, IMAGE_BYTES, SECTOR_BYTES, SECTORS,
                        MicrodriveCartridge, checksum, repair_image,
                        store_le16)


def _read_image(path):
    with open(path, 'rb') as f:
        return f.read()


def _write_image(path, data):
    with open(path, 'wb') as f:
        f.write(data)


def _sector_position(cart, spec, by_position):
    """Resolve a CLI sector argument to a tape position."""
    if by_position:
        pos = int(spec, 0)
        if not 0 <= pos < cart.n_sectors:
            raise ValueError('tape position %d out of 0..%d'
                             % (pos, cart.n_sectors - 1))
        return pos
    number = int(spec, 0)
    pos = cart.sector_at(number)
    if pos is None:
        raise ValueError('no sector numbered %d on this cartridge' % number)
    return pos


def _info(path, data):
    if len(data) % SECTOR_BYTES or not 0 < len(data) // SECTOR_BYTES <= SECTORS:
        print('%s: %d bytes (expected a whole number of %d-byte '
              'sectors, at most %d)' % (path, len(data), SECTOR_BYTES, SECTORS),
              file=sys.stderr)
        return 1
    print('%s: %d bytes (%d sectors x %d bytes, full image is %d)'
          % (path, len(data), len(data) // SECTOR_BYTES,
             SECTOR_BYTES, IMAGE_BYTES))
    if len(data) != IMAGE_BYTES:
        print('note: short tape (accepted, sQLux short-tape law)')

    cart = MicrodriveCartridge(data)
    for n in range(cart.n_sectors):
        mv = cart.raw_sector(n)
        print('pos %3d: sector=%3d name=%-10s hdr_ck=%s blk_ck=%s data_ck=%s'
              % (n, cart.sector_number(n), cart.medium_name(n),
                 'ok' if cart.hdr_ck_ok(n) else 'BAD',
                 'ok' if cart.blk_ck_ok(n) else 'BAD',
                 'ok' if cart.data_ck_ok(n) else 'BAD'))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description='QL microdrive image tool')
    ap.add_argument('command', choices=['info', 'create', 'repair',
                                        'extract', 'inject'])
    ap.add_argument('path', help='.mdv image (or output path for create)')
    ap.add_argument('arg', nargs='?',
                    help='repair: output path; extract: sector; inject: sector')
    ap.add_argument('out', nargs='?',
                    help='extract: output file; inject: input file')
    ap.add_argument('--position', action='store_true',
                    help='sector argument is a physical tape position')
    ap.add_argument('--raw', action='store_true',
                    help='extract/inject the whole 686-byte sector')
    args = ap.parse_args(argv)

    if args.command == 'create':
        _write_image(args.path, b'\x00' * IMAGE_BYTES)
        print('created %s (%d bytes, %d sectors x %d bytes)'
              % (args.path, IMAGE_BYTES, SECTORS, SECTOR_BYTES))
        return 0

    data = _read_image(args.path)

    if args.command == 'repair':
        out = args.arg or args.path
        fixed_data, n = repair_image(data)
        _write_image(out, fixed_data)
        print('repaired %s -> %s: %d/%d structured sectors rewritten '
              'to the ROM checksum law' % (args.path, out, n,
                                           len(data) // SECTOR_BYTES))
        return 0

    if args.command == 'info':
        return _info(args.path, data)

    if len(data) % SECTOR_BYTES or not 0 < len(data) // SECTOR_BYTES <= SECTORS:
        print('%s: invalid .mdv image size %d' % (args.path, len(data)),
              file=sys.stderr)
        return 1
    cart = MicrodriveCartridge(data)
    if args.arg is None:
        print('extract/inject need a sector number', file=sys.stderr)
        return 2
    try:
        pos = _sector_position(cart, args.arg, args.position)
    except ValueError as exc:
        print('%s: %s' % (args.path, exc), file=sys.stderr)
        return 1
    off = pos * SECTOR_BYTES
    lo = off if args.raw else off + DATA
    hi = off + SECTOR_BYTES if args.raw else off + DAT_CK

    if args.command == 'extract':
        out = args.out or ('pos%d%s.bin' % (pos, '-raw' if args.raw else ''))
        _write_image(out, data[lo:hi])
        print('extracted %s sector %d (pos %d, %d bytes) -> %s'
              % (args.path, int(args.arg, 0), pos, hi - lo, out))
        return 0

    # inject
    if args.out is None:
        print('inject needs an input file', file=sys.stderr)
        return 2
    payload = _read_image(args.out)
    img = bytearray(data)
    if args.raw:
        payload = bytes(payload).ljust(SECTOR_BYTES, b'\x00')[:SECTOR_BYTES]
        img[off:off + SECTOR_BYTES] = payload
    else:
        payload = bytes(payload).ljust(DAT_CK - DATA, b'\x00')[:DAT_CK - DATA]
        img[lo:hi] = payload
        store_le16(img, off + DAT_CK, checksum(payload))
    _write_image(args.path, img)
    print('injected %d bytes into %s sector %d (pos %d, %s)'
          % (len(payload), args.path, int(args.arg, 0), pos,
             'raw' if args.raw else 'data + checksum'))
    return 0


if __name__ == '__main__':
    sys.exit(main())
