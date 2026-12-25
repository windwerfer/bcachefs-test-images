# SPDX-License-Identifier: GPL-2.0-only
"""bti build and bti pack with stand-in engines (no format, no device), the unclean kill and the
passphrase on stdin (FormatKilled and RunStdin from winbcachefs bd3971c scripts/corpus/test_corpus.py)."""

import contextlib
import gzip
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from support import NODE_AT, ROOT, node_bytes, node_texts, sb_bytes
from bti import build, cli, manifest, pack, rows, superblock


def run(*argv):
    """bti's exit code, stdout and stderr; argparse's own refusals as exit 2."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = cli.main(list(argv))
        except SystemExit as e:
            code = e.code
    return code, out.getvalue(), err.getvalue()


ORACLE = """#!/bin/sh
# stand-in for `bcachefs list -b dirents`: files appear from the call number in $0.from on
n=$(($(cat "$0.calls") + 1))
echo $n > "$0.calls"
echo 'u64s 8 type dirent 4096:1:U32_MAX len 0 ver 0  : lost+found -> 5 type dir'
[ $n -lt "$(cat "$0.from")" ] || echo 'u64s 7 type dirent 4096:2:U32_MAX len 0 ver 0  : d0 -> 6 type dir'
"""


class FormatKilled(unittest.TestCase):
    def format_killed(self, files_from, clean=0):
        """The delays slept and the engine's calls; @files_from is the build that has files."""
        with tempfile.TemporaryDirectory() as d:
            oracle = os.path.join(d, "oracle")
            for name, text in ((oracle, ORACLE), (oracle + ".calls", "0"), (oracle + ".from", str(files_from))):
                with open(name, "w") as f:
                    f.write(text)
            os.chmod(oracle, 0o755)
            img = os.path.join(d, "x.img")
            try:
                # build's name only: subprocess sleeps too while it waits
                with mock.patch.object(build, "time") as time, \
                        mock.patch.object(build.superblock, "fields", return_value={"clean": clean}):
                    build.format_killed(["true"], oracle, [img], size=4096)
            finally:
                self.delays = [c.args[0] for c in time.sleep.call_args_list]
                with open(oracle + ".calls") as f:
                    self.calls = int(f.read())

    def test_files_at_once_need_no_second_build(self):
        self.format_killed(1)
        self.assertEqual((self.delays, self.calls), ([build.KILL_AFTER], 1))

    def test_an_empty_image_is_built_again_with_twice_the_delay(self):
        self.format_killed(3)
        self.assertEqual(self.delays, [build.KILL_AFTER * f for f in (1, 2, 4)])

    def test_it_gives_up_after_the_last_retry(self):
        with self.assertRaisesRegex(RuntimeError, "before it wrote a file"):
            self.format_killed(100)
        self.assertEqual(self.calls, build.KILL_RETRIES + 1)

    def test_a_finished_format_is_an_error_not_a_retry(self):
        with self.assertRaisesRegex(RuntimeError, "finished before it was killed"):
            self.format_killed(1, clean=1)
        self.assertEqual((len(self.delays), self.calls), (1, 0))


STDIN = "import os, sys; sys.stdout.write('%d ' % os.fstat(0).st_mode); sys.stdout.write(sys.stdin.read())"


class RunStdin(unittest.TestCase):
    def stdin(self, **given):
        """Whether the command's stdin was a pipe, and what it read there to the end."""
        r = build.run([sys.executable, "-I", "-c", STDIN], timeout=60, **given)
        mode, text = r.stdout.split(b" ", 1)
        return stat.S_ISFIFO(int(mode)), text

    def test_without_a_secret_it_is_an_empty_pipe(self):
        self.assertEqual(self.stdin(), (True, b""))

    def test_a_secret_is_written_to_it(self):
        self.assertEqual(self.stdin(secret=build.PASSPHRASE), (True, build.PASSPHRASE))


# A stand-in bcachefs: `format` writes a clean synthetic superblock (support.sb_bytes) into each image
# and `list -b` prints keys that hold every row's patterns, unless $0.conf ({"bare": [btree...],
# "fsck": code}) says otherwise. Every call is logged to $0.log as JSON, with what stdin held.
ENGINE = r"""#!%s -I
import json, os, sys
me = sys.argv[0]
args = sys.argv[1:]
conf = json.load(open(me + ".conf")) if os.path.exists(me + ".conf") else {}
with open(me + ".log", "a") as f:
    f.write(json.dumps([os.path.basename(me)] + args + [sys.stdin.read()]) + "\n")
KEYS = {
    "extents": "u64s 9 type extent 4096:8:U32_MAX : compress zstd csum chacha20_poly1305 compress lz4 compress gzip",
    "subvolumes": "\n".join(["creation_parent 1 fs_parent 1 ro snapshot live",
                             "creation_parent 1 fs_parent 1 snapshot live",
                             "creation_parent 3 fs_parent 2 ro snapshot live", "deleted"]),
    "snapshots": " subvol 2 tree 2 depth 0 \n subvol 1 tree 1 depth 80 skiplist 1 2 3",
    "dirents": "u64s 7 type dirent 4096:2:U32_MAX : d0 -> 6 type dir\n: block -> 7 type blk",
}
if os.path.basename(me) == "fixture":
    if "--crash" in args:
        with open(args[-2], "r+b") as f, open(me + ".unclean", "rb") as sb:
            f.write(sb.read())
    sys.exit(conf.get("fixture", 0))
if " ".join(args[:-1]) in conf.get("texts", {}):
    print(conf["texts"][" ".join(args[:-1])], end="")
elif args[0] == "version":
    print("9.9-stand-in")
elif args[0] == "format":
    sb = open(me + ".sb", "rb").read()
    for img in [a for a in args[1:] if not a.startswith("--")]:
        with open(img, "r+b") as f:
            f.write(sb)
elif args[0] == "set-passphrase":
    with open(args[1], "r+b") as f:
        f.seek(-6, 2)
        f.write(b"LOCKED")
elif args[0] == "list":
    btree = args[2]
    if btree not in conf.get("bare", []):
        print(KEYS.get(btree, ""))
        if "-m" in args:
            print("type btree_ptr\ntype btree_ptr\ntype btree_ptr")
elif args[0] == "fsck":
    sys.exit(conf.get("fsck", 0))
"""


class Engines:
    """Stand-in bcachefs, writer and fixture in @d: their logs and configuration."""
    def __init__(self, d):
        self.dir = d
        for name in ("bcachefs", "writer", "fixture"):
            path = os.path.join(d, name)
            with open(path, "w") as f:
                f.write(ENGINE % sys.executable)
            os.chmod(path, 0o755)
            with open(path + ".sb", "wb") as f:
                f.write(sb_bytes())
            shutil.copyfile(path + ".sb", path + ".unclean")
            superblock.clear_clean(path + ".unclean")
            setattr(self, name, path)

    def conf(self, name, **conf):
        with open(getattr(self, name) + ".conf", "w") as f:
            json.dump(conf, f)

    def calls(self, name):
        try:
            with open(getattr(self, name) + ".log") as f:
                return [json.loads(line) for line in f]
        except FileNotFoundError:
            return []


SIZE = 2 << 20  # images of the stand-ins: room for both superblock copies


class Build(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.out = os.path.join(tmp.name, "out")
        self.e = Engines(tmp.name)
        patch = mock.patch.object(build, "IMAGE_SIZE", SIZE)
        patch.start()
        self.addCleanup(patch.stop)

    def build(self, *argv, engines=("bcachefs", "writer", "fixture"), out=None):
        given = [a for name in engines for a in ("--%s-bin" % name, getattr(self.e, name))]
        return run("build", "--out", out or self.out, *given, *argv)

    def index(self, out=None):
        with open(os.path.join(out or self.out, "index.json")) as f:
            return json.load(f)

    def test_rows_their_images_manifests_and_index(self):
        code, out, err = self.build("--row", "future-major", "--row", "scrypt-huge", "--row", "drop-subvol",
                                    "--row", "multi-2dev", "--row", "compress-lz4")
        self.assertEqual((code, err), (0, ""), out)
        index = self.index()
        # the bases first, each refusal and damaged row after them, in `bti list` order
        self.assertEqual(list(index["rows"]), sorted(index["rows"]))  # sort_keys
        self.assertEqual(re.findall(r"(?m)^(\S+) +built", out),
                         ["v1.40-plain", "compress-lz4", "multi-2dev", "encrypted", "snapshots", "future-major",
                          "scrypt-huge", "drop-subvol"])
        self.assertEqual({r: e["requested"] for r, e in index["rows"].items() if not e["requested"]},
                         {"v1.40-plain": False, "encrypted": False, "snapshots": False})
        self.assertEqual(index["schema"], 1)
        self.assertEqual(set(index["engines"]), {"bcachefs", "writer", "fixture"})
        self.assertEqual(index["engines"]["bcachefs"]["version"], "9.9-stand-in")
        self.assertEqual(index["engines"]["bcachefs"]["sha256"], build.file_sha(self.e.bcachefs))
        for row, e in index["rows"].items():
            self.assertEqual(e["status"], "built", row)
            for img in e["images"]:
                path = os.path.join(self.out, row, img["name"])
                self.assertEqual((img["sha256"], img["bytes"]), (build.file_sha(path), SIZE))
            if e["manifest"]:  # the committed manifest, byte for byte
                tree = rows.tree_of(row)
                with open(os.path.join(rows.MANIFESTS, tree + ".tsv"), "rb") as f:
                    committed = f.read()
                with open(os.path.join(self.out, e["manifest"]), "rb") as f:
                    self.assertEqual(f.read(), committed)
                self.assertEqual(e["manifest_sha256"], manifest.hashlib.sha256(committed).hexdigest())
            self.assertFalse(os.path.exists(os.path.join(self.out, row, "tree")))
        self.assertEqual([i["name"] for i in index["rows"]["multi-2dev"]["images"]],
                         ["multi-2dev-0.img", "multi-2dev-1.img"])
        self.assertEqual(index["rows"]["multi-2dev"]["format_args"],
                         ["format", "--source={tree}", "multi-2dev-0.img", "multi-2dev-1.img"])
        self.assertEqual(index["rows"]["future-major"]["base"], "v1.40-plain")
        self.assertIsNone(index["rows"]["future-major"]["manifest"])
        self.assertEqual(index["rows"]["compress-lz4"]["self_checks"], {"list -b extents: compress lz4\\b": True})
        self.assertEqual(index["rows"]["snapshots"]["self_checks"]["fsck -n"], True)
        # the passphrase: of the locked row, and of its refusal copy
        for row in ("encrypted", "scrypt-huge"):
            self.assertEqual(index["rows"][row]["passphrase"], row + "/passphrase")
            with open(os.path.join(self.out, row, "passphrase"), "rb") as f:
                self.assertEqual(f.read(), build.PASSPHRASE)
        # the changes: the superblock, and the fixture's --damage with the row's ops line
        self.assertEqual(superblock.fields(os.path.join(self.out, "future-major", "future-major.img"))["version"],
                         2 << 10)
        with open(os.path.join(self.out, "drop-subvol", "ops.txt")) as f:
            self.assertEqual(f.read(), "drop-subvol /snaps/s2\n")
        fixture = [c for c in self.e.calls("fixture") if c[1] != "version"]
        self.assertEqual([c[1] for c in fixture], [os.path.join(self.out, "snapshots", "snapshots.img"), "--damage"])
        # who formatted what, and what stdin held
        formats = [c for name in ("bcachefs", "writer") for c in self.e.calls(name) if c[1] == "format"]
        self.assertEqual(sorted(c[0] for c in formats), ["bcachefs"] * 4 + ["writer"])
        lock = [c for c in self.e.calls("bcachefs") if c[1] == "set-passphrase"]
        self.assertEqual(lock, [["bcachefs", "set-passphrase", os.path.join(self.out, "encrypted", "encrypted.img"),
                                 build.PASSPHRASE.decode()]])
        listed = [c for c in self.e.calls("bcachefs") if c[1] == "list" and "encrypted.img" in c[-2]]
        self.assertTrue(listed and all(c[-1] == build.PASSPHRASE.decode() for c in listed))
        with open(os.path.join(self.out, "index.json")) as f:
            self.assertEqual(f.read(), json.dumps(index, indent=1, sort_keys=True) + "\n")

    def test_a_missing_writer_or_fixture_blocks_its_rows_and_only_those(self):
        code, out, _ = self.build("--row", "compress-lz4", "--row", "dangling-subvol", "--row", "names",
                                  engines=("bcachefs",))
        self.assertEqual(code, 3, out)
        self.assertRegex(out, r"(?m)^compress-lz4 +BLOCKED: needs --writer-bin BIN: writer/build-writer.sh")
        self.assertRegex(out, r"(?m)^snapshots +BLOCKED: needs --fixture-bin BIN: fixture/build.sh --tools")
        self.assertRegex(out, r"(?m)^dangling-subvol +BLOCKED: needs --fixture-bin")
        self.assertIn("1 done, 0 failed, 3 blocked", out)
        status = {r: e["status"] for r, e in self.index()["rows"].items()}
        self.assertEqual(status, {"compress-lz4": "blocked", "snapshots": "blocked", "dangling-subvol": "blocked",
                                  "names": "built"})

    def test_without_bcachefs_everything_is_blocked(self):
        code, out, _ = self.build("--profile", "refusals", engines=())
        self.assertEqual(code, 3)
        self.assertIn("0 done, 0 failed, 9 blocked", out)
        code, out, _ = run("build", "--out", self.out, "--row", "names", "--bcachefs-bin",
                           os.path.join(self.tmp, "not-there"))
        self.assertEqual(code, 3)
        self.assertIn("--bcachefs-bin %s: not an executable file" % os.path.join(self.tmp, "not-there"), out)

    def test_a_failed_self_check_fails_its_row_and_the_rows_made_from_it(self):
        self.e.conf("bcachefs", bare=["extents"], fsck=1)
        code, out, _ = self.build("--row", "compress-zstd", "--row", "drop-subvol", "--row", "names")
        self.assertEqual(code, 1, out)
        self.assertRegex(out, r"(?m)^compress-zstd +FAIL: Failed: self-check: no key in extents shows")
        self.assertRegex(out, r"(?m)^snapshots +FAIL: Failed: self-check: fsck -n exited 1")
        self.assertRegex(out, r"(?m)^drop-subvol +FAIL: its base row snapshots was not built")
        self.assertEqual(self.index()["rows"]["names"]["status"], "built")

    def test_a_failure_wins_over_a_block(self):
        self.e.conf("fixture", fixture=1)
        code, out, _ = self.build("--row", "snapshots", "--row", "compress-lz4", engines=("bcachefs", "fixture"))
        self.assertEqual(code, 1, out)
        self.assertRegex(out, r"(?m)^snapshots +FAIL: Failed: .*fixture.* exited 1")

    def test_no_self_check_runs_none(self):
        self.e.conf("bcachefs", bare=["extents"])
        self.assertEqual(self.build("--row", "compress-zstd", "--no-self-check")[0], 0)
        self.assertIsNone(self.index()["rows"]["compress-zstd"]["self_checks"])

    def test_reuse_takes_the_images_there_and_keep_tree_keeps_the_tree(self):
        self.assertEqual(self.build("--row", "future-major")[0], 0)
        before = self.index()
        n = len(self.e.calls("bcachefs"))
        code, out, _ = self.build("--row", "future-major", "--reuse", "--keep-tree")
        self.assertEqual(code, 0, out)
        self.assertEqual([c[1] for c in self.e.calls("bcachefs")[n:]], ["version"])  # no format, no change
        after = self.index()
        self.assertEqual({r: e["status"] for r, e in after["rows"].items()},
                         {"v1.40-plain": "reused", "future-major": "reused"})
        for r in after["rows"]:
            self.assertEqual(after["rows"][r]["images"], before["rows"][r]["images"])
        self.assertTrue(os.path.isdir(os.path.join(self.out, "v1.40-plain", "tree", "files")))
        # a base made again makes its changed copies again
        os.remove(os.path.join(self.out, "v1.40-plain", "v1.40-plain.img"))
        self.assertEqual(self.build("--row", "future-major", "--reuse")[0], 0)
        self.assertEqual({r: e["status"] for r, e in self.index()["rows"].items()},
                         {"v1.40-plain": "built", "future-major": "built"})

    def test_the_default_is_the_smoke_profile(self):
        code, out, _ = self.build(engines=("bcachefs",))
        self.assertEqual(code, 0, out)
        index = self.index()
        self.assertEqual({r: e["profile"] for r, e in index["rows"].items()}, {"smoke": "smoke"})
        self.assertIn("--fs_label=abfs-smoke", self.e.calls("bcachefs")[1])
        self.assertEqual(sorted(os.listdir(os.path.join(self.out, "smoke"))),
                         ["manifest.tsv", "smoke.abfs.manifest", "smoke.img"])

    def test_a_clear_key_row(self):
        row = "smoke-encrypted"
        d = os.path.join(self.out, row)
        img, clear = os.path.join(d, row + ".img"), os.path.join(d, row + "-clear-key.img")
        code, out, _ = self.build("--row", row)
        self.assertEqual(code, 0, out)
        with open(img, "rb") as f, open(clear, "rb") as g:
            locked, before = f.read(), g.read()
        self.assertEqual((locked[-6:], before[-6:]), (b"LOCKED", bytes(6)))  # copied before set-passphrase
        phrase = b"androidbcachefs test passphrase\n"
        with open(os.path.join(d, "passphrase"), "rb") as f:
            self.assertEqual(f.read(), phrase)
        calls = self.e.calls("bcachefs")
        self.assertEqual([c for c in calls if c[1] == "set-passphrase"],
                         [["bcachefs", "set-passphrase", img, phrase.decode()]])
        self.assertEqual([c[-1] for c in calls if c[1] == "list" and clear in c], [""])
        e = self.index()["rows"][row]
        self.assertEqual([i["name"] for i in e["images"]], [row + ".img"])
        self.assertEqual(e["clear_key"], {"name": row + "-clear-key.img", "sha256": build.file_sha(clear),
                                          "bytes": SIZE})
        self.assertIs(e["self_checks"]["clear key: files listed without a passphrase"], True)
        self.assertIn("reused", self.build("--row", row, "--reuse")[1])
        os.remove(clear)  # half of the row's images is not enough to reuse it
        self.assertIn("built", self.build("--row", row, "--reuse")[1])
        self.assertTrue(os.path.exists(clear))
        self.e.conf("bcachefs", bare=["dirents"])
        code, out, _ = self.build("--row", row)
        self.assertEqual(code, 1)
        self.assertIn("smoke-encrypted-clear-key.img does not open without a passphrase", out)
        self.e.conf("bcachefs")
        self.assertEqual(self.build("--row", row)[0], 0)
        code, out, err = run("pack", "--out", os.path.join(self.tmp, "p"), "--from", self.out)
        self.assertEqual(code, 0, err)
        packed = build.read_index(os.path.join(self.tmp, "p"))["rows"][row]
        self.assertEqual((packed["clear_key"]["file"], packed["abfs_manifest"], len(packed["images"])),
                         (row + "-clear-key.img.gz", row + ".abfs.manifest", 1))
        self.assertEqual(sorted(os.listdir(os.path.join(self.tmp, "p"))), [
            "index.json"] + [row + s for s in ("-clear-key.img.gz", ".abfs.manifest", ".img.gz", ".passphrase",
                                               ".tsv")])

    def test_a_row_s_own_image_size(self):
        with mock.patch.dict(rows.ROWS["smoke"], size=2 * SIZE):
            self.assertEqual(self.build("--row", "smoke")[0], 0)
        self.assertEqual(self.index()["rows"]["smoke"]["images"][0]["bytes"], 2 * SIZE)

    def test_the_abfs_manifest_where_the_format_can_carry_the_row(self):
        stale = os.path.join(self.out, "names", "names.abfs.manifest")
        os.makedirs(os.path.dirname(stale))
        with open(stale, "w"):
            pass
        code, out, _ = self.build("--row", "smoke", "--row", "names", "--row", "future-major")
        self.assertEqual(code, 0, out)
        got = {r: (e["abfs_manifest"], e["abfs_skipped"]) for r, e in self.index()["rows"].items()}
        self.assertEqual(got["smoke"], ("smoke/smoke.abfs.manifest", None))
        self.assertEqual(got["future-major"], (None, None))  # no manifest of its own
        self.assertIsNone(got["names"][0])
        self.assertIn("a tab or newline in its path", got["names"][1])
        self.assertIn("special-fifo: kind p", got["v1.40-plain"][1])
        self.assertFalse(os.path.exists(stale))
        with open(os.path.join(self.out, "smoke", "smoke.abfs.manifest"), "rb") as f:
            self.assertIn(b"\nd\t-\t-\tlost+found\t-\n", f.read())

    def test_partition_rows(self):
        code, out, _ = self.build("--row", "partition-gpt", "--row", "partition-mbr", engines=("bcachefs",))
        self.assertEqual(code, 0, out)
        index = self.index()
        smoke = index["rows"]["smoke"]
        self.assertFalse(smoke["requested"])
        self.assertIsNone(smoke["partitions"])
        for row in ("partition-gpt", "partition-mbr"):
            e = index["rows"][row]
            self.assertEqual((e["status"], e["kind"], e["base"], e["tree"]), ("built", "partition", "smoke", "smoke"))
            self.assertEqual(e["change"], "partition 2 of a disk with a table of type " + row[-3:])
            self.assertEqual((e["manifest"], e["manifest_sha256"], e["abfs_manifest"]),
                             (row + "/manifest.tsv", smoke["manifest_sha256"], row + "/%s.abfs.manifest" % row))
            self.assertEqual(sorted(os.listdir(os.path.join(self.out, row))),
                             ["manifest.tsv", row + ".abfs.manifest", row + ".img", "partitions.json"])
            with open(os.path.join(self.out, e["partitions"])) as f:
                what = json.load(f)
            self.assertEqual((what["image"], what["bytes"]), (row + ".img", e["images"][0]["bytes"]))
            fs = what["partitions"][1]
            self.assertEqual((fs["row"], fs["sha256"], fs["bytes"]), ("smoke", smoke["images"][0]["sha256"], SIZE))
            with open(os.path.join(self.out, row, row + ".img"), "rb") as f:
                f.seek(fs["offset"])
                self.assertEqual(build.hashlib.sha256(f.read(fs["bytes"])).hexdigest(), fs["sha256"])
        # reused only with its description and its base
        self.assertEqual(self.build("--row", "partition-gpt", "--reuse")[0], 0)
        self.assertEqual(self.index()["rows"]["partition-gpt"]["status"], "reused")
        os.remove(os.path.join(self.out, "partition-gpt", "partitions.json"))
        self.assertEqual(self.build("--row", "partition-gpt", "--reuse")[0], 0)
        self.assertEqual({r: e["status"] for r, e in self.index()["rows"].items()},
                         {"smoke": "reused", "partition-gpt": "built"})
        path = os.path.join(self.tmp, "p")
        self.assertEqual(run("pack", "--out", path, "--from", self.out, "--row", "partition-gpt")[0], 0)
        self.assertEqual(sorted(os.listdir(path)), ["index.json"] + ["partition-gpt" + s for s in (
            ".abfs.manifest", ".img.gz", ".partitions.json", ".tsv")])
        self.assertEqual(build.read_index(path)["rows"]["partition-gpt"]["partitions"], "partition-gpt.partitions.json")

    def test_a_partition_that_is_not_its_base_s_image_fails(self):
        make = build.partition.make

        def wrong(*args):
            what = make(*args)
            what["partitions"][1]["sha256"] = "0" * 64
            return what
        with mock.patch.object(build.partition, "make", wrong):
            code, out, _ = self.build("--row", "partition-mbr")
        self.assertEqual(code, 1)
        self.assertRegex(out, r"(?m)^partition-mbr +FAIL: Failed: partition 2 of .* is not the image of smoke")

    def test_damaged_dirent_is_described(self):
        code, out, _ = self.build("--row", "damaged-dirent", "--row", "drop-subvol")
        self.assertEqual(code, 0, out)
        index = self.index()["rows"]
        e = index["damaged-dirent"]
        self.assertEqual((e["base"], e["kind"], e["manifest"], e["damaged"]),
                         ("smoke-mixed", "damaged", None, "damaged-dirent/damaged.tsv"))
        self.assertIsNone(index["drop-subvol"]["damaged"])
        with open(os.path.join(self.out, "damaged-dirent", "ops.txt")) as f:
            self.assertEqual(f.read(), "dangling-dirent /mixed/ghost 999999\n")
        with open(os.path.join(self.out, e["damaged"])) as f:
            text = f.read()
        self.assertIn("\nmixed/ghost\tdamaged\nmixed/large-300k.bin\thealthy\n", text)
        path = os.path.join(self.tmp, "p")
        self.assertEqual(run("pack", "--out", path, "--from", self.out, "--row", "damaged-dirent")[0], 0)
        with open(os.path.join(path, "damaged-dirent.damaged.tsv")) as f:
            self.assertEqual(f.read(), text)

    def test_rows_of_several_ops_and_one_without_a_shutdown(self):
        code, out, _ = self.build("--row", "wrong-entries", "--row", "cut-off", "--row", "cut-off-clean")
        self.assertEqual(code, 0, out)
        index = self.index()["rows"]
        self.assertEqual(index["trust"]["status"], "built")
        self.assertIn("; cut-off inserted /cut/finished.bin 4096 8192, no shutdown", index["cut-off"]["change"])
        for row, options, clean in (("wrong-entries", ["--damage"], 1), ("cut-off", ["--damage", "--crash"], 0),
                                    ("cut-off-clean", ["--damage"], 1)):
            img, ops = [os.path.join(self.out, row, n) for n in (row + ".img", "ops.txt")]
            self.assertIn(["fixture"] + options + [img, ops, ""], self.e.calls("fixture"))
            self.assertEqual(superblock.fields(img)["clean"], clean)
            with open(ops) as f:
                self.assertEqual(f.read(), rows.DAMAGED[row][1] + "\n")

    def test_a_crash_that_left_a_clean_image_fails(self):
        shutil.copyfile(self.e.fixture + ".sb", self.e.fixture + ".unclean")
        code, out, _ = self.build("--row", "cut-off")
        self.assertEqual(code, 1)
        self.assertRegex(out, r"(?m)^cut-off +FAIL: Failed: the clean bit of .* is not what the row wants")

    def test_a_node_row(self):
        self.e.conf("bcachefs", texts=dict(node_texts(), **{"list -b dirents":
                    node_texts()["list -b dirents"] + "u64s 7 type dirent 4096:9:U32_MAX : block -> 7 type blk\n"}))
        with open(self.e.bcachefs + ".sb", "wb") as f:
            f.write(sb_bytes().ljust(NODE_AT, b"\0") + node_bytes())
        code, out, _ = self.build("--row", "damaged-inodes")
        self.assertEqual(code, 0, out)
        e = self.index()["rows"]["damaged-inodes"]
        self.assertEqual((e["base"], e["kind"], e["change"], e["ops"]), (
            "trust", "damaged", "a bit of the btree node with the inode of /many/d07", None))
        with open(os.path.join(self.out, e["damaged"])) as f:
            self.assertEqual(f.read(), "# path\tstate (bytes as \\xHH)\nmany/d07\tdamaged\n"
                                       "many/d07/f\\x20x\tsame-node\nmany/d07/f00.txt\tsame-node\n")
        images = []
        for row in ("trust", "damaged-inodes"):
            with open(os.path.join(self.out, row, row + ".img"), "rb") as f:
                images.append(f.read())
        self.assertEqual(images[1], images[0].replace(node_bytes(), node_bytes(0o40754)))
        # reused only with its description
        for there, status in ((True, "reused"), (False, "built")):
            if not there:
                os.remove(os.path.join(self.out, e["damaged"]))
            self.assertEqual(self.build("--row", "damaged-inodes", "--reuse")[0], 0)
            self.assertEqual(self.index()["rows"]["damaged-inodes"]["status"], status)

    def test_what_build_refuses(self):
        for argv, want in ((["--row", "names"], None),
                           (["--row", "dev-plain"], "device rows are trees only"),
                           (["--row", "nope"], "no such row: nope"),
                           (["--profile", "nope"], "no such profile: nope"),
                           (["--profile", "device-trees"], "device rows are trees only")):
            for out in ([self.out] if want else [ROOT, os.path.join(ROOT, "x"), "/proc/x"]):
                code, _, err = run("build", "--out", out, "--bcachefs-bin", self.e.bcachefs, *argv)
                self.assertEqual(code, 2, (argv, out))
                self.assertIn(want or "give a directory elsewhere", err)
        self.assertFalse(os.path.exists(self.out))
        self.assertFalse(os.path.exists(os.path.join(ROOT, "x")))
        with open(self.out, "w"):
            pass
        code, _, err = run("build", "--out", self.out, "--row", "names")
        self.assertEqual(code, 2)
        self.assertIn("not a directory", err)


class Select(unittest.TestCase):
    def test_windi_full_is_20_7_3_and_bases_come_first(self):
        order, profile_of, asked = build.select(["windi-full"], [])
        self.assertEqual(len(order), 30)
        self.assertEqual(order, list(rows.WINDI_ROWS) + list(rows.REFUSALS) + list(rows.WINDI_DAMAGED))
        self.assertEqual(set(profile_of.values()), {"windi-full"})
        self.assertEqual(asked, set(order))

    def test_profiles_and_rows_add_up(self):
        order, profile_of, asked = build.select(["old-versions"], ["subvol-loop", "v1.0-empty"])
        self.assertEqual(order, ["v%s-empty" % v for v in rows.OLD_VERSIONS] + ["snapshots", "subvol-loop"])
        self.assertEqual((profile_of["v1.0-empty"], profile_of["subvol-loop"], profile_of["snapshots"]),
                         ("old-versions", None, None))
        self.assertNotIn("snapshots", asked)

    def test_format_cmd(self):
        self.assertEqual(build.format_cmd("dev-replicas-small", "B", "T", ["a", "b"]),
                         ["B", "format", "--source=T", "--replicas=2", "--fs_size=128M", "a", "--fs_size=128M", "b"])
        self.assertEqual(build.format_cmd("v1.9-empty", "B", "T", ["a"]), ["B", "format", "--version=1.9", "a"])

    def test_every_needed_engine_has_a_way_to_get_it(self):
        self.assertEqual({e for r in rows.names() for e in rows.needs(r)}, set(build.HOW))


class Pack(unittest.TestCase):
    ROWS = ("--row", "future-major", "--row", "encrypted", "--row", "multi-2dev")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.src = os.path.join(tmp.name, "built")
        self.e = Engines(tmp.name)
        with mock.patch.object(build, "IMAGE_SIZE", SIZE):
            code, out, _ = run("build", "--out", self.src, "--bcachefs-bin", self.e.bcachefs, *self.ROWS)
        self.assertEqual(code, 0, out)
        self.built = build.read_index(self.src)

    def pack(self, name, *argv):
        out = os.path.join(self.tmp, name)
        return (*run("pack", "--out", out, "--from", self.src, *argv), out)

    def test_round_trip(self):
        code, out, err, path = self.pack("p")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("4 rows", out)
        index = build.read_index(path)
        self.assertEqual(set(index["rows"]), {"v1.40-plain", "future-major", "encrypted", "multi-2dev"})
        self.assertEqual(index["engines"], self.built["engines"])
        names = []
        for row, e in index["rows"].items():
            for img in e["images"]:
                with gzip.open(os.path.join(path, img["file"])) as f:
                    self.assertEqual(manifest.hashlib.sha256(f.read()).hexdigest(), img["sha256"])
                names.append(img["file"])
            if e["manifest"]:
                self.assertEqual(e["manifest"], row + ".tsv")
                self.assertEqual(build.file_sha(os.path.join(path, e["manifest"])), e["manifest_sha256"])
        self.assertEqual(index["rows"]["encrypted"]["passphrase"], "encrypted.passphrase")
        self.assertEqual(sorted(os.listdir(path)), sorted(names + [
            "index.json", "v1.40-plain.tsv", "encrypted.tsv", "multi-2dev.tsv", "encrypted.passphrase"]))
        self.assertIsNone(index["rows"]["encrypted"]["abfs_manifest"])  # its FIFO
        # the same bytes every time
        code, _, _, again = self.pack("again")
        for name in os.listdir(path):
            self.assertEqual(build.file_sha(os.path.join(path, name)), build.file_sha(os.path.join(again, name)))

    def test_rows_asked_for(self):
        code, _, _, path = self.pack("p", "--row", "future-major")
        self.assertEqual(code, 0)
        self.assertEqual(sorted(os.listdir(path)), ["future-major.img.gz", "index.json"])

    def test_what_pack_refuses(self):
        self.assertEqual(self.pack("a", "--row", "names")[:1] + ("no row names" in self.pack("b", "--row", "names")[2],),
                         (2, True))
        os.makedirs(os.path.join(self.tmp, "full", "x"))
        code, _, err, _ = self.pack("full")
        self.assertEqual(code, 2)
        self.assertIn("give a new or empty directory", err)
        code, _, err = run("pack", "--out", os.path.join(ROOT, "x"), "--from", self.src)[:3]
        self.assertEqual(code, 2)
        self.assertFalse(os.path.exists(os.path.join(ROOT, "x")))
        with open(os.path.join(self.src, "encrypted", "encrypted.img"), "r+b") as f:
            f.write(b"changed")
        code, _, err, _ = self.pack("changed")
        self.assertEqual(code, 1)
        self.assertIn("not the image", err)

    def test_a_row_not_built_is_not_packed(self):
        with mock.patch.object(build, "IMAGE_SIZE", SIZE):
            run("build", "--out", self.src, "--bcachefs-bin", self.e.bcachefs, "--row", "compress-lz4")
        code, _, err, _ = self.pack("p", "--row", "compress-lz4")
        self.assertEqual(code, 1)
        self.assertIn("compress-lz4 (blocked)", err)
        code, _, err, path = self.pack("q")
        self.assertEqual(code, 0)
        self.assertEqual(list(build.read_index(path)["rows"]), [])


class Engine(unittest.TestCase):
    def test_a_program_without_version_has_none(self):
        info = build.engine_info("/bin/false")
        self.assertIsNone(info["version"])
        self.assertEqual(info["sha256"], build.file_sha("/bin/false"))

    def test_git_state_outside_a_checkout(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(build.git_state(d), {"commit": None, "dirty": None})

    def test_git_state_here(self):
        state = build.git_state(ROOT)
        if state["commit"] is None:
            self.skipTest("not a git checkout")
        self.assertRegex(state["commit"], "^[0-9a-f]{40}$")
        self.assertIsInstance(state["dirty"], bool)
        self.assertEqual(subprocess.run(["git", "-C", ROOT, "rev-parse", "HEAD"], capture_output=True).stdout
                         .decode().strip(), state["commit"])


if __name__ == "__main__":
    unittest.main()
