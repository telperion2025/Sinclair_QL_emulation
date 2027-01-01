# Copyright (c) 2026 Andrew Christison. MIT licence, see LICENSE.
"""Tests for mdvtool sector extract/inject [S]."""

import contextlib
import io
import os
import tempfile
import unittest

from ql.sys.mdv import (DATA, DAT_CK, SECTOR_BYTES, ST_BAD, ST_FREE, ST_MAP,
                        MicrodriveCartridge, build_qdos_image, build_sector,
                        checksum, read_le16)
from ql.tools.mdvtool import main


class TestMdvTool(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.img = os.path.join(self.dir.name, 'cart.mdv')
        self.out = os.path.join(self.dir.name, 'sector.bin')
        # logical sector 7 lives at physical position 0 [C: scattered]
        sec = bytearray(build_sector(number=7, name='tool', file_no=3,
                                     block=2, data=b'hello'))
        self.image = bytes(sec) + build_sector(number=9, name='tool')
        with open(self.img, 'wb') as f:
            f.write(self.image)

    def run_tool(self, *args):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), \
                contextlib.redirect_stderr(buf):
            rc = main(list(args))
        return rc, buf.getvalue()

    def test_extract_data_payload(self):
        rc, out = self.run_tool('extract', self.img, '7', self.out)
        self.assertEqual(rc, 0)
        with open(self.out, 'rb') as f:
            payload = f.read()
        self.assertEqual(len(payload), DAT_CK - DATA)
        self.assertEqual(payload[:5], b'hello')
        self.assertIn('pos 0', out)

    def test_extract_raw_sector(self):
        rc, _ = self.run_tool('extract', self.img, '7', self.out, '--raw')
        self.assertEqual(rc, 0)
        with open(self.out, 'rb') as f:
            self.assertEqual(f.read(), self.image[:SECTOR_BYTES])

    def test_extract_by_position(self):
        rc, _ = self.run_tool('extract', self.img, '1', self.out,
                              '--position')
        self.assertEqual(rc, 0)
        with open(self.out, 'rb') as f:
            payload = f.read()
        self.assertEqual(payload[:5], b'\x00\x00\x00\x00\x00')

    def test_inject_updates_data_checksum(self):
        with open(self.out, 'wb') as f:
            f.write(b'new data')
        rc, _ = self.run_tool('inject', self.img, '7', self.out)
        self.assertEqual(rc, 0)
        with open(self.img, 'rb') as f:
            cart = MicrodriveCartridge(f.read())
        self.assertEqual(cart.data_block(0)[:8], b'new data')
        self.assertTrue(cart.data_ck_ok(0))
        want = checksum(b'new data'.ljust(DAT_CK - DATA, b'\x00'))
        self.assertEqual(read_le16(cart.data, DAT_CK), want)

    def test_inject_raw_replaces_whole_sector(self):
        raw = bytearray(build_sector(number=7, name='raw', file_no=8,
                                     data=b'raw data'))
        raw[DATA] = 0x5A
        with open(self.out, 'wb') as f:
            f.write(raw)
        rc, _ = self.run_tool('inject', self.img, '7', self.out, '--raw')
        self.assertEqual(rc, 0)
        with open(self.img, 'rb') as f:
            cart = MicrodriveCartridge(f.read())
        self.assertEqual(cart.raw_sector(0)[DATA], 0x5A)
        self.assertEqual(cart.medium_name(0), 'raw')

    def test_unknown_sector_reports_error(self):
        rc, out = self.run_tool('extract', self.img, '99', self.out)
        self.assertEqual(rc, 1)
        self.assertIn('no sector numbered 99', out)


class TestBuildQdosImage(unittest.TestCase):
    """The synthetic QDOS image must mark sectors beyond the medium's
    capacity st_bad, never st_free: a real FORMAT marks unseen sectors
    $ff [C md/formt.asm chk_bad], and the ROM's new_sect scans the map
    DOWN from entry 254 (dd/mdvbu.asm look_top), so a phantom free
    entry beyond the tape made SAVE allocate a nonexistent sector and
    the gap server's map fail counter run to err_fe."""

    def _map_words(self, img):
        sec0 = img[:SECTOR_BYTES]
        return [(sec0[DATA + 2 * i], sec0[DATA + 2 * i + 1])
                for i in range(256)]

    def test_map_marks_beyond_capacity_bad(self):
        img = build_qdos_image(name='testmdv',
                              files=[('prog', b'hello' + b'\x00' * 80)],
                              n_sectors=12)
        words = self._map_words(img)
        self.assertEqual(words[0][0], ST_MAP)
        self.assertEqual(words[1], (0, 0))
        self.assertEqual(words[2], (1, 0))          # prog = file 1
        self.assertTrue(all(w[0] == ST_FREE for w in words[3:12]))
        self.assertTrue(all(w[0] == ST_BAD for w in words[12:]))

    def test_map_free_tail_follows_n_sectors(self):
        img = build_qdos_image(name='t', files=[], n_sectors=5)
        words = self._map_words(img)
        self.assertTrue(all(w[0] == ST_FREE for w in words[2:5]))
        self.assertTrue(all(w[0] == ST_BAD for w in words[5:]))


if __name__ == '__main__':
    unittest.main()
