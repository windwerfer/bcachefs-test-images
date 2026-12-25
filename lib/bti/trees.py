# SPDX-License-Identifier: GPL-2.0-only
"""Seeded directory trees for the corpus rows, and their manifests (docs/contracts/test-images.md).

Every byte, mode and time of a tree comes from the row's seed, so a manifest is the same on every
host: every mode and mtime is set, a directory's size is not recorded.

From winbcachefs bd3971c scripts/corpus/trees.py. The manifest half (kind_of, manifest, esc, unesc,
write_manifest, read_manifest) is in manifest.py now, unchanged, and imported back here.
"""

import hashlib
import os
import random
import shutil

from .manifest import esc, kind_of, manifest, read_manifest, unesc, write_manifest  # noqa: F401

SEED = 20261206
MTIME_BASE = 1_700_000_000

TEXT = (b"bcachefs on Windows reads what Linux wrote. " * 3 + b"\n")
DIR_MODE = 0o755
FIFO_MODE = 0o644


def mtime_ns(rng):
    return (MTIME_BASE + rng.randrange(0, 10**8)) * 10**9 + rng.randrange(0, 10**9)


def put(root, rel, data, mode, rng):
    p = os.path.join(root, os.fsdecode(rel))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(data)
    os.chmod(p, mode)
    os.utime(p, ns=(mtime_ns(rng), mtime_ns(rng)))


def link(root, rel, target, rng):
    p = os.path.join(root, os.fsdecode(rel))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    os.symlink(os.fsdecode(target), p)
    t = mtime_ns(rng)
    os.utime(p, ns=(t, t), follow_symlinks=False)


def gen_plain(root, rng):
    sizes = [0, 1, 511, 512, 513, 4095, 4096, 4097, 65537, 300_000, 1_500_000]
    for n in sizes:
        put(root, b"files/size-%d.bin" % n, rng.randbytes(n), 0o644, rng)
    for d in range(4):
        sub = b"/".join(b"d%d" % k for k in range(d + 1))
        for j in range(3):
            put(root, sub + b"/f%d.txt" % j, TEXT * rng.randrange(1, 50), 0o600 + j * 0o44, rng)
    put(root, b"modes/exec.sh", b"#!/bin/sh\necho hi\n", 0o755, rng)
    put(root, b"modes/readonly", b"ro\n", 0o444, rng)
    os.makedirs(os.path.join(root, "empty-dir"))
    link(root, b"links/relative", b"../files/size-1.bin", rng)
    link(root, b"links/absolute", b"/etc/hostname", rng)
    link(root, b"links/dangling", b"nowhere/at/all", rng)
    fifo = os.path.join(root, "special-fifo")
    os.mkfifo(fifo)
    os.chmod(fifo, FIFO_MODE)
    t = mtime_ns(rng)
    os.utime(fifo, ns=(t, t))


def gen_bulk(root, rng):
    """gen_plain's shapes and 44 MiB of larger files: extents over many buckets, and on every member
    of a multi-device filesystem."""
    gen_plain(root, rng)
    for i, mib in enumerate([16, 8, 4, 4, 4, 2, 2, 1, 1, 1, 1]):
        put(root, b"bulk/%02d-%dMiB.bin" % (i, mib), rng.randbytes(mib << 20), 0o644, rng)


def gen_compressible(root, rng):
    for i in range(6):
        words = [rng.choice([b"alpha", b"beta", b"gamma", b"delta", b"\n"]) for _ in range(20000 * (i + 1))]
        put(root, b"text/%d.txt" % (i,), b" ".join(words), 0o644, rng)
    put(root, b"zeros.bin", bytes(700_000), 0o644, rng)
    put(root, b"incompressible.bin", rng.randbytes(400_000), 0o644, rng)
    put(root, b"small.txt", TEXT, 0o644, rng)


NAMES = [
    b"plain.txt", b"caf\xc3\xa9 \xe2\x98\x95.txt", b"bad-utf8-\xff\xfe", b"trunc-\xe2\x82",
    b"colon:name", b"question?", b"star*", b"pipe|", b"lt<gt>", b'quote"', b"back\\slash",
    b"trailing.", b"trailing ", b"CON", b"nul.txt", b"com1", b"Readme", b"README",
    b"tab\tname", b"nl\nname", b"x" * 255, b"\x01ctrl",
]


def gen_names(root, rng):
    for i, n in enumerate(NAMES):
        put(root, b"n/" + n, b"%d\n" % i, 0o644, rng)
    put(root, b"deep/" + b"/".join(b"level%02d" % k for k in range(40)) + b"/leaf", b"deep\n", 0o644, rng)


def gen_empty(root, rng):
    """No tree: the image is formatted empty (`--version` refuses `--source`)."""


def gen_many(root, rng):
    """Enough small files that writing them takes the oracle about a second: the unclean row
    kills it halfway."""
    for i in range(6000):
        put(root, b"d%d/f%05d" % (i % 8, i), rng.randbytes(rng.randrange(0, 4096)), 0o644, rng)


# Names whose upper- and lower-case forms casefold to themselves (no collisions inside a directory).
CASEFOLD_NAMES = ["ReadMe.TXT", "Stra\u00dfe.txt", "\u00c9COLE", "MiXeD/Sub/File.Dat", "\u03a9mega.bin",
                  "lower/only.txt"]


def gen_casefold(root, rng):
    for i, n in enumerate(CASEFOLD_NAMES):
        put(root, n.encode(), b"%d: %s\n" % (i, n.encode()), 0o644, rng)


def gen_bigdir(root, rng):
    """One directory spanning several dirent btree nodes (10 at the default 256k node size)."""
    for i in range(5000):
        put(root, b"big/entry-%05d-%s" % (i, b"n" * (i % 40)), b"%d\n" % (i,), 0o644, rng)


def gen_snapshots(root, rng):
    """What `format --source` writes before the fixture ops: the live files, their "version 2" in
    .stage/ (renamed over them later, so their content and mtime come from here), an empty snaps/."""
    for rel in (b"base/a", b"base/b", b"base/c", b"base/sub/d", b"base/sub/e", b".stage/a.v2",
                b".stage/d.v2", b"keep/k"):
        put(root, rel, rng.randbytes(rng.randrange(1, 20000)), rng.choice((0o644, 0o600, 0o755)), rng)
    os.makedirs(os.path.join(root, "snaps"))


DEEP_SNAPSHOTS = 72  # each takes two snapshot IDs: the oldest is more than 128 IDs from the newest


def gen_snapshots_deep(root, rng):
    put(root, b"data/cur", b"v00\n", 0o644, rng)
    for i in range(1, DEEP_SNAPSHOTS + 1):
        put(root, b".stage/v%02d" % i, b"v%02d\n" % i + rng.randbytes(rng.randrange(0, 600)), 0o644, rng)
    os.makedirs(os.path.join(root, "snaps"))


# The smoke kinds: another consumer's trees, the bytes, names and targets as its own script makes them.
# Data is SHAKE-256 of a fixed seed; the row's rng gives only the times. SMOKE_SEED is part of the bytes.
SMOKE_SEED = b"androidbcachefs smoke "


def shake(name, n):
    return hashlib.shake_256(SMOKE_SEED + name).digest(n)


def gen_smoke(root, rng):
    for rel, data in (
            (b"hello.txt", b"Hello from androidbcachefs.\n"),
            (b"empty", b""),
            (b"random-1m.bin", shake(b"random-1m", 1 << 20)),
            (b"large-5m.bin", shake(b"large-5m", (5 << 20) + 123)),
            (b"nested/top.txt", b"one level down\n"),
            (b"nested/level1/mid.txt", b"two levels down\n"),
            (b"nested/level1/level2/deep.txt", b"three levels down\n"),
            (b"nested/level1/level2/odd-4097.bin", shake(b"odd-4097", 4097)),
            ("gr\u00fc\u00dfe-\u65e5\u672c.txt".encode(), "Gr\u00fc\u00dfe, \u65e5\u672c\n".encode())):
        put(root, rel, data, 0o644, rng)
    link(root, b"link-to-hello", b"hello.txt", rng)


def gen_smoke_compressible(root, rng):
    """gen_smoke, text that compresses well over several extents, zeros, and a file half noise."""
    gen_smoke(root, rng)
    lines = b"".join(b"line %06d: the same words again and again\n" % i for i in range(100000))
    put(root, b"compressible/text-4m.txt", lines, 0o644, rng)
    put(root, b"compressible/zeroes-3m.bin", bytes(3 << 20), 0o644, rng)
    put(root, b"compressible/mixed.bin", shake(b"mixed", 300000) + lines[:700000], 0o644, rng)


def gen_smoke_many(root, rng):
    """gen_smoke and 10,000 small files in one directory."""
    gen_smoke(root, rng)
    for i in range(10000):
        put(root, b"many/file-%05d" % i, b"file %d\n" % i, 0o644, rng)


def gen_usb_stick(root, rng):
    """gen_smoke and one large file of an odd length: many full-size reads in a row."""
    gen_smoke(root, rng)
    put(root, b"large-128m.bin", shake(b"large-128m", (128 << 20) + 4097), 0o644, rng)


# links/: the consumer's own names and targets (its image script's kind `links`), in its order.
LINKS = ((b"dir", b"../nested"), (b"chain", b"dir/level1"), (b"chain2", b"chain"), (b"up", b".."),
         (b"broken", b"missing/"), (b"escape", b"../.."), (b"absolute", b"/etc"), (b"loop-a", b"loop-b/"),
         (b"loop-b", b"loop-a/"))
CHAIN = 41  # links in symlinks/chain: one more than Linux follows (MAXSYMLINKS, 40)
TARGET_MAX = 4095  # the longest target symlink(2) takes: PATH_MAX less its NUL


def gen_symlinks(root, rng):
    """gen_smoke, links/ (LINKS) and symlinks/: links to a file and a directory, out of the root, to
    nothing, to themselves, a chain too long to follow, a target as long as Linux allows."""
    gen_smoke(root, rng)
    for name, target in LINKS:
        link(root, b"links/" + name, target, rng)
    put(root, b"symlinks/c/file.txt", b"the end of the chain\n", 0o644, rng)
    for name, target in (
            (b"to-file", b"c/file.txt"), (b"to-dir", b"c"), (b"a/b", b"../c"),
            (b"escape", b"../../../etc/passwd"), (b"absolute", b"/etc/passwd"), (b"dangling", b"nowhere/at/all"),
            (b"self", b"self"), (b"loop-a", b"loop-b"), (b"loop-b", b"loop-a"),
            (b"long-target", (b"d" * 254 + b"/") * 16 + b"f" * (TARGET_MAX - 16 * 255))):
        link(root, b"symlinks/" + name, target, rng)
    for i in range(CHAIN):  # 00 -> 01 -> ... -> 40 -> the file
        target = b"%02d" % (i + 1) if i + 1 < CHAIN else b"../c/file.txt"
        link(root, b"symlinks/chain/%02d" % i, target, rng)


def gen_smoke_mixed(root, rng):
    """gen_smoke and mixed/, healthy entries of each kind: damaged-dirent adds a dirent to nothing there."""
    gen_smoke(root, rng)
    for i in range(8):
        put(root, b"mixed/file-%d.txt" % i, b"healthy file %d\n" % i, 0o644, rng)
    put(root, b"mixed/large-300k.bin", shake(b"mixed-300k", 300_000), 0o644, rng)
    put(root, b"mixed/sub/below.txt", b"below the damaged directory\n", 0o644, rng)
    link(root, b"mixed/link", b"file-0.txt", rng)


MANY_DIRS, MANY_FILES = 12, 50  # of many/ in the row trust: enough inodes for several of its 64 KiB btree nodes


def gen_trust(root, rng):
    """Small files of which no two are the same, for the rows whose directories, inodes and data do not agree:
    a directory for each kind of damage with healthy neighbours, and many/, to fill btree nodes."""
    def small(rel, size=0):
        put(root, rel, b"this is /" + rel + b"\n" + rng.randbytes(size), 0o644, rng)

    for rel in (b"names/good.txt", b"names/folder/inside.txt", b"names/last.txt",
                b"kinds/file-as-folder", b"kinds/file-as-link", b"kinds/folder-as-file/inside.txt", b"kinds/good.txt",
                b"links/a/first", b"links/a/kept", b"links/a/early", b"links/a/moved", b"links/a/one", b"links/a/lost",
                b"links/b/good.txt", b"dirs/old/inside.txt", b"dirs/old/deeper/inside.txt", b"text/good.txt"):
        small(rel)
    for name in (b"truncated", b"inserted", b"collapsed", b"finished", b"good"):
        small(b"cut/" + name + b".bin", 40_000)
    for name, target in ((b"kinds/link-as-file", b"good.txt"), (b"text/gone", b"good.txt"), (b"text/longer", b"good.txt"),
                         (b"text/right", b"good.txt")):
        link(root, name, target, rng)
    for d in ("nodes", "vols", "snaps"):
        os.makedirs(os.path.join(root, d))
    for i in range(MANY_DIRS):
        for j in range(MANY_FILES):
            small(b"many/d%02d/f%02d.txt" % (i, j))


GENERATORS = {"plain": gen_plain, "bulk": gen_bulk, "compressible": gen_compressible, "names": gen_names,
              "empty": gen_empty, "many": gen_many, "casefold": gen_casefold, "bigdir": gen_bigdir,
              "snapshots": gen_snapshots, "snapshots-deep": gen_snapshots_deep,
              "smoke": gen_smoke, "smoke-compressible": gen_smoke_compressible, "smoke-many": gen_smoke_many,
              "usb-stick": gen_usb_stick, "symlinks": gen_symlinks, "smoke-mixed": gen_smoke_mixed,
              "trust": gen_trust}


# The ops crates/bcw-fixture applies to a formatted image (its ops file: one op per line, words as esc()
# writes them), each a tuple of byte strings.

def ops_snapshots(rng):
    return [
        (b"snapshot", b"/", b"/snaps/s1", b"ro"),              # everything as formatted, .stage too
        (b"rename", b"/.stage/a.v2", b"/base/a"),              # modified after s1
        (b"unlink", b"/base/b"),                               # deleted in live, still in s1
        (b"snapshot", b"/", b"/snaps/s2"),                     # writable; s1 hidden in it
        (b"unlink", b"/snaps/s2/base/c"),                      # deleted in a snapshot only
        (b"rename", b"/snaps/s2/.stage/d.v2", b"/snaps/s2/base/sub/d"),  # modified in a snapshot only
        (b"subvol", b"/vol"),                                  # a fresh, empty subvolume
        (b"mkdir", b"/vol/x"),
        (b"touch", b"/vol/x/empty", b"640", b"%d" % mtime_ns(rng)),
        (b"snapshot", b"/vol", b"/vol/x/nested-snap", b"ro"),  # a snapshot of a subvolume not the root
        (b"unlink", b"/.stage/d.v2"),
        (b"unlink", b"/.stage"),                               # s1 and s2 keep their own .stage
        (b"snapshot", b"/", b"/snaps/s3", b"ro"),              # vol, s1 and s2 hidden in it
    ]


def ops_snapshots_deep(rng):
    ops = []
    for i in range(1, DEEP_SNAPSHOTS + 1):
        ops += [(b"rename", b"/.stage/v%02d" % i, b"/data/cur"), (b"snapshot", b"/", b"/snaps/g%02d" % i, b"ro")]
    return ops + [(b"unlink", b"/.stage")]


def ops_trust(rng):
    """Links, special files and subvolumes, all of them healthy."""
    def t():
        return b"%d" % mtime_ns(rng)

    return [
        (b"link", b"/links/a/first", b"/links/b/second"),
        (b"link", b"/links/a/kept", b"/links/b/removed"),
        (b"unlink", b"/links/b/removed"),                      # the name its inode remembered
        (b"link", b"/links/a/early", b"/links/b/late"),
        (b"rename", b"/links/a/early", b"/links/a/early-renamed"),
        (b"link", b"/links/a/moved", b"/links/b/moved"),
        (b"rename", b"/links/b/moved", b"/links/a/moved-too"),
        (b"link", b"/links/a/one", b"/links/b/two"),
        (b"link", b"/links/b/two", b"/links/three"),
        (b"link", b"/links/a/lost", b"/links/b/lost"),         # wrong-entries drops the second
        (b"rename", b"/dirs/old", b"/dirs/renamed"),
        (b"mknod", b"/nodes/pipe", b"p", b"644", t()),
        (b"mknod", b"/nodes/socket", b"s", b"600", t()),
        (b"mknod", b"/nodes/char", b"c:1:3", b"666", t()),
        (b"mknod", b"/nodes/block", b"b:7:300", b"660", t()),
        (b"subvol", b"/vols/a"),
        (b"touch", b"/vols/a/empty", b"640", t()),
        (b"link", b"/vols/a/empty", b"/vols/a/empty-too"),
        (b"subvol", b"/vols/a/in"),
        (b"touch", b"/vols/a/in/empty", b"600", t()),
        (b"rename", b"/vols/a/in", b"/vols/a/in-renamed"),
        (b"snapshot", b"/vols/a", b"/snaps/of-a", b"ro"),
        (b"subvol", b"/vols/old"),
        (b"touch", b"/vols/old/empty", b"644", t()),
        (b"rename", b"/vols/old", b"/vols/renamed"),
        (b"subvol", b"/vols/gone"),
        (b"touch", b"/vols/gone/empty", b"644", t()),
        (b"snapshot", b"/vols/gone", b"/snaps/of-gone"),
        (b"snapshot", b"/vols/gone", b"/snaps/gone-too", b"ro"),
        (b"delete-subvol", b"/snaps/gone-too"),
        (b"delete-subvol", b"/vols/gone"),
    ]


OPS = {"snapshots": ops_snapshots, "snapshots-deep": ops_snapshots_deep, "trust": ops_trust}


def ops_text(ops):
    return "".join(" ".join(esc(w) for w in op) + "\n" for op in ops)


def dir_entry(perm, mtime="-"):
    return {"kind": "d", "perm": perm, "size": 0, "mtime": mtime, "sha256": "-", "target": None}


class ModelError(Exception):
    """An op the fixture would refuse too."""


class Model:
    """What a reader sees after the fixture ops, from bcachefs' rules alone (not from fs/'s code): a
    subvolume is a map of paths; a snapshot is a copy of its source's map; a subvolume's dirent is
    seen only in the subvolume it was made in (its parent), so a snapshot hides the subvolumes and
    snapshots nested in its source. The root of subvolume 1 holds lost+found (from format)."""

    def __init__(self, m):
        self.trees = {1: {tuple(p.split(b"/")): e for p, e in m.items()}}
        self.trees[1][(b"lost+found",)] = dir_entry(0o700)
        self.root_perm, self.ro, self.next = {1: DIR_MODE}, set(), 2

    def where(self, path):
        """(subvolume, names inside it) of the absolute @path."""
        sv, rel = 1, ()
        for name in [n for n in path.split(b"/") if n]:
            e = self.trees[sv].get(rel + (name,))
            if e is None or e["kind"] == "v" and e["parent"] != sv:
                raise ModelError("%s: no such file" % esc(path))
            if e["kind"] == "v":
                sv, rel = e["child"], ()
            elif e["kind"] == "d":
                rel += (name,)
            else:
                raise ModelError("%s: not a directory" % esc(path))
        return sv, rel

    def place(self, path):
        """(subvolume, names) for a new entry at @path, whose directory must be there and writable."""
        head, _, name = path.rpartition(b"/")
        sv, rel = self.where(head)
        if sv in self.ro:
            raise ModelError("%s: in a read-only snapshot" % esc(path))
        return sv, rel + (name,)

    def add(self, path, e):
        sv, key = self.place(path)
        if key in self.trees[sv]:
            raise ModelError("%s: exists" % esc(path))
        self.trees[sv][key] = e

    def new_subvol(self, path, tree, perm):
        sv = self.next
        self.next += 1
        self.add(path, {"kind": "v", "parent": self.where(path.rpartition(b"/")[0])[0], "child": sv})
        self.trees[sv], self.root_perm[sv] = tree, perm
        return sv

    def apply(self, op):
        verb, args = op[0], op[1:]
        if verb == b"snapshot":
            src, rel = self.where(args[0])
            if rel:
                raise ModelError("%s: not a subvolume's root" % esc(args[0]))
            # the copy is taken before the new dirent is made: it does not hold itself
            sv = self.new_subvol(args[1], dict(self.trees[src]), self.root_perm[src])
            if args[2:] == (b"ro",):
                self.ro.add(sv)
        elif verb == b"subvol":
            self.new_subvol(args[0], {}, DIR_MODE)
        elif verb == b"mkdir":
            self.add(args[0], dir_entry(DIR_MODE))
        elif verb == b"touch":
            self.add(args[0], {"kind": "f", "perm": int(args[1], 8), "size": 0,
                               "mtime": "%d.%09d" % divmod(int(args[2]), 10**9),
                               "sha256": hashlib.sha256(b"").hexdigest(), "target": None})
        elif verb == b"rename":
            self.rename(*args)
        elif verb == b"link":
            sv, key = self.where_file(args[0])
            if self.place(args[1])[0] != sv:
                raise ModelError("%s: in another subvolume than %s" % (esc(args[1]), esc(args[0])))
            self.add(args[1], self.trees[sv][key])
        elif verb == b"mknod":
            self.add(args[0], {"kind": args[1][:1].decode(), "perm": int(args[2], 8), "size": 0,
                               "mtime": "%d.%09d" % divmod(int(args[3]), 10**9), "sha256": "-", "target": None})
        elif verb == b"delete-subvol":
            sv, key = self.place(args[0])
            if self.trees[sv].get(key, {}).get("kind") != "v":
                raise ModelError("%s: not a subvolume's root" % esc(args[0]))
            del self.trees[sv][key]
        elif verb == b"unlink":
            sv, key = self.place(args[0])
            e = self.trees[sv].get(key)
            if e is None or e["kind"] == "v" or any(k[:len(key)] == key and k != key for k in self.trees[sv]):
                raise ModelError("%s: not a file or an empty directory" % esc(args[0]))
            del self.trees[sv][key]
        else:
            raise ModelError("%s: an unknown op" % esc(verb))

    def where_file(self, path):
        """(subvolume, names) of what is no directory at @path."""
        sv, key = self.place(path)
        if self.trees[sv].get(key, {"kind": "d"})["kind"] in "dv":
            raise ModelError("%s: not a file" % esc(path))
        return sv, key

    def rename(self, src, dst):
        (sv, frm), (tsv, to) = self.place(src), self.place(dst)
        tree, e = self.trees[sv], self.trees[sv].get(frm)
        if sv == tsv and e and e["kind"] in "dv" and to not in tree and to[:len(frm)] != frm:
            for key in [k for k in tree if k[:len(frm)] == frm]:
                tree[to + key[len(frm):]] = tree.pop(key)
            return
        if sv != tsv or e is None or e["kind"] != "f" or self.trees[sv].get(to, e)["kind"] != "f":
            raise ModelError("%s -> %s: not a file over a file in one subvolume" % (esc(src), esc(dst)))
        self.trees[sv][to] = self.trees[sv].pop(frm)

    def manifest(self):
        """path -> entry, as a listing from the root shows it (the root's lost+found left out)."""
        out = {}

        def walk(sv, prefix):
            for rel, e in self.trees[sv].items():
                p = b"/".join(prefix + rel)
                if e["kind"] != "v":
                    out[p] = e
                elif e["parent"] == sv:
                    out[p] = dir_entry(self.root_perm[e["child"]])
                    walk(e["child"], prefix + rel)
        walk(1, ())
        del out[b"lost+found"]
        return out


def model(m, ops):
    """@m (a generated tree's manifest) as a reader sees it after @ops."""
    md = Model(m)
    for op in ops:
        md.apply(op)
    return md.manifest()


def gen(row, kind, d, fixture=None):
    """@row's tree (generator @kind) in @d/tree and its manifest in @d/manifest.tsv; with @fixture,
    the ops OPS[fixture] in @d/ops.txt and the manifest as model() has it after them."""
    tree = os.path.join(d, "tree")
    shutil.rmtree(tree, ignore_errors=True)
    os.makedirs(tree)
    rng = random.Random("%s/%d" % (row, SEED))
    GENERATORS[kind](tree, rng)
    # directories last, deepest first, so adding their entries does not move them;
    # same-depth order is the path, not readdir (which differs between hosts)
    for dirpath, _, _ in sorted(os.walk(tree), key=lambda w: (-w[0].count(os.sep), w[0])):
        os.chmod(dirpath, DIR_MODE)
        if dirpath != tree:
            t = mtime_ns(rng)
            os.utime(dirpath, ns=(t, t))
    m = manifest(tree)
    if fixture:
        ops = OPS[fixture](rng)
        with open(os.path.join(d, "ops.txt"), "w") as f:
            f.write(ops_text(ops))
        m = model(m, ops)
    write_manifest(m, os.path.join(d, "manifest.tsv"))
    return tree, m
