# SPDX-License-Identifier: GPL-2.0-only
"""manifest.py: schema v1 (docs/format.md) as frozen, and diff()."""

import hashlib
import os
import tempfile
import unittest

import support  # noqa: F401  (sys.path)
from bti import manifest, rows


def entry(kind="f", perm=0o644, size=1, mtime="1.000000000", sha256=None, target=None):
    return {"kind": kind, "perm": perm, "size": size, "mtime": mtime,
            "sha256": sha256 or (hashlib.sha256(b"x").hexdigest() if kind == "f" else "-"), "target": target}


class Schema(unittest.TestCase):
    def test_the_header_is_frozen(self):
        self.assertEqual(manifest.HEADER, "# path\tkind\tperm\tsize\tmtime\tsha256\ttarget (bytes as \\xHH)\n")
        with open(os.path.join(rows.MANIFESTS, "v1.0-empty.tsv")) as f:
            self.assertEqual(f.read(), manifest.HEADER)

    def test_it_is_read_as_it_was_generated(self):
        for row in ("v1.40-plain", "names", "v1.0-empty", "snapshots"):
            with tempfile.TemporaryDirectory() as d:
                _, m = rows.generate(row, d)
                self.assertEqual(manifest.read_manifest(os.path.join(d, "manifest.tsv")), m)

    def test_text_is_what_write_manifest_writes(self):
        with tempfile.TemporaryDirectory() as d:
            _, m = rows.generate("names", d)
            with open(os.path.join(d, "manifest.tsv"), "rb") as f:
                self.assertEqual(manifest.text(m), f.read())

    def test_escaping(self):
        self.assertEqual(manifest.esc(b"a b\\c\t\xff~!"), "a\\x20b\\x5cc\\x09\\xff~!")
        every = bytes(range(256))
        self.assertEqual(manifest.unesc(manifest.esc(every)), every)
        self.assertTrue(all(0x21 <= ord(c) < 0x7f for c in manifest.esc(every)))
        self.assertEqual(manifest.unesc("\\\\"), b"\\")  # a doubled backslash is read, never written

    def test_order_is_the_raw_bytes_not_the_escaped_text(self):
        m = {b"a!": entry(), b"a\x01": entry(), b"B": entry(), b"a": entry("d", 0o755, 0)}
        paths = [line.split(b"\t")[0] for line in manifest.text(m).splitlines()[1:]]
        self.assertEqual(paths, [b"B", b"a", b"a\\x01", b"a!"])

    def test_a_symlink_s_target_and_the_dashes(self):
        m = {b"l": entry("l", 0o777, 3, target=b"t t"), b"p": entry("p", 0o644, 0)}
        self.assertEqual(manifest.text(m).decode().splitlines()[1:],
                         ["l\tl\t0777\t3\t1.000000000\t-\tt\\x20t", "p\tp\t0644\t0\t1.000000000\t-\t-"])

    def test_the_sha256_line(self):
        self.assertEqual(manifest.sha256_line(b""), (hashlib.sha256(b"").hexdigest() + "\n").encode())


class Diff(unittest.TestCase):
    A = {b"a": entry(), b"d": entry("d", 0o755, 0), b"gone": entry(), b"l": entry("l", 0o777, 1, target=b"a")}

    def test_equal_manifests_have_no_difference(self):
        self.assertEqual(manifest.diff(self.A, dict(self.A)), [])

    def test_paths_then_fields(self):
        b = {k: dict(v) for k, v in self.A.items() if k != b"gone"}
        b[b"new \xff"] = entry()
        b[b"a"]["sha256"] = "bb"
        b[b"d"]["perm"] = 0o700
        b[b"l"]["target"] = b"z z"
        self.assertEqual(manifest.diff(self.A, b, names=("generator", "reader")), [
            "only in generator: gone", "only in reader: new\\x20\\xff",
            "a: sha256 generator %s, reader bb" % self.A[b"a"]["sha256"],
            "d: perm generator 0755, reader 0700",
            "l: target generator a, reader z\\x20z"])

    def test_an_unknown_mtime_is_equal_to_any(self):
        b = {k: dict(v, mtime="-") for k, v in self.A.items()}
        self.assertEqual(manifest.diff(self.A, b), [])
        b[b"a"]["mtime"] = "2.000000000"
        self.assertEqual(manifest.diff(self.A, b), ["a: mtime A 1.000000000, B 2.000000000"])

    def test_only_the_fields_named(self):
        b = {k: dict(v, mtime="9.0", perm=0) for k, v in self.A.items()}
        self.assertEqual(manifest.diff(self.A, b, fields=("kind", "size", "sha256", "target")), [])
        with self.assertRaisesRegex(ValueError, "no such manifest field: type"):
            manifest.diff(self.A, b, fields=("type",))


if __name__ == "__main__":
    unittest.main()
