# SPDX-License-Identifier: GPL-2.0-only
"""The abfs projection, its reader, `bti manifest --format abfs` and `bti diff`."""

import contextlib
import hashlib
import io
import os
import sys
import tempfile
import unittest
from unittest import mock

import support  # noqa: F401  (sys.path)
from bti import cli, manifest, rows

# sha256 of the manifest the consumer's own tools made of each kind's tree (2026-12-22: the Python embedded in
# its make-test-image.sh, then its tree-manifest.py). A row that moves from these no longer fits its consumer.
CONSUMER = {
    "smoke": "1cd96e05a50802ee66d9bd7b48dd2dc9158686cad997291b63fd4bf71b687ba2",
    "smoke-zstd": "982cbded049216aa781479fea0d56fb22775d11586be396aefb062f2b0fd739c",
    "smoke-encrypted": "1cd96e05a50802ee66d9bd7b48dd2dc9158686cad997291b63fd4bf71b687ba2",
    "smoke-many": "14d434198b181a6c8fc0eecf0c4575c4edd45b9a8e5110662c6691c2971816e7",
    "usb-stick": "5aab6443a69ed59b1fbc9dd4d7c183e780dc806f7aa5228ff6e8f2a419d5e19c",
}
SHA = hashlib.sha256(b"x").hexdigest()


def entry(kind="f", size=1, sha256=None, target=None):
    return {"kind": kind, "perm": 0o644, "size": size, "mtime": "1.000000000",
            "sha256": sha256 or (SHA if kind == "f" else "-"), "target": target}


TREE = {b"a\xff b\\": entry(), b"z": entry("d", 0), b"l": entry("l", 3, target=b"t \xfe"), b"m": entry()}


def run(*argv):
    """bti's exit code, stdout as bytes, stderr."""
    buf, err = io.BytesIO(), io.StringIO()
    fake = io.TextIOWrapper(buf, encoding="utf-8")
    with mock.patch.object(sys, "stdout", fake), contextlib.redirect_stderr(err):
        try:
            code = cli.main(list(argv))
        except SystemExit as e:
            code = e.code
        fake.flush()
    return code, buf.getvalue(), err.getvalue()


class Projection(unittest.TestCase):
    def test_every_android_row_is_its_consumer_s_manifest(self):
        self.assertEqual(set(CONSUMER), set(rows.profile_rows("android")))
        for row, want in CONSUMER.items():
            with self.subTest(row=row), tempfile.TemporaryDirectory() as d:
                _, m = rows.generate(row, d)
                self.assertEqual(hashlib.sha256(manifest.abfs_text(m)).hexdigest(), want)

    def test_symlinks_holds_the_consumer_s_kind_links(self):
        """All but symlinks/ is its kind `links`, byte for byte (its script and tree-manifest.py, 2026-12-22)."""
        data = manifest.abfs_text(manifest.read_manifest(os.path.join(rows.MANIFESTS, "symlinks.tsv")))
        lines = [x for x in data.splitlines(True) if not x.split(b"\t")[3].startswith(b"symlinks")]
        self.assertEqual(hashlib.sha256(b"".join(lines)).hexdigest(),
                         "1d079466ed67b25bf791088941e8bdac887f3ecbcab0116d85f25660be3261d1")

    def test_the_lines(self):
        self.assertEqual(manifest.abfs_text(TREE), b"".join((
            b"f\t1\t" + SHA.encode() + b"\ta\xff b\\\t-\n",
            b"l\t3\t" + hashlib.sha256(b"t \xfe").hexdigest().encode() + b"\tl\tt \xfe\n",
            b"d\t-\t-\tlost+found\t-\n",
            b"f\t1\t" + SHA.encode() + b"\tm\t-\n",
            b"d\t-\t-\tz\t-\n")))
        self.assertEqual(manifest.abfs_text({}), b"d\t-\t-\tlost+found\t-\n")

    def test_it_is_read_as_it_was_written(self):
        self.assertEqual(manifest.read_abfs(manifest.abfs_text(TREE)), manifest.to_abfs(TREE))

    def test_what_it_cannot_carry(self):
        for m, want in (({b"t\tb": entry()}, r"t\\x09b: a tab or newline in its path"),
                        ({b"n\nl": entry()}, r"n\\x0al: a tab or newline in its path"),
                        ({b"l": entry("l", 3, target=b"a\tb")}, "l: a tab or newline in its symlink target"),
                        ({b"l": entry("l", 3, target=b"a\nb")}, "l: a tab or newline in its symlink target"),
                        *(({b"x": entry(k, 0)}, "x: kind %s, not one of d, f, l" % k) for k in "pcbs"),
                        ({b"p": entry("p"), b"q": entry("p")}, r"p: kind p, .* \(and 1 more\)")):
            with self.assertRaisesRegex(manifest.Unrepresentable, want):
                manifest.abfs_text(m)


class Files(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name

    def file(self, name, data):
        path = os.path.join(self.dir, name)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def test_bti_manifest(self):
        path = self.file("m", manifest.text(TREE))
        self.assertEqual(run("manifest", "--format", "abfs", path), (0, manifest.abfs_text(TREE), ""))
        for name, want in (("names.tsv", "a tab or newline"), ("v1.40-plain.tsv", "special-fifo: kind p")):
            code, out, err = run("manifest", "--format", "abfs", os.path.join(rows.MANIFESTS, name))
            self.assertEqual((code, out), (1, b""))
            self.assertIn("the abfs format cannot carry it", err)
            self.assertIn(want, err)
        code, out, err = run("manifest", "--format", "v1", self.file("abfs", manifest.abfs_text(TREE)))
        self.assertEqual((code, out), (1, b""))
        self.assertIn("not a v1 manifest", err)

    def test_load_tells_them_apart_and_refuses_the_rest(self):
        self.assertEqual(manifest.load(self.file("a", manifest.text(TREE))), ("v1", TREE))
        self.assertEqual(manifest.load(self.file("a", manifest.text(TREE).replace(b"\n", b"\r\n"))), ("v1", TREE))
        self.assertEqual(manifest.load(self.file("a", manifest.abfs_text(TREE)))[0], "abfs")
        v1, abfs = manifest.text(TREE), manifest.abfs_text(TREE)
        for data, want in ((b"", "cut short"), (v1[:-1], "cut short"), (abfs[:-1], "cut short"),
                           (b"# path\n", "not the v1 header"), (b"hello\n", "line 1 is not"),
                           (b"d\t0\t-\ta\t-\n", "line 1 is not"), (b"f\t-\t-\ta\t-\n", "line 1 is not"),
                           (b"p\t-\t-\ta\t-\n", "line 1 is not"), (abfs + abfs, "there twice"),
                           (v1 + v1.split(b"\n")[1] + b"\n", "5 lines, but 4 paths"),
                           (manifest.HEADER.encode() + b"a\td\n", "a line is not v1's"),
                           (v1.replace(b"\td\t", b"\tx\t"), "no such kind: x")):
            with self.assertRaisesRegex(ValueError, want):
                manifest.load(self.file("bad", data))

    def test_diff_equal_in_every_pairing(self):
        v1, abfs = self.file("v1", manifest.text(TREE)), self.file("abfs", manifest.abfs_text(TREE))
        for a in (v1, abfs):
            for b in (v1, abfs):
                self.assertEqual(run("diff", a, b), (0, b"", ""))

    def test_diff_different(self):
        other = {k: dict(v) for k, v in TREE.items() if k != b"z"}
        other[b"m"].update(size=2, perm=0o600)
        v1, abfs = self.file("v1", manifest.text(TREE)), self.file("abfs", manifest.abfs_text(other))
        code, out, _ = run("diff", v1, abfs)
        self.assertEqual(code, 1)
        self.assertEqual(out.decode().splitlines()[:2], ["only in A: z", "m: size A 1, B 2"])
        self.assertIn(b"bti diff: 2 paths differ (A ", out)
        code, out, _ = run("diff", v1, self.file("o", manifest.text(other)))
        self.assertIn(b"m: perm A 0644, B 0600\n", out)

    def test_diff_fields(self):
        other = {k: dict(v, perm=0o600, mtime="2.0") for k, v in TREE.items()}
        other[b"m"]["size"] = 2
        a, b = self.file("a", manifest.text(TREE)), self.file("b", manifest.text(other))
        abfs = self.file("abfs", manifest.abfs_text(other))
        for fields, second, code in (("kind,sha256,target", b, 0), ("type,sha256,path,target", abfs, 0),
                                     ("size", b, 1), ("size", abfs, 1), ("path", b, 0), ("perm", b, 1),
                                     ("perm", abfs, 2), ("mtime,size", abfs, 2), ("nope", b, 2), ("", b, 2)):
            self.assertEqual(run("diff", "--fields", fields, a, second)[0], code, fields)

    def test_diff_of_what_is_not_a_manifest_is_usage(self):
        a = self.file("a", manifest.text(TREE))
        for b in (os.path.join(self.dir, "none"), self.file("empty", b"")):
            code, _, err = run("diff", a, b)
            self.assertEqual(code, 2)
            self.assertIn("not a manifest", err)


if __name__ == "__main__":
    unittest.main()
