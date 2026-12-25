# SPDX-License-Identifier: GPL-2.0-only
"""rows.py: the rows, the refusal and damaged rows, the profiles."""

import os
import re
import tempfile
import unittest
from unittest import mock

from support import sb_bytes
from bti import manifest, rows, superblock, trees


class Rows(unittest.TestCase):
    def test_the_counts_of_winbcachefs(self):
        self.assertEqual((len(rows.WINDI_ROWS), len(rows.DEVICE_ROWS), len(rows.REFUSALS), len(rows.WINDI_DAMAGED)),
                         (20, 11, 7, 3))
        self.assertEqual(len(rows.profile_rows("windi-full")), 20 + 7 + 3)

    def test_one_namespace(self):
        names = rows.names()
        self.assertEqual(len(names), len(set(names)))

    def test_r_refuses_a_field_it_does_not_have(self):
        with self.assertRaisesRegex(TypeError, "no such field export"):
            rows.R("plain", export=False)

    def test_each_kind_fixture_and_pattern_exists(self):
        for name, spec in rows.SPECS.items():
            with self.subTest(row=name):
                self.assertIn(spec["kind"], trees.GENERATORS)
                self.assertIn(spec["fixture"], (None,) + tuple(trees.OPS))
                self.assertEqual(spec["empty"], spec["kind"] == "empty")
                self.assertGreaterEqual(spec["devices"], 1)
                for pattern in spec["extents"] + [p for _, p in spec["btree_keys"]]:
                    re.compile(pattern)
                if spec["tree"]:
                    self.assertNotIn(spec["tree"], rows.REFUSALS)

    def test_rows_that_share_a_tree_share_its_kind_and_ops(self):
        seen = {}
        for name, spec in rows.SPECS.items():
            want = seen.setdefault(rows.tree_of(name), (spec["kind"], spec["fixture"]))
            self.assertEqual((spec["kind"], spec["fixture"]), want, name)

    def test_device_rows_are_trees_only(self):
        self.assertTrue(all(s["device"] for s in rows.DEVICE_ROWS.values()))
        self.assertFalse(any(s["device"] for s in rows.ROWS.values()))
        self.assertEqual(rows.needs("dev-plain"), [])

    def test_needs(self):
        self.assertEqual(rows.needs("v1.40-plain"), ["bcachefs"])
        self.assertEqual(rows.needs("compress-lz4"), ["bcachefs", "writer"])
        self.assertEqual(rows.needs("snapshots"), ["bcachefs", "fixture"])
        self.assertEqual(rows.needs("drop-subvol"), ["bcachefs", "fixture"])
        self.assertEqual(rows.needs("scrypt-huge"), ["bcachefs"])


    def test_the_android_rows(self):
        """Their consumer's fixed UUID and labels, and only the kinds its manifests can hold."""
        self.assertEqual(list(rows.ANDROID_ROWS), ["smoke", "smoke-zstd", "smoke-encrypted", "smoke-many",
                                                   "usb-stick"])
        self.assertEqual({r: s["fmt"][1] for r, s in rows.ANDROID_ROWS.items()}, {
            "smoke": "--fs_label=abfs-smoke", "smoke-zstd": "--fs_label=abfs-compressed",
            "smoke-encrypted": "--fs_label=abfs-encrypted", "smoke-many": "--fs_label=abfs-many",
            "usb-stick": "--fs_label=abfs-usb-stick"})
        for row, spec in rows.ANDROID_ROWS.items():
            self.assertEqual(spec["fmt"][0], "--uuid=8a3c1e52-6b0d-4c3f-9f1e-0123456789ab")
            self.assertEqual(rows.needs(row), ["bcachefs"])
        self.assertEqual(rows.ROWS["usb-stick"]["size"], 256 << 20)

    def test_passphrases(self):
        self.assertEqual(rows.passphrase("smoke"), b"")
        self.assertEqual(rows.passphrase("smoke-encrypted"), b"androidbcachefs test passphrase\n")
        for row in ("encrypted", "scrypt-huge"):  # a refusal row has its base's
            self.assertEqual(rows.passphrase(row), b"test-only passphrase\n")
        for row, spec in rows.SPECS.items():  # neither means anything on a row that is not locked
            self.assertTrue(spec["locked"] or not (spec["clear_key"] or spec["passphrase"]), row)
            self.assertFalse(spec["clear_key"] and spec["devices"] > 1, row)


class Refusals(unittest.TestCase):
    def test_each_base_is_a_row_and_each_change_a_superblock_function(self):
        for name, (base, function, args) in rows.REFUSALS.items():
            self.assertIn(base, rows.ROWS, name)
            self.assertTrue(callable(getattr(superblock, function)), name)
            self.assertEqual(rows.base_of(name), base)

    def test_scrypt_huge_changes_an_encrypted_row(self):
        self.assertTrue(rows.ROWS[rows.REFUSALS["scrypt-huge"][0]]["locked"])

    def test_each_change_applies_to_a_superblock(self):
        with tempfile.TemporaryDirectory() as d:
            img = os.path.join(d, "x.img")
            for name in rows.REFUSALS:
                with open(img, "wb") as f:
                    f.write(sb_bytes())
                rows.change_refusal(name, img)
                with self.subTest(refusal=name), open(img, "rb") as f:
                    self.assertNotEqual(f.read(), bytes(sb_bytes()))
            with open(img, "wb") as f:
                f.write(sb_bytes())
            rows.change_refusal("future-minor-ok", img)
            self.assertEqual(superblock.fields(img)["version"], 1 << 10 | 99)

    def test_the_change_is_called_as_written(self):
        with mock.patch.object(superblock, "set_feature") as set_feature:
            rows.change_refusal("unknown-incompat-hi", "x.img")
        set_feature.assert_called_once_with("x.img", 64)
        self.assertEqual(rows.refusal_change_text("future-major"), "set_version 2 0")


class Damaged(unittest.TestCase):
    def test_the_op_is_named_for_the_row_and_the_base_has_subvolumes(self):
        for name, (base, ops) in rows.WINDI_DAMAGED.items():
            self.assertEqual(ops.split()[0], name)
            self.assertNotIn("\n", ops)
            self.assertTrue(rows.ROWS[base]["fixture"], name)

    def test_damaged_dirent_is_beside_healthy_entries(self):
        base, ops = rows.DAMAGED["damaged-dirent"]
        self.assertEqual((base, ops), ("smoke-mixed", "dangling-dirent /mixed/ghost 999999"))
        m = manifest.read_manifest(os.path.join(rows.MANIFESTS, "smoke-mixed.tsv"))
        self.assertNotIn(b"mixed/ghost", m)
        lines = rows.damaged_text("damaged-dirent", m).splitlines()
        self.assertEqual(lines, ["# path\tstate (bytes as \\xHH)"] + [
            "mixed/file-%d.txt\thealthy" % i for i in range(8)] + [
            "mixed/ghost\tdamaged", "mixed/large-300k.bin\thealthy", "mixed/link\thealthy", "mixed/sub\thealthy"])

    def test_the_damaged_path_and_its_neighbours_are_escaped(self):
        m = {p: {} for p in (b"a b", b"a b/c\xff", b"a b/d", b"a b/d/below", b"other")}
        with mock.patch.dict(rows.DAMAGED, x=("smoke", "dangling-dirent /a\\x20b/c\\x20 999999")):
            self.assertEqual(rows.damaged_text("x", m).splitlines()[1:],
                             ["a\\x20b/c\\x20\tdamaged", "a\\x20b/c\\xff\thealthy", "a\\x20b/d\thealthy"])


class Trust(unittest.TestCase):
    """The rows whose directories, inodes and data do not agree."""
    def test_the_ops_name_what_is_in_the_base(self):
        with tempfile.TemporaryDirectory() as d:
            _, m = rows.generate("trust", d)
        for name, (base, ops) in rows.TRUST_DAMAGED.items():
            self.assertEqual(base, "trust")
            for verb, path, *rest in map(str.split, ops.splitlines()):
                with self.subTest(row=name, op=verb):
                    if verb == "cut-off":
                        path, rest = rest[0], [path] + rest[1:]
                    self.assertEqual(path[1:].encode() in m, verb != "wrong-entry")
                    if verb == "wrong-entry":
                        self.assertIn(rest[0][1:].encode(), m)
                    if verb == "cut-off":
                        self.assertGreater(m[path[1:].encode()]["size"], 4096 + 8192)
                    if verb == "inode-size":
                        self.assertGreater(int(rest[0]), m[path[1:].encode()]["size"])
        for _, directory in rows.INODE_NODES.values():
            self.assertEqual((m[directory]["kind"], m[directory]["perm"]), ("d", 0o755))

    def test_needs(self):
        for name in rows.profile_rows("trust"):
            self.assertEqual(rows.needs(name), ["bcachefs", "fixture"])
            self.assertIn(rows.base_of(name), (None, "trust"))

    def test_what_is_changed(self):
        self.assertEqual(set(rows.CRASHED) - set(rows.TRUST_DAMAGED), set())
        self.assertEqual(rows.TRUST_DAMAGED["cut-off"], rows.TRUST_DAMAGED["cut-off-clean"])
        kind, what = rows.change_of("cut-off-clean")
        self.assertEqual((kind, what.count("; "), "no shutdown" in what), ("damaged", 3, False))

    def test_a_node_s_paths(self):
        self.assertEqual(rows.node_text("damaged-inodes", [b"many/d07/a b", b"many/d07"]).splitlines()[1:],
                         ["many/d07\tdamaged", "many/d07/a\\x20b\tsame-node"])


class Partitions(unittest.TestCase):
    def test_each_table_on_a_one_file_unlocked_base(self):
        self.assertEqual({n: t for n, (_, t) in rows.PARTITIONS.items()},
                         {"partition-gpt": "gpt", "partition-mbr": "mbr"})
        for name in rows.PARTITIONS:
            spec = rows.ROWS[rows.base_of(name)]
            self.assertEqual((spec["devices"], spec["locked"]), (1, False))
            self.assertEqual(rows.needs(name), ["bcachefs"])


class Profiles(unittest.TestCase):
    def test_every_member_is_a_row(self):
        names = set(rows.names())
        for p, (members, what) in rows.PROFILES.items():
            self.assertTrue(members and what, p)
            self.assertEqual(set(members) - names, set(), p)
            self.assertEqual(len(members), len(set(members)), p)

    def test_the_default_and_android(self):
        self.assertEqual(rows.profile_rows(rows.DEFAULT_PROFILE), ["smoke"])
        self.assertEqual(rows.profile_rows("android"), list(rows.ANDROID_ROWS))
        self.assertFalse(set(rows.ANDROID_ROWS) & set(rows.profile_rows("windi-full")))

    def test_android_next(self):
        self.assertEqual(set(rows.profile_rows("android-next")), {
            "partition-gpt", "partition-mbr", "damaged-dirent", "symlinks", "snapshots", "v1.37-empty", "multi-2dev"})

    def test_a_new_row_is_in_no_winbcachefs_profile(self):
        new = set(rows.NEXT_ROWS) | set(rows.NEXT_DAMAGED) | set(rows.PARTITIONS) | set(rows.profile_rows("trust"))
        for p in ("windi-subset", "windi-bundle", "windi-full", "snapshots", "refusals"):
            self.assertFalse(new & set(rows.profile_rows(p)), p)
        for p in set(rows.PROFILES) - {"trust"}:
            self.assertFalse(set(rows.profile_rows("trust")) & set(rows.profile_rows(p)), p)

    def test_the_subset_needs_no_writer(self):
        self.assertFalse([r for r in rows.SUBSET if rows.ROWS[r]["writer"]])


if __name__ == "__main__":
    unittest.main()
