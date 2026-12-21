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


GENERATORS = {"plain": gen_plain, "bulk": gen_bulk, "compressible": gen_compressible, "names": gen_names,
              "empty": gen_empty, "many": gen_many, "casefold": gen_casefold, "bigdir": gen_bigdir,
              "snapshots": gen_snapshots, "snapshots-deep": gen_snapshots_deep}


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


OPS = {"snapshots": ops_snapshots, "snapshots-deep": ops_snapshots_deep}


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
        elif verb == b"unlink":
            sv, key = self.place(args[0])
            e = self.trees[sv].get(key)
            if e is None or e["kind"] == "v" or any(k[:len(key)] == key and k != key for k in self.trees[sv]):
                raise ModelError("%s: not a file or an empty directory" % esc(args[0]))
            del self.trees[sv][key]
        else:
            raise ModelError("%s: an unknown op" % esc(verb))

    def rename(self, src, dst):
        (sv, frm), (tsv, to) = self.place(src), self.place(dst)
        e = self.trees[sv].get(frm)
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
