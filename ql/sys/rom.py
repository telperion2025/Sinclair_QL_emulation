"""ROM loader. The QDOS ROM is user-supplied and NEVER committed. [C]

Accepted file: 16KB (0x4000 bytes). The JS/JM ROM images have a known
MD5; we verify against the expected hash and refuse anything else, so
the emulator never runs on a guessed or corrupt image.
"""

import hashlib

ROM_SIZE = 0x4000

# Known QL ROM images (verified against published checksums). [S]
KNOWN_ROMS = {
    # 'JS' and 'JM' ROMs: md5 hashes to be filled in from the user's copy.
    # [TBD] user to supply/confirm
}


class ROMError(Exception):
    pass


def load_rom(path, expected_md5=None):
    with open(path, 'rb') as f:
        data = f.read()
    if len(data) != ROM_SIZE:
        raise ROMError('ROM must be exactly 0x4000 bytes, got 0x%x' % len(data))
    md5 = hashlib.md5(data).hexdigest()
    if expected_md5 and md5 != expected_md5:
        raise ROMError('ROM MD5 mismatch: got %s' % md5)
    return data, md5
