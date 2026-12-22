# SPDX-License-Identifier: GPL-2.0-only
"""The command line: list, gen, check-manifests, mutate, manifest. No engine."""

import contextlib
import io
import os
import random
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from support import ROOT, image
from bti import cli, hostile, manifest, rows

COMMITTED = rows.MANIFESTS  # before a test patches it


def run(*argv):
    """bti's exit code, stdout and stderr; argparse's own refusals as exit 2."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = cli.main(list(argv))
        except SystemExit as e:
            code = e.code
    return code, out.getvalue(), err.getvalue()


class Gen(unittest.TestCase):
    def test_gen_writes_the_tree_and_its_manifest(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(run("gen", "names", d), (0, "", ""))
            self.assertTrue(os.path.isdir(os.path.join(d, "tree", "n")))
            with open(os.path.join(d, "manifest.tsv"), "rb") as f:
                self.assertIsNone(cli.compare("names", f.read(), 65))

    def test_a_fixture_row_writes_its_ops(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(run("gen", "snapshots", d)[0], 0)
            with open(os.path.join(d, "ops.txt")) as f:
                self.assertTrue(f.readline().startswith("snapshot / /snaps/s1 ro"))

    def test_a_device_row_takes_its_tree_s_seed(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(run("gen", "dev-encrypted", d)[0], 0)
            with open(os.path.join(d, "manifest.tsv"), "rb") as f:
                self.assertIsNone(cli.compare("dev-bulk", f.read(), 49))

    def test_rows_without_a_tree_and_unknown_rows(self):
        with tempfile.TemporaryDirectory() as d:
            code, _, err = run("gen", "scrypt-huge", d)
            self.assertEqual(code, 2)
            self.assertIn("a changed copy of encrypted", err)
            code, _, err = run("gen", "partition-gpt", d)
            self.assertEqual(code, 2)
            self.assertIn("partition-gpt is made from smoke", err)
            code, _, err = run("gen", "no-such-row", d)
            self.assertEqual(code, 2)
            self.assertIn("no such row: no-such-row", err)
            self.assertEqual(os.listdir(d), [])

    def test_a_directory_in_the_checkout_or_on_a_device_is_refused(self):
        for d in (ROOT, os.path.join(ROOT, "out"), "/dev/null", "/proc/x", "/sys", "/host-dev/sda"):
            code, _, err = run("gen", "v1.0-empty", d)
            self.assertEqual(code, 2, d)
            self.assertIn("give a directory elsewhere", err)
        self.assertFalse(os.path.exists(os.path.join(ROOT, "out")))


class CheckManifests(unittest.TestCase):
    """On a copy of manifests/ and two small rows; CI runs the real one (`bti check-manifests`)."""
    ROWS = {"v1.40-plain": rows.ROWS["v1.40-plain"], "encrypted": rows.ROWS["encrypted"],
            "names": rows.ROWS["names"]}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = os.path.join(tmp.name, "manifests")
        os.makedirs(self.dir)
        for name in ("v1.40-plain.tsv", "names.tsv"):
            shutil.copy(os.path.join(rows.MANIFESTS, name), self.dir)
        for p in (mock.patch.object(rows, "MANIFESTS", self.dir), mock.patch.object(rows, "SPECS", self.ROWS)):
            p.start()
            self.addCleanup(p.stop)

    def check(self):
        code, out, err = run("check-manifests")
        return code, out

    def test_the_committed_manifests_pass(self):
        code, out = self.check()
        self.assertEqual(code, 0, out)
        self.assertIn("ok     v1.40-plain                  37 entries  rows: v1.40-plain encrypted", out)
        self.assertIn("check-manifests: 2 trees, 0 failed", out)

    def test_a_changed_byte_fails(self):
        path = os.path.join(self.dir, "names.tsv")
        with open(path, "rb") as f:
            text = f.read()
        with open(path, "wb") as f:
            f.write(text.replace(b"0644", b"0645", 1))
        code, out = self.check()
        self.assertEqual(code, 1)
        self.assertIn("FAIL: names: names.tsv differs from the generated manifest", out)

    def test_a_missing_or_doubled_manifest_fails(self):
        os.remove(os.path.join(self.dir, "names.tsv"))
        code, out = self.check()
        self.assertEqual(code, 1)
        self.assertIn("FAIL: names: manifests/ has no names.tsv or .sha256", out)
        shutil.copy(os.path.join(COMMITTED, "names.tsv"), self.dir)
        with open(os.path.join(self.dir, "names.sha256"), "w") as f:
            f.write("0" * 64 + "\n")
        code, out = self.check()
        self.assertIn("FAIL: names: manifests/ has names.tsv and names.sha256", out)

    def test_a_small_manifest_committed_as_its_sha256_fails(self):
        path = os.path.join(self.dir, "names.tsv")
        with open(path, "rb") as f:
            data = f.read()
        os.remove(path)
        with open(os.path.join(self.dir, "names.sha256"), "wb") as f:
            f.write(manifest.sha256_line(data))
        code, out = self.check()
        self.assertEqual(code, 1)
        self.assertIn("names.sha256: 65 entries, so it belongs in names.tsv", out)

    def test_a_manifest_of_no_row_is_noted(self):
        with open(os.path.join(self.dir, "stray.tsv"), "w") as f:
            f.write(manifest.HEADER)
        code, out = self.check()
        self.assertEqual(code, 0)
        self.assertIn("note   stray.tsv", out)


class Mutate(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.img = os.path.join(self.dir, "v1.40-plain.img")
        image(self.img)

    def test_list_is_the_variants_of_the_row_s_seed(self):
        code, out, _ = run("mutate", self.img, "--list")
        self.assertEqual(code, 0)
        want = hostile.variants(self.img, random.Random("20261206:v1.40-plain"))
        self.assertEqual(out, "".join(hostile.line(n, h) for n, h in want))
        self.assertEqual(len(out.splitlines()), 32)

    def test_a_seed_and_a_count(self):
        code, out, _ = run("mutate", self.img, "--list", "--seed", "other", "--count", "9")
        want = list(hostile.variants(self.img, random.Random("other")))[:9]
        self.assertEqual((code, out), (0, "".join(hostile.line(n, h) for n, h in want)))

    def test_outdir_holds_each_variant_and_the_list(self):
        out = os.path.join(self.dir, "out")
        code, printed, _ = run("mutate", self.img, out, "--count", "10")
        self.assertEqual(code, 0)
        self.assertIn("10 variants", printed)
        vs = hostile.listing(self.img, hostile.seed("v1.40-plain"), 10)
        self.assertEqual(sorted(os.listdir(out)), sorted([n + ".img" for n, _ in vs] + ["variants.tsv"]))
        with open(self.img, "rb") as f:
            orig = f.read()
        for name, (how, arg) in vs:
            with open(os.path.join(out, name + ".img"), "rb") as f:
                got = f.read()
            if how == "truncate":
                self.assertEqual(got, (orig + bytes(max(0, arg - len(orig))))[:arg], name)
            else:
                self.assertEqual(len(got), len(orig))
                flipped = {i for i in range(len(orig)) if got[i] != orig[i]}
                self.assertLessEqual(flipped, {b // 8 for b in arg}, name)
        with open(os.path.join(out, "variants.tsv")) as f:
            self.assertEqual(f.read(), "# seed 20261206:v1.40-plain\n# name\thow\tsize or bits\n"
                             + "".join(hostile.line(n, h) for n, h in vs))

    def test_wrong_requests(self):
        for argv in (["mutate", self.img], ["mutate", self.img, self.dir, "--list"],
                     ["mutate", self.img, "--list", "--count", "33"],
                     ["mutate", os.path.join(self.dir, "none.img"), "--list"],
                     ["mutate", self.img, os.path.join(ROOT, "out")]):
            self.assertEqual(run(*argv)[0], 2, argv)
        self.assertFalse(os.path.exists(os.path.join(ROOT, "out")))

    def test_an_image_of_zeros_has_nothing_to_flip(self):
        zeros = os.path.join(self.dir, "zeros.img")
        with open(zeros, "wb") as f:
            f.truncate(1 << 16)
        code, _, err = run("mutate", zeros, "--list")
        self.assertEqual(code, 1)
        self.assertIn("nothing to flip", err)


class Manifest(unittest.TestCase):
    def output(self, path):
        """bti manifest --format v1 @path as bytes (it writes to sys.stdout.buffer)."""
        buf = io.BytesIO()
        fake = io.TextIOWrapper(buf, encoding="ascii")
        err = io.StringIO()
        with mock.patch.object(sys, "stdout", fake), contextlib.redirect_stderr(err):
            code = cli.main(["manifest", "--format", "v1", path])
        fake.flush()
        return code, buf.getvalue(), err.getvalue()

    def test_a_committed_manifest_is_written_as_it_is(self):
        for name in ("names.tsv", "snapshots.tsv", "v1.0-empty.tsv"):
            path = os.path.join(rows.MANIFESTS, name)
            with open(path, "rb") as f:
                self.assertEqual(self.output(path)[:2], (0, f.read()), name)

    def test_lines_out_of_order_are_sorted(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "m.tsv")
            with open(path, "w") as f:
                f.write(manifest.HEADER + "b\td\t0755\t0\t1.0\t-\t-\na\td\t0755\t0\t1.0\t-\t-\n")
            self.assertEqual(self.output(path)[1], (manifest.HEADER + "a\td\t0755\t0\t1.0\t-\t-\n"
                                                    "b\td\t0755\t0\t1.0\t-\t-\n").encode())

    def test_what_is_not_a_v1_manifest(self):
        with tempfile.TemporaryDirectory() as d:
            for name, text in (("none", None), ("header", "# path\tkind\n"),
                               ("fields", manifest.HEADER + "a\td\n")):
                path = os.path.join(d, name)
                if text is not None:
                    with open(path, "w") as f:
                        f.write(text)
                code, out, err = self.output(path)
                self.assertEqual((code, out), (1, b""), name)
                self.assertIn("not a v1 manifest", err)

    def test_an_unknown_format(self):
        self.assertEqual(run("manifest", "--format", "v2", "x")[0], 2)


class List(unittest.TestCase):
    def test_every_row_and_profile(self):
        code, out, _ = run("list")
        self.assertEqual(code, 0)
        for name in rows.names() + list(rows.PROFILES):
            self.assertRegex(out, r"(?m)^%s " % name.replace(".", r"\."))
        self.assertIn("compress-lz4         image    kind compressible, format --compression=lz4", out)
        self.assertIn("needs: bcachefs, writer", out)

    def test_a_profile(self):
        code, out, _ = run("list", "--profile", "refusals")
        self.assertEqual((code, len(out.splitlines())), (0, len(rows.REFUSALS)))
        self.assertEqual(run("list", "--profile", "nope")[0], 2)

    def test_docs_rows_md_is_its_markdown(self):
        with open(os.path.join(ROOT, "docs", "rows.md")) as f:
            self.assertEqual(f.read(), cli.markdown(rows.names()),
                             "docs/rows.md is stale: ./bti list --markdown > docs/rows.md")

    def test_usage(self):
        self.assertEqual(run()[0], 2)
        self.assertEqual(run("build")[0], 2)  # no --out


class EntryPoint(unittest.TestCase):
    def test_it_runs_isolated_and_writes_no_bytecode(self):
        r = subprocess.run([sys.executable, "-I", os.path.join(ROOT, "bti"), "list", "--profile", "old-versions"],
                           capture_output=True, cwd=tempfile.gettempdir())
        self.assertEqual((r.returncode, r.stderr), (0, b""))
        self.assertIn(b"v1.37-empty", r.stdout)
        self.assertFalse(os.path.exists(os.path.join(ROOT, "lib", "bti", "__pycache__")))


if __name__ == "__main__":
    unittest.main()
