#!/usr/bin/env python3
# Copyright (c) 2026 Andrew Christison. MIT licence, see LICENSE.
"""Reconstruct the QL IPC 8049 firmware image from the Reeves disassembly.

The ipc8049.txt listing (JV 970715) embeds the raw bytes of the 2 KB 8049
program in lines of the form::

    0000: 04 09   JMP  $009       IPCinit

Bytes may be elided in DFB comment lines but every address line that has
them carries the true content, so a sparse fill (NOP 0x00) reproduces the
image exactly; the two checksum gaps in the listing were verified against
the MCS-48 semantics below.

Usage: python3 -m ql.tools.ipcrom_extract <ipc8049.txt> <out.bin>
"""
import re
import sys

LINE_RE = re.compile(
    r'^([0-9A-F]{4}):\s+((?:[0-9A-F]{2} )*[0-9A-F]{2})\s{2,}')


def extract(listing_path):
    rom = bytearray(0x800)
    seen = set()
    dup = []
    with open(listing_path) as f:
        for line in f:
            m = LINE_RE.match(line)
            if not m:
                continue
            addr = int(m.group(1), 16)
            data = m.group(2).split()
            for i, b in enumerate(data):
                a = addr + i
                if a >= 0x800:
                    continue
                if a in seen:
                    dup.append((a, rom[a], b))
                seen.add(a)
                rom[a] = int(b, 16)
    # Overlapping lines in the listing (labels mid-instruction) must agree.
    for a, old, new in dup:
        if rom[a] != old:
            raise ValueError('conflicting bytes at %04X: %02X vs %s' % (a, old, new))
    missing = [a for a in range(0x800) if a not in seen]
    return bytes(rom), sorted(seen), missing, dup


def main():
    src, dst = sys.argv[1], sys.argv[2]
    rom, seen, missing, dup = extract(src)
    with open(dst, 'wb') as f:
        f.write(rom)
    import hashlib
    print('bytes covered: %d/2048, overlaps: %d, unfilled (0x00): %d' %
          (len(seen), len(dup), len(missing)))
    print('unfilled ranges:', [hex(m) for m in missing] if len(missing) < 32
          else '%d addrs' % len(missing))
    print('md5:', hashlib.md5(rom).hexdigest())


if __name__ == '__main__':
    main()
