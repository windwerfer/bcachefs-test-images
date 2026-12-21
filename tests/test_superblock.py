# SPDX-License-Identifier: GPL-2.0-only
"""superblock.py on synthetic superblocks (from winbcachefs bd3971c scripts/corpus/test_tools.py)."""

import os
import struct
import tempfile
import unittest

from support import COPIES, sb, sb_bytes


class SuperblockFile(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.img = os.path.join(self.dir.name, "sb.img")

    def write(self, d):
        with open(self.img, "wb") as f:
            f.write(d)

    def read(self):
        with open(self.img, "rb") as f:
            return f.read()

    def assert_each_copy(self, check):
        d = self.read()
        for o in (s * 512 for s in COPIES):
            self.assertEqual(struct.unpack_from("<I", d, o)[0], sb.checksum(d, o))
            self.assertEqual(d[o + 4:o + sb.SB_VERSION], bytes(12))
            check(d, o)

    def test_crc32c_is_castagnoli(self):
        self.assertEqual(sb.crc32c(b"123456789"), 0xE3069283)
        self.assertEqual(sb.crc32c(b""), 0)

    def test_the_layout_and_the_fields(self):
        d = sb_bytes()
        self.assertEqual(sb.offsets(d), [4096, 1 << 20])
        self.assertEqual(sb.length(d, 4096), sb.SB_FIELDS + 32)
        self.assertEqual(sb.csum_type(d, 4096), sb.CSUM_CRC32C_NONZERO)
        self.write(d)
        self.assertEqual(sb.fields(self.img), {"version": 1044, "version_min": 1044, "clean": 1,
                                               "features": 0, "features_hi": 0})

    def test_a_layout_of_no_copies_is_refused(self):
        for nr in (0, 62):
            with self.assertRaisesRegex(ValueError, "lists %d copies" % nr):
                sb.offsets(sb_bytes(nr=nr))

    def test_set_version_rewrites_every_copy(self):
        self.write(sb_bytes())
        sb.set_version(self.img, 1, 40)
        self.assert_each_copy(lambda d, o: self.assertEqual(
            struct.unpack_from("<HH", d, o + sb.SB_VERSION), (1 << 10 | 40,) * 2))

    def test_set_version_incompat_keeps_the_low_flags(self):
        self.write(sb_bytes())
        sb.set_version_incompat(self.img, 1, 33)
        v = 1 << 10 | 33
        self.assert_each_copy(lambda d, o: self.assertEqual(
            struct.unpack_from("<Q", d, o + sb.SB_FLAGS5)[0], 0x1234 | v << 32 | v << 48))
        self.assertEqual(sb.fields(self.img)["version"], v)

    def test_clear_clean_leaves_the_checksum_type(self):
        self.write(sb_bytes())
        sb.clear_clean(self.img)
        self.assert_each_copy(lambda d, o: self.assertEqual(
            struct.unpack_from("<Q", d, o + sb.SB_FLAGS0)[0], sb.CSUM_CRC32C_NONZERO << 2))
        self.assertEqual(sb.fields(self.img)["clean"], 0)

    def test_set_feature_in_either_word(self):
        self.write(sb_bytes())
        sb.set_feature(self.img, 3)
        sb.set_feature(self.img, 70)
        f = sb.fields(self.img)
        self.assertEqual((f["features"], f["features_hi"]), (1 << 3, 1 << 6))
        self.assert_each_copy(lambda d, o: None)

    def test_set_scrypt_n_finds_the_crypt_field(self):
        self.write(sb_bytes())
        sb.set_scrypt_n(self.img, 14)
        self.assert_each_copy(lambda d, o: self.assertEqual(
            struct.unpack_from("<H", d, o + sb.SB_FIELDS + 16 + sb.CRYPT_KDF_FLAGS)[0], 14))

    def test_no_crypt_field_is_refused_and_nothing_is_written(self):
        d = sb_bytes(crypt=False)
        self.write(d)
        with self.assertRaisesRegex(ValueError, "no crypt field in the superblock at 4096"):
            sb.set_scrypt_n(self.img, 14)
        self.assertEqual(self.read(), d)

    def test_a_field_of_length_zero_ends_the_search(self):
        d = sb_bytes(crypt=False)
        for o in (s * 512 for s in COPIES):
            struct.pack_into("<I", d, o + sb.SB_FIELDS, 0)
            struct.pack_into("<I", d, o, sb.checksum(d, o))
        self.write(d)
        with self.assertRaisesRegex(ValueError, "no crypt field"):
            sb.set_scrypt_n(self.img, 14)

    def test_a_bad_checksum_or_another_type_is_refused(self):
        bad = sb_bytes()
        bad[(1 << 20) + 600] ^= 1  # inside the second copy
        for d in (bad, sb_bytes(csum=2)):
            self.write(d)
            with self.assertRaisesRegex(ValueError, "not a crc32c one this can rewrite"):
                sb.clear_clean(self.img)
            self.assertEqual(self.read(), d)


if __name__ == "__main__":
    unittest.main()
