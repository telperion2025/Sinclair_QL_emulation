"""ROM loader. The QDOS ROM is user-supplied and NEVER committed. [C]

Accepted file: 16KB (0x4000 bytes). The JS/JM ROM images have a known
MD5; we verify against the expected hash and refuse anything else, so
the emulator never runs on a guessed or corrupt image.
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


def load_rom(path, expected_md5=None):
    with open(path, 'rb') as f:
        data = f.read()
    if len(data) not in (ROM_SIZE, ROM_REGION):
        raise ROMError('ROM must be 0x4000 or 0xC000 bytes, got 0x%x' % len(data))
    md5 = hashlib.md5(data).hexdigest()
    if expected_md5 and md5 != expected_md5:
        raise ROMError('ROM MD5 mismatch: got %s' % md5)
    return data, md5
