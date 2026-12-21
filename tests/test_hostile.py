# SPDX-License-Identifier: GPL-2.0-only
"""hostile.py: the variants and mutate (from winbcachefs bd3971c scripts/corpus/test_hostile.py)."""

import os
import random
import tempfile
import unittest

from support import BLOCK, SIZE, USED, image
from bti import hostile


class Variants(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.img = os.path.join(self.dir.name, "a.img")
        image(self.img)

    def test_eight_truncations_and_24_flips_in_used_blocks(self):
        v = list(hostile.variants(self.img, random.Random(1)))
        self.assertEqual(len(v), 32)
        self.assertEqual([h for _, h in v[:8]], [("truncate", n) for n in
                                                (0, 511, 4096, 8191, 65536, 1 << 20, SIZE // 2, SIZE - 512)])
        for name, (how, bits) in v[8:]:
            self.assertEqual(how, "flip")
            self.assertIn(len(bits), (1, 4, 32))
            self.assertEqual({b // 8 // BLOCK for b in bits}, {int(name.split("block")[1])})
            self.assertIn(int(name.split("block")[1]), USED)
        self.assertEqual(v, list(hostile.variants(self.img, random.Random(1))))

    def test_mutate_flips_exactly_the_bits(self):
        dst = os.path.join(self.dir.name, "v.img")
        hostile.mutate(self.img, dst, ("flip", [0, 3, 9 * BLOCK * 8 + 7]))
        with open(self.img, "rb") as f:
            a = f.read()
        with open(dst, "rb") as f:
            b = f.read()
        self.assertEqual([(i, a[i] ^ b[i]) for i in range(SIZE) if a[i] != b[i]], [(0, 0b1001), (9 * BLOCK, 0x80)])
        hostile.mutate(self.img, dst, ("truncate", 511))
        self.assertEqual(os.path.getsize(dst), 511)

    def test_the_seed_is_winbcachefs_s_hostile_one(self):
        self.assertEqual(hostile.seed("v1.40-plain"), "20261206:v1.40-plain")

    def test_a_listing_is_a_prefix_of_the_variants(self):
        every = list(hostile.variants(self.img, random.Random("s")))
        self.assertEqual(hostile.listing(self.img, "s"), every)
        self.assertEqual(hostile.listing(self.img, "s", 10), every[:10])
        self.assertEqual(hostile.listing(self.img, "s", 0), [])

    def test_a_line(self):
        self.assertEqual(hostile.line("truncate-0", ("truncate", 0)), "truncate-0\ttruncate\t0\n")
        self.assertEqual(hostile.line("flip-00-block5", ("flip", [1, 2])), "flip-00-block5\tflip\t1,2\n")


if __name__ == "__main__":
    unittest.main()
