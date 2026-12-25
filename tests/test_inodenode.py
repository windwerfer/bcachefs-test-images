# SPDX-License-Identifier: GPL-2.0-only
"""inodenode.py: the node found in the engine's texts, and the one bit changed."""

import os
import tempfile
import unittest

from support import NODE_AT, NODE_SECTORS, NODE_SEED, node_bytes, node_texts
from bti import inodenode


class Find(unittest.TestCase):
    def find(self, directory=b"many/d07", **changed):
        texts = {k: v.encode() for k, v in node_texts(**changed).items()}
        return inodenode.find(directory, *(texts[k] for k in (
            "list -b dirents", "list -b inodes", "list -b inodes -m nodes", "show-super")))

    def test_the_node_and_all_paths_in_it(self):
        self.assertEqual(self.find(), (NODE_AT, NODE_SECTORS * 512, NODE_SEED,
                                       [b"many/d07", b"many/d07/f x", b"many/d07/f00.txt"]))

    def test_what_is_refused(self):
        directory = (20000, 0o40755, "dir", 5)
        for name, changed, why in (
                (b"many/d08", {}, "not found"),
                (b"many/d06", {}, "not a directory of mode 0755"),
                (b"many/d07/f00.txt", {}, "not a directory of mode 0755"),
                (b"many/d07", {"last": (directory, (30001, 0o100644, "reg", 9))}, "leads to: \\[30001\\]")):
            with self.subTest(name=name, why=why), self.assertRaisesRegex(ValueError, why):
                self.find(name, **changed)

    def test_one_node_is_too_few(self):
        texts = {k: v.encode() for k, v in node_texts().items()}
        nodes = texts["list -b inodes -m nodes"]
        with self.assertRaisesRegex(ValueError, "in 1 nodes"):
            inodenode.find(b"many/d07", texts["list -b dirents"], texts["list -b inodes"],
                           nodes[nodes.index(b"u64s", 1):], texts["show-super"])


class Damage(unittest.TestCase):
    def change(self, node):
        with tempfile.TemporaryDirectory() as d:
            img = os.path.join(d, "x.img")
            with open(img, "wb") as f:
                f.write(bytes(4096) + node)
            inodenode.damage(img, 4096, len(node), NODE_SEED)
            with open(img, "rb") as f:
                return f.read()[4096:]

    def test_one_bit_of_the_last_copy_is_changed(self):
        self.assertEqual(self.change(node_bytes()), node_bytes(0o40754))

    def test_another_mode_is_refused(self):
        with self.assertRaisesRegex(ValueError, "is not in the node"):
            self.change(node_bytes(0o40700))
        with self.assertRaisesRegex(ValueError, "is not in the node"):
            self.change(bytes(1536))


if __name__ == "__main__":
    unittest.main()
