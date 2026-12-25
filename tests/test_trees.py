# SPDX-License-Identifier: GPL-2.0-only
"""trees.py: the generated trees, the fixture ops and their Model (from winbcachefs bd3971c
scripts/corpus/test_corpus.py and test_tools.py)."""

import errno
import hashlib
import os
import sys
import tempfile
import unittest

import support  # noqa: F401  (sys.path)
from bti import manifest, rows, trees


def f(data, mtime="1.000000000"):
    """A file entry of a generated manifest."""
    return {"kind": "f", "perm": 0o644, "size": len(data), "mtime": mtime,
            "sha256": hashlib.sha256(data).hexdigest(), "target": None}


class Model(unittest.TestCase):
    """trees.model: what a reader sees after the fixture ops."""
    TREE = {b"a": f(b"A"), b"b": f(b"B"), b"d": trees.dir_entry(0o755, "2.000000000"),
            b"d/new": f(b"N", "3.000000000")}

    def model(self, *ops):
        return trees.model(dict(self.TREE), [tuple(w.encode() for w in op.split()) for op in ops])

    def test_a_snapshot_copies_its_source_as_it_was(self):
        m = self.model("mkdir /snaps", "snapshot / /snaps/s ro", "rename /d/new /a", "unlink /b")
        self.assertEqual((m[b"a"], m[b"snaps/s/a"], m[b"snaps/s/b"]), (self.TREE[b"d/new"], f(b"A"), f(b"B")))
        self.assertNotIn(b"b", m)  # deleted in live, still in the snapshot
        self.assertEqual(m[b"snaps/s/lost+found"]["perm"], 0o700)
        self.assertNotIn(b"lost+found", m)

    def test_a_change_in_a_writable_snapshot_stays_there(self):
        m = self.model("mkdir /snaps", "snapshot / /snaps/s", "unlink /snaps/s/b", "rename /snaps/s/d/new /snaps/s/a")
        self.assertNotIn(b"snaps/s/b", m)  # deleted in the snapshot only
        self.assertEqual((m[b"b"], m[b"a"], m[b"snaps/s/a"]), (f(b"B"), f(b"A"), self.TREE[b"d/new"]))

    def test_a_ro_snapshot_refuses_writes(self):
        for op in ("unlink /s/a", "mkdir /s/x", "touch /s/x 644 1", "rename /s/a /s/b", "snapshot / /s/t"):
            with self.subTest(op=op), self.assertRaisesRegex(trees.ModelError, "read-only snapshot"):
                self.model("snapshot / /s ro", op)

    def test_a_snapshot_hides_the_subvolumes_nested_in_its_source(self):
        m = self.model("subvol /vol", "touch /vol/e 640 1500000000", "snapshot /vol /vol/snap ro",
                       "mkdir /snaps", "snapshot / /snaps/s")
        self.assertEqual(m[b"vol/e"]["mtime"], "1.500000000")
        self.assertEqual(m[b"vol/snap/e"], m[b"vol/e"])
        self.assertEqual((m[b"vol"]["kind"], m[b"vol/snap"]["perm"]), ("d", 0o755))
        self.assertIn(b"snaps/s/d/new", m)
        self.assertFalse([p for p in m if p.startswith(b"snaps/s/vol")], "vol is hidden in s")
        with self.assertRaisesRegex(trees.ModelError, "no such file"):
            self.model("subvol /vol", "snapshot / /s", "mkdir /s/vol/x")

    def test_what_the_fixture_refuses_the_model_refuses(self):
        for ops, why in ((("unlink /d",), "not a file or an empty directory"),
                         (("subvol /v", "unlink /v"), "not a file or an empty directory"),
                         (("mkdir /a",), "exists"),
                         (("rename /a /d",), "not a file over a file"),
                         (("subvol /v", "touch /v/f 644 1", "rename /a /v/f"), "not a file over a file"),
                         (("snapshot /d /s",), "not a subvolume's root"),
                         (("mkdir /a/x",), "not a directory"),
                         (("frob /a",), "an unknown op")):
            with self.subTest(ops=ops), self.assertRaisesRegex(trees.ModelError, why):
                self.model(*ops)

    def test_a_link_is_the_same_file(self):
        m = self.model("link /a /d/second", "unlink /a", "link /d/second /third", "rename /third /fourth")
        self.assertEqual({p: e for p, e in m.items() if e["sha256"] == f(b"A")["sha256"]},
                         {b"d/second": f(b"A"), b"fourth": f(b"A")})

    def test_special_files(self):
        m = self.model("mknod /pipe p 640 1500000000", "mknod /disk b:7:300 0660 2000000000")
        self.assertEqual(m[b"pipe"], {"kind": "p", "perm": 0o640, "size": 0, "mtime": "1.500000000", "sha256": "-",
                                      "target": None})
        self.assertEqual((m[b"disk"]["kind"], m[b"disk"]["perm"]), ("b", 0o660))

    def test_renamed_directories_and_subvolumes(self):
        m = self.model("rename /d /e", "subvol /v", "mkdir /v/x", "rename /v /e/w")
        self.assertEqual(m[b"e"], self.TREE[b"d"])
        self.assertEqual(m[b"e/new"], self.TREE[b"d/new"])
        self.assertIn(b"e/w/x", m)
        self.assertFalse({b"d", b"d/new", b"v", b"v/x"} & set(m))

    def test_a_deleted_subvolume_leaves_its_snapshots(self):
        m = self.model("subvol /v", "mkdir /v/x", "snapshot /v /s", "delete-subvol /v")
        self.assertIn(b"s/x", m)
        self.assertFalse([p for p in m if p.startswith(b"v")])

    def test_what_links_and_subvolumes_refuse(self):
        for ops, why in ((("link /d /e",), "not a file"), (("link /none /e",), "not a file"),
                         (("link /a /b",), "exists"), (("delete-subvol /d",), "not a subvolume's root"),
                         (("subvol /v", "link /a /v/a"), "in another subvolume"),
                         (("rename /d /d/e",), "not a file over a file")):
            with self.subTest(ops=ops), self.assertRaisesRegex(trees.ModelError, why):
                self.model(*ops)

    def test_the_rows_hold_what_their_ops_promise(self):
        with tempfile.TemporaryDirectory() as d:
            _, m = rows.generate("snapshots", d)
        self.assertEqual([p for p in m if p.endswith(b"/b") or p.startswith(b".stage")], [b"snaps/s1/base/b"])
        self.assertNotIn(b"snaps/s2/snaps/s1", m)
        self.assertNotIn(b"snaps/s3/vol", m)
        self.assertIn(b"vol/x/nested-snap/x/empty", m)
        self.assertNotIn(b"vol/x/nested-snap/x/nested-snap", m)
        self.assertNotEqual(m[b"base/sub/d"], m[b"snaps/s2/base/sub/d"])


# the fixture's ops (winbcachefs crates/bcw-fixture/src/ops.rs; bc-fixture in S2): verb -> argument counts
FIXTURE_ARITY = {"subvol": (1,), "mkdir": (1,), "unlink": (1,), "rename": (2,), "touch": (3,), "snapshot": (2, 3),
                 "link": (2,), "mknod": (4,), "delete-subvol": (1,)}


class OpsFile(unittest.TestCase):
    def ops(self, row):
        with tempfile.TemporaryDirectory() as d:
            trees.gen(row, row, d, row)
            with open(os.path.join(d, "ops.txt")) as f:
                return [line.split(" ") for line in f.read().splitlines()]

    def test_every_line_is_an_op_the_fixture_takes(self):
        for row in trees.OPS:
            for words in self.ops(row):
                with self.subTest(row=row, op=words):
                    self.assertIn(len(words) - 1, FIXTURE_ARITY[words[0]])
                    paths = words[1:2] if words[0] in ("touch", "mknod") else [w for w in words[1:] if w != "ro"]
                    self.assertTrue(all(w.startswith("/") for w in paths))
                    self.assertTrue(all(c.isprintable() and not c.isspace() for w in words for c in w))
                    if words[0] == "snapshot" and len(words) == 4:
                        self.assertEqual(words[3], "ro")

    def test_the_deep_row_chains_its_snapshots(self):
        snaps = [w for w in self.ops("snapshots-deep") if w[0] == "snapshot"]
        self.assertEqual(len(snaps), trees.DEEP_SNAPSHOTS)
        self.assertGreaterEqual(trees.DEEP_SNAPSHOTS, 70)  # 2 IDs each: past the 128-ID bitmap
        self.assertEqual(snaps[-1], ["snapshot", "/", "/snaps/g%02d" % trees.DEEP_SNAPSHOTS, "ro"])

    def test_a_name_with_a_space_or_a_backslash_is_escaped(self):
        self.assertEqual(trees.ops_text([(b"mkdir", b"/a b\\c")]), "mkdir /a\\x20b\\x5cc\n")


class Gen(unittest.TestCase):
    def gen(self, row="v1.40-plain", umask=None):
        with tempfile.TemporaryDirectory() as d:
            old = os.umask(umask) if umask is not None else None
            try:
                _, m = rows.generate(row, d)
            finally:
                if old is not None:
                    os.umask(old)
            with open(os.path.join(d, "manifest.tsv"), "rb") as fh:
                return m, fh.read()

    def test_the_same_seed_makes_the_same_manifest_whatever_the_umask(self):
        self.assertEqual(self.gen(umask=0o022)[1], self.gen(umask=0o077)[1])

    def test_every_directory_is_0755(self):
        m, _ = self.gen()
        self.assertEqual({e["perm"] for e in m.values() if e["kind"] == "d"}, {trees.DIR_MODE})

    def test_every_kind_has_a_generator(self):
        self.assertEqual({s["kind"] for s in rows.SPECS.values()} - set(trees.GENERATORS), set())

    def test_the_manifest_half_is_manifest_py_s(self):
        for name in ("esc", "unesc", "kind_of", "manifest", "read_manifest", "write_manifest"):
            self.assertIs(getattr(trees, name), getattr(manifest, name))


class Trust(unittest.TestCase):
    def test_no_two_files_are_the_same_but_links(self):
        with tempfile.TemporaryDirectory() as d:
            _, m = rows.generate("trust", d)
        same = {}
        for p, e in m.items():
            if e["kind"] == "f" and e["size"]:
                same.setdefault(e["sha256"], set()).add(p)
        self.assertEqual(sorted(sorted(v) for v in same.values() if len(v) > 1), [
            [b"links/a/early-renamed", b"links/b/late"], [b"links/a/first", b"links/b/second"],
            [b"links/a/lost", b"links/b/lost"], [b"links/a/moved", b"links/a/moved-too"],
            [b"links/a/one", b"links/b/two", b"links/three"]])
        self.assertEqual({e["kind"] for e in m.values()}, set("dflpscb"))
        self.assertEqual(sorted(p for p in m if p.count(b"/") == 1 and p[:5] in (b"vols/", b"snaps")), [
            b"snaps/of-a", b"snaps/of-gone", b"vols/a", b"vols/renamed"])


class Symlinks(unittest.TestCase):
    def test_every_kind_of_link(self):
        with tempfile.TemporaryDirectory() as d:
            tree, m = trees.gen("symlinks", "symlinks", d)
            at = os.path.join(tree, "symlinks")
            self.assertEqual({p[9:]: e["target"] for p, e in m.items()
                              if p.startswith(b"symlinks/") and e["kind"] == "l" and b"chain" not in p
                              and e["size"] < 4095}, {
                b"to-file": b"c/file.txt", b"to-dir": b"c", b"a/b": b"../c", b"escape": b"../../../etc/passwd",
                b"absolute": b"/etc/passwd", b"dangling": b"nowhere/at/all", b"self": b"self",
                b"loop-a": b"loop-b", b"loop-b": b"loop-a"})
            long = m[b"symlinks/long-target"]
            self.assertEqual((long["size"], len(long["target"])), (4095, 4095))
            self.assertLessEqual(max(map(len, long["target"].split(b"/"))), 255)
            # the chain, followed by hand: 41 links, then the file
            p, n = b"symlinks/chain/00", 0
            while m[p]["kind"] == "l":
                p, n = os.path.normpath(os.path.join(os.path.dirname(p), m[p]["target"])), n + 1
            self.assertEqual((p, n), (b"symlinks/c/file.txt", 41))
            if sys.platform == "linux":  # which follows 40
                self.assertTrue(os.path.isfile(os.path.join(at, "chain", "01")))
                for name in ("chain/00", "self", "loop-a"):
                    with self.assertRaises(OSError) as e:
                        os.stat(os.path.join(at, name))
                    self.assertEqual(e.exception.errno, errno.ELOOP, name)


if __name__ == "__main__":
    unittest.main()
