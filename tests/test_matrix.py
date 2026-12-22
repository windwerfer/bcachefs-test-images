# SPDX-License-Identifier: GPL-2.0-only
"""bti matrix on stand-in sets and reader directories: no image, no reader run."""

import contextlib
import io
import json
import os
import re
import tempfile
import unittest

import support  # noqa: F401  (sys.path)
from bti import build, cli, manifest

SHA = manifest.hashlib.sha256(b"x").hexdigest()


def entry(kind="f", **kw):
    e = {"kind": kind, "perm": 0o644, "size": 1, "mtime": "1.000000000", "sha256": SHA, "target": None}
    if kind == "d":
        e.update(size=0, sha256="-")
    return dict(e, **kw)


TREE = {b"a": entry(), b"d": entry("d"), b"d/b": entry(), b"l": entry("l", sha256="-", target=b"a")}
ROWS = {"smoke": None, "plain": None, "future-minor-ok": "refusal", "future-major": "refusal",
        "drop-subvol": "damaged"}
OUTCOMES = {"future-minor-ok": "ok", "future-major": "refused", "drop-subvol": "refused"}


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


class Matrix(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name

    def truth(self, name, version="1.39.7", **status):
        d, entries = os.path.join(self.tmp, name), {}
        for row, kind in ROWS.items():
            e = {"status": status.get(row, "built"), "why": "its reason", "kind": kind or "smoke",
                 "base": "plain" if kind else None, "manifest": None, "manifest_sha256": None}
            if not kind:
                data = manifest.text(TREE)
                write(os.path.join(d, row, "manifest.tsv"), data)
                e.update(manifest=row + "/manifest.tsv", manifest_sha256=manifest.hashlib.sha256(data).hexdigest())
            entries[row] = e
        build.write_index(d, {"schema": 1, "bti": {}, "engines": {"bcachefs": {"version": version}},
                              "rows": entries})
        return d

    def result(self, reader, row, cls, tree=None, fmt="v1", code=0):
        """One row's result in directory @reader; @tree None: no manifest."""
        d = os.path.join(self.tmp, reader, row)
        for name in os.listdir(d) if os.path.isdir(d) else ():
            os.remove(os.path.join(d, name))
        write(os.path.join(d, "outcome.json"), json.dumps({"class": cls, "code": code}).encode())
        if tree is not None:
            write(os.path.join(d, "manifest.tsv" if fmt == "v1" else row + ".abfs.manifest"),
                  manifest.text(tree) if fmt == "v1" else manifest.abfs_text(tree))

    def reader(self, name, fmt="v1"):
        """A reader that read every row right."""
        for row in ROWS:
            if ROWS[row]:
                self.result(name, row, OUTCOMES[row])
            else:
                self.result(name, row, "ok", TREE, fmt)
        return os.path.join(self.tmp, name)

    def run_matrix(self, truths, *readers):
        argv = ["matrix"] + [a for t in truths for a in ("--truth", t)]
        for name in readers:
            argv += ["--reader", "%s=%s" % (name, os.path.join(self.tmp, name))]
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main(argv)
            except SystemExit as e:
                code = e.code
        return code, out.getvalue(), err.getvalue()

    def cells(self, out, row, table=0):
        """The cells of @row's line in the @table-th table."""
        return re.split(r"  +", re.findall(r"(?m)^%s  .*$" % re.escape(row), out)[table])[2:]

    def one(self, change=None, fmt="v1"):
        t = self.truth("A")
        self.reader("linux", fmt)
        if change:
            change()
        return self.run_matrix([t], "linux")

    def four(self):
        """Two sets and four readers, all right."""
        for r in ("linux-old", "linux-new", "tab-old", "tab-new"):
            for s in "AB":
                self.reader(os.path.join(r, s), "abfs" if r.startswith("tab") else "v1")
        return [self.truth("A"), self.truth("B", "1.40.2")], ("linux-old", "linux-new", "tab-old", "tab-new")

    def test_a_right_reader_in_either_format(self):
        for fmt in ("v1", "abfs"):
            code, out, err = self.one(fmt=fmt)
            self.assertEqual((code, err), (0, ""), out)
            self.assertEqual(self.cells(out, "smoke"), ["="])
            self.assertEqual(self.cells(out, "future-major"), ["refused"])
            self.assertIn("5 required cells: 0 failures, 0 for review", out)

    def test_paths_that_differ_are_counted_and_listed(self):
        # b"a": two fields, one path
        wrong = {**TREE, b"new": entry(), b"a": entry(size=2, sha256="0" * 64)}
        for fmt in ("v1", "abfs"):
            code, out, _ = self.one(lambda: self.result("linux", "smoke", "ok", wrong, fmt))
            self.assertEqual(code, 1)
            self.assertEqual(self.cells(out, "smoke"), ["\u2260 2 !"])
            self.assertIn("FAIL: A: smoke: linux: 2 paths differ from the truth\n    only in reader: new\n", out)

    def test_a_partition_row_is_held_to_its_manifest(self):
        t = self.truth("A")
        self.reader("linux")
        index = build.read_index(t)
        index["rows"]["partition-gpt"] = dict(index["rows"]["smoke"], kind="partition", base="smoke")
        build.write_index(t, index)
        self.result("linux", "partition-gpt", "ok", TREE)
        code, out, _ = self.run_matrix([t], "linux")
        self.assertEqual((code, self.cells(out, "partition-gpt")), (0, ["="]), out)
        self.assertRegex(out, r"(?m)^partition-gpt +partition ")
        self.result("linux", "partition-gpt", "refused", code=4)
        code, out, _ = self.run_matrix([t], "linux")
        self.assertEqual((code, self.cells(out, "partition-gpt")), (1, ["refused !"]), out)

    def test_an_unknown_mtime_is_right(self):
        tree = {p: dict(e, mtime="-") for p, e in TREE.items()}
        self.assertEqual(self.one(lambda: self.result("linux", "smoke", "ok", tree))[0], 0)

    def test_what_fails_a_healthy_row(self):
        path = os.path.join(self.tmp, "linux", "smoke")
        for change, cell in (
                (lambda: self.result("linux", "smoke", "refused", code=1), "refused !"),
                (lambda: self.result("linux", "smoke", "crash", code=-11), "crash !"),
                (lambda: self.result("linux", "smoke", "hang"), "hang !"),
                (lambda: self.result("linux", "smoke", "ok"), "no manifest !"),
                (lambda: write(os.path.join(path, "manifest.tsv"), b""), "bad manifest !"),
                (lambda: write(os.path.join(path, "manifest.tsv"), manifest.text(TREE)[:-1]), "bad manifest !"),
                (lambda: write(os.path.join(path, "outcome.json"), b"{"), "invalid !"),
                (lambda: write(os.path.join(path, "outcome.json"), b'{"class": "fine"}'), "invalid !"),
                (lambda: write(os.path.join(path, "outcome.json"), b"[]"), "invalid !"),
                (lambda: os.remove(os.path.join(path, "outcome.json")), "missing !")):
            code, out, _ = self.one(change)
            self.assertEqual((code, self.cells(out, "smoke")), (1, [cell]), out)
            self.assertIn("1 failures", out)

    def test_a_crash_or_hang_fails_on_any_row(self):
        for row in ("future-major", "drop-subvol", "hostile-flip-00"):
            for cls in ("crash", "hang"):
                code, out, _ = self.one(lambda: self.result("linux", row, cls))
                self.assertEqual((code, self.cells(out, row)), (1, [cls + " !"]))

    def test_the_four_way_table(self):
        truths, readers = self.four()
        code, out, err = self.run_matrix(truths, *readers)
        self.assertEqual((code, err), (0, ""), out)
        self.assertIn("set A (bcachefs 1.39.7)", out)
        self.assertIn("set B (bcachefs 1.40.2)", out)
        self.assertEqual(self.cells(out, "smoke", 0), ["=", "=", "=", "="])
        self.assertEqual(self.cells(out, "smoke", 1), ["(=)", "=", "(=)", "="])
        self.assertIn("2 sets, 4 readers, 30 required cells: 0 failures", out)

    def test_an_old_reader_may_refuse_a_newer_set_but_not_crash_on_it(self):
        truths, readers = self.four()
        self.result("linux-old/B", "smoke", "refused", code=1)
        code, out, _ = self.run_matrix(truths, *readers)
        self.assertEqual((code, self.cells(out, "smoke", 1)[0]), (0, "(refused)"), out)
        self.result("linux-old/B", "smoke", "ok", {b"a": entry()})
        code, out, _ = self.run_matrix(truths, *readers)
        self.assertEqual((code, self.cells(out, "smoke", 1)[0]), (0, "(\u2260 3)"), out)
        for cls in ("crash", "hang"):
            self.result("linux-old/B", "smoke", cls)
            code, out, _ = self.run_matrix(truths, *readers)
            self.assertEqual((code, self.cells(out, "smoke", 1)[0]), (1, cls + " !"))

    def test_an_old_set_binds_every_reader_and_a_new_one_the_new_readers(self):
        for where in ("linux-old/A", "linux-new/A", "tab-new/B"):
            truths, readers = self.four()
            self.result(where, "smoke", "refused")
            code, out, _ = self.run_matrix(truths, *readers)
            self.assertEqual(code, 1, where)
            self.assertIn("FAIL: %s: smoke: %s: refused (code 0)" % (where[-1], where[:-2]), out)

    def test_old_against_new_on_rows_without_a_truth(self):
        for row, old, new, want, cell in (
                ("future-minor-ok", "ok", "refused", 1, "refused !"),   # read before
                ("future-major", "refused", "ok", 0, "ok ?"),           # a refusal row now read
                ("drop-subvol", "ok", "refused", 0, "refused ?"),
                ("hostile-flip-00", "refused", "ok", 0, "ok ?"),
                ("hostile-flip-00", "refused", "refused", 0, "refused"),
                ("hostile-flip-00", "refused", "crash", 1, "crash !")):
            truths, readers = self.four()
            for r in readers:
                for s in "AB":
                    self.result("%s/%s" % (r, s), row, old)
            self.result("tab-new/A", row, new)
            code, out, _ = self.run_matrix(truths, *readers)
            self.assertEqual((code, self.cells(out, row)), (want, [old, old, old, cell]), out)
            self.assertEqual("REVIEW: A: %s: tab-new: %s before, now %s (tab-old)" % (row, old, new) in out,
                             cell.endswith("?"))
            for r in readers:  # the next case starts without the extra row
                for s in "AB":
                    if row not in ROWS:
                        os.remove(os.path.join(self.tmp, r, s, row, "outcome.json"))

    def test_an_abfs_reader_cannot_answer_for_a_row_it_cannot_carry(self):
        t = self.truth("A")
        data = manifest.text({**TREE, b"tab\tname": entry()})
        write(os.path.join(t, "smoke", "manifest.tsv"), data)
        index = build.read_index(t)
        index["rows"]["smoke"]["manifest_sha256"] = manifest.hashlib.sha256(data).hexdigest()
        build.write_index(t, index)
        self.reader("linux", "abfs")
        code, out, _ = self.run_matrix([t], "linux")
        self.assertEqual(code, 1)
        self.assertIn("1 paths differ from the truth; an abfs manifest cannot carry this row", out)

    def test_a_set_without_a_truth_for_a_row_fails(self):
        self.reader("linux")
        for status in ("failed", "blocked"):
            for row in ("smoke", "drop-subvol"):
                code, out, _ = self.run_matrix([self.truth("A", **{row: status})], "linux")
                self.assertEqual((code, self.cells(out, row)), (1, ["no truth !"]), out)
                self.assertIn("FAIL: A: %s: the set's own row: %s" % (row, status), out)
        t = self.truth("A")
        write(os.path.join(t, "smoke", "manifest.tsv"), manifest.text({}))  # not what index.json describes
        code, out, _ = self.run_matrix([t], "linux")
        self.assertEqual((code, self.cells(out, "smoke")), (1, ["no truth !"]))

    def test_usage(self):
        a, b = self.truth("A"), self.truth("B", "1.40.2")
        other = os.path.join(self.tmp, "x", "A")
        os.makedirs(other)
        build.write_index(other, build.read_index(a))
        empty = os.path.join(self.tmp, "none")
        os.makedirs(empty)
        build.write_index(empty, dict(build.read_index(a), rows={}))
        d = self.reader("linux")
        ok = "linux=" + d
        for truths, readers, want in (
                ([self.tmp], [ok], "not a bti build output"), ([empty], [ok], "it has no rows"),
                ([a, other], [ok], "two sets named A"), ([b, a], [ok], "give the oldest first"),
                ([a], ["linux"], "not NAME=DIR"), ([a], ["=" + d], "not NAME=DIR"), ([a], [ok, ok], "given twice"),
                ([a], ["linux=" + d + "x"], "no directory"), ([a, b], [ok], "no directory %s" % os.path.join(d, "A"))):
            argv = [x for t in truths for x in ("--truth", t)] + [x for r in readers for x in ("--reader", r)]
            err = io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(["matrix"] + argv), 2, want)
            self.assertIn(want, err.getvalue())
        self.assertEqual(self.run_matrix([])[0], 2)


if __name__ == "__main__":
    unittest.main()
