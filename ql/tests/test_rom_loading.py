# Copyright (c) 2026 Andrew Christison. MIT licence, see LICENSE.
"""Fast stdlib tests for ROM loading and MD5 pinning.

No real ROM binary is needed: a synthetic image is temporarily pinned in
KNOWN_ROMS to exercise the verification path. A separate test checks the
real dumps only when they are present in the checkout.
"""
import base64
import contextlib
import io
import os
import tempfile
import unittest
from unittest.mock import patch

from ql.frontends import headless
from ql.sys.rom import (KNOWN_ROMS, ROM_SIZE, ROM_REGION, ROMError,
                        load_rom, md5_hex, rom_name, verify_rom)

ROOT = os.path.join(os.path.dirname(__file__), '..', '..')


def synthetic_image(size=ROM_SIZE):
    return bytes((i * 7 + 3) % 256 for i in range(size))


class RomLoadingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.image = synthetic_image()
        self.md5 = md5_hex(self.image)
        self.path = self.write('test.rom', self.image)

    def write(self, name, data):
        path = os.path.join(self.dir, name)
        with open(path, 'wb') as f:
            f.write(data)
        return path

    def test_known_md5_accepted(self):
        with patch.dict(KNOWN_ROMS, {'Synthetic': self.md5}):
            self.assertEqual(verify_rom(self.image), self.md5)
            self.assertEqual(rom_name(self.md5), 'Synthetic')
            data, md5 = load_rom(self.path, verify=True)
            self.assertEqual(data, self.image)
            self.assertEqual(md5, self.md5)

    def test_unknown_md5_rejected_unless_bypass(self):
        with patch.dict(KNOWN_ROMS, {'Known': md5_hex(b'other')}, clear=True):
            self.assertIsNone(rom_name(self.md5))
            with self.assertRaisesRegex(ROMError, 'unknown ROM MD5'):
                verify_rom(self.image)
            with self.assertRaisesRegex(ROMError, 'unknown ROM MD5'):
                load_rom(self.path, verify=True)
            # Explicit opt-outs, for experimental / un-pinned images.
            self.assertEqual(verify_rom(self.image, allow_unknown=True),
                             self.md5)
            data, md5 = load_rom(self.path, verify=True, allow_unknown=True)
            self.assertEqual((data, md5), (self.image, self.md5))
            # Old callers that do not ask for verification still work.
            self.assertEqual(load_rom(self.path)[1], self.md5)

    def test_wrong_hash_rejected(self):
        wrong = md5_hex(b'not this image')
        with self.assertRaisesRegex(ROMError, 'MD5 mismatch'):
            load_rom(self.path, expected_md5=wrong)
        with patch.dict(KNOWN_ROMS, {'Synthetic': self.md5}):
            with self.assertRaisesRegex(ROMError, 'MD5 mismatch'):
                load_rom(self.path, expected_md5=wrong, verify=True)
        with self.assertRaisesRegex(ROMError, 'MD5 mismatch'):
            verify_rom(self.image, expected_md5=wrong, allow_unknown=True)
        self.assertEqual(load_rom(self.path, expected_md5=self.md5)[1],
                         self.md5)

    def test_size_validation_rejected(self):
        short = self.write('short.rom', b'\x00' * 100)
        with self.assertRaisesRegex(ROMError, '0x4000 or 0xC000'):
            load_rom(short)
        with self.assertRaisesRegex(ROMError, '0x4000 or 0xC000'):
            verify_rom(b'\x00' * 100, allow_unknown=True)
        region = synthetic_image(ROM_REGION)
        region_md5 = md5_hex(region)
        with patch.dict(KNOWN_ROMS, {'Region': region_md5}):
            self.assertEqual(load_rom(self.write('region.rom', region),
                                      verify=True)[1], region_md5)

    def test_headless_uses_verification(self):
        with patch.dict(KNOWN_ROMS, {'Synthetic': self.md5}):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = headless.main(['--rom', self.path, '--frames', '0'])
            self.assertEqual(rc, 0)

        with patch.dict(KNOWN_ROMS, {}, clear=True):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = headless.main(['--rom', self.path, '--frames', '0'])
            self.assertEqual(rc, 2)
            self.assertIn('unknown ROM MD5', err.getvalue())

            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = headless.main(['--rom', self.path, '--frames', '0',
                                    '--allow-unknown-rom'])
            self.assertEqual(rc, 0)
            self.assertIn('warning: using unknown ROM', err.getvalue())

    def test_real_dumps_when_present(self):
        ipc_b64 = os.path.join(ROOT, 'resources', 'ipc8049.bin.b64')
        candidates = [
            ('PM', os.path.join(ROOT, 'resources', 'PM.ROM'), None),
            ('AH', os.path.join(ROOT, 'resources', 'ah.rom'), None),
            ('Minerva 1.97', os.path.join(ROOT, 'resources',
                                          'minerva197.rom'), None),
            ('Minerva 1.98a1', os.path.join(ROOT, 'roms',
                                            'Minerva_1.98a1.bin'), None),
            ('IPC 8049', ipc_b64, base64.b64decode),
        ]
        images = []
        for name, path, decoder in candidates:
            if not os.path.exists(path):
                continue
            with open(path, 'rb') as f:
                raw = f.read()
            images.append((name, decoder(raw) if decoder else raw))
        if not images:
            self.skipTest('no real ROM dumps in the checkout')

        for name, data in images:
            with self.subTest(rom=name):
                expected = KNOWN_ROMS[name]
                self.assertEqual(md5_hex(data), expected)
                self.assertEqual(verify_rom(data), expected)
                path = self.write(name.replace(' ', '_') + '.rom', data)
                self.assertEqual(load_rom(path, verify=True)[1], expected)


if __name__ == '__main__':
    unittest.main()
