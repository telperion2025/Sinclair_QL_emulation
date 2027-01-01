# Copyright (c) 2026 Andrew Christison. MIT licence, see LICENSE.
"""ROM loading and MD5 verification.

QL ROM images are 0x4000 bytes (16KB), or 0xC000 bytes for full-region
preservation dumps; the reconstructed IPC 8049 firmware is a pinned
0x800-byte image. Images whose MD5 is listed in KNOWN_ROMS are accepted
automatically. Any other digest is rejected with ROMError unless the
caller explicitly opts out: load_rom(..., allow_unknown=True) /
verify_rom(..., allow_unknown=True), or --allow-unknown-rom on the CLI.
That opt-out exists for un-pinned/experimental dumps in resources/.

load_rom(path, expected_md5=None) keeps its original contract: read the
file, validate the size, and compare only an explicitly supplied MD5.
Pass verify=True (as both frontends do) to check the image against
KNOWN_ROMS, or call verify_rom(data) directly for bytes already in memory.
"""

import hashlib

ROM_SIZE = 0x4000
ROM_REGION = 0xC000                # 48KB full-region preservation dumps

# Known QL ROM images, MD5-verified on load. [C] computed from the
# user-supplied dumps in the resources collection (2026-11-27), except
# Minerva 1.98a1 whose md5 matches the GPL bundle in SinclairQL/sQLux
# (roms/Minerva_1.98a1.bin, git blob sha b1d40c54...).
# NOTE: exactly ONE KNOWN_ROMS binding lives in this module. An earlier
# second "KNOWN_ROMS = {}" block shadowed this populated dict (Python
# executes both module-level assignments, and the empty one wins);
# removed 2026-11-27 after fetch-back verification caught it.
KNOWN_ROMS = {
    'PM':  'd70d5ade866aba340d19a815ccd18886',   # QDOS 1.02 / PM
    'AH':  'e162fceef4e435a94cc5476c7785b1e3',   # Sinclair AH
    'Minerva 1.97': 'fe775ffe55f4601c90f893a0a179913a',
    'Minerva 1.98a1': '42b8fbd18b0efe5b6c6072929887b053',  # GPL (sQLux)
    'IPC 8049': '8087905dd78bcd32c09472e5d1f51ba1',  # reconstructed from
                 # the JV 970715 Reeves disassembly via ipcrom_extract.py;
                 # tail $7F0-$7FF unlisted padding (never executed)
}   # JM / JS md5s: still to be pinned when a dump is supplied


class ROMError(Exception):
    pass


def md5_hex(data):
    """Return the MD5 hex digest of *data*."""
    return hashlib.md5(data).hexdigest()


def rom_name(md5):
    """Return the KNOWN_ROMS label for *md5*, or None if it is unknown."""
    for name, digest in KNOWN_ROMS.items():
        if digest == md5:
            return name
    return None


def _check_size(data):
    """Validate ROM image length (the pinned 0x800 IPC dump is exempt)."""
    if len(data) in (ROM_SIZE, ROM_REGION):
        return
    if md5_hex(data) == KNOWN_ROMS.get('IPC 8049'):
        return
    raise ROMError('ROM must be 0x4000 or 0xC000 bytes, got 0x%x' % len(data))


def verify_rom(data, expected_md5=None, allow_unknown=False):
    """Verify a ROM image against KNOWN_ROMS and return its MD5 digest.

    *expected_md5*, when given, must also match exactly (this preserves
    the old caller-supplied-hash check). A digest absent from KNOWN_ROMS
    raises ROMError unless *allow_unknown* is True. Image size is checked
    here as well so callers with in-memory bytes get the same validation
    as load_rom().
    """
    _check_size(data)
    md5 = md5_hex(data)
    if expected_md5 and md5 != expected_md5:
        raise ROMError('ROM MD5 mismatch: got %s, expected %s'
                       % (md5, expected_md5))
    if rom_name(md5) is None and not allow_unknown:
        raise ROMError('unknown ROM MD5 %s (not in KNOWN_ROMS; '
                       'use --allow-unknown-rom to try it anyway)' % md5)
    return md5


def load_rom(path, expected_md5=None, verify=False, allow_unknown=False):
    """Read *path* and return (data, md5).

    Backwards compatible with load_rom(path, expected_md5). With
    verify=True the digest is also checked against KNOWN_ROMS; set
    allow_unknown=True to accept an experimental image instead of raising.
    """
    with open(path, 'rb') as f:
        data = f.read()
    md5 = md5_hex(data)
    _check_size(data)
    if expected_md5 and md5 != expected_md5:
        raise ROMError('ROM MD5 mismatch: got %s, expected %s'
                       % (md5, expected_md5))
    if verify:
        verify_rom(data, allow_unknown=allow_unknown)
    return data, md5
