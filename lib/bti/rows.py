# SPDX-License-Identifier: GPL-2.0-only
"""The rows and profiles (docs/rows.md): what each image is made of, never what a reader must make of it.

The image half of winbcachefs's corpus.py ROWS, DEVICE_ROWS, REFUSALS and DAMAGED (bd3971c). What
stays there: whether export must succeed, casefold aliases, every expected exit code and message.
ANDROID_ROWS are another consumer's: the trees, format options, UUID and labels of its own image script.
NEXT_ROWS, NEXT_DAMAGED and PARTITIONS were made here, for both; the TRUST rows for macosbcachefs.
Python data, no TOML: any Python 3.9+.
"""

import os

from . import manifest, superblock, trees

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MANIFESTS = os.path.join(ROOT, "manifests")


# Test-only: it protects generated trees. A row may have its own.
PASSPHRASE = b"test-only passphrase\n"


def R(kind, fmt=(), **kw):
    """A row: generator @kind, extra format arguments, and flags: writer (needs the corpus writer,
    --writer-bin), devices (image files), empty (formatted without a tree), unclean (the format killed
    halfway), dirents_min (dirent btree nodes the image must have), tree (the row whose seed and
    manifest it takes, when not its own), fmt_dev (format arguments before each device), extents
    (patterns the engine's `list -b extents` must show, else the row tests nothing), locked (formatted
    with its key in the clear, then locked with a passphrase), fixture (the trees.OPS the fixture
    applies after format), btree_keys ((btree, pattern) pairs `list -b BTREE` must show), device (a
    real-partition row: only its tree is made here), size (bytes of each image file, when not
    build.IMAGE_SIZE), passphrase (a locked row's line, when not PASSPHRASE), clear_key (a locked row
    whose image from before set-passphrase is kept as ROW-clear-key.img)."""
    spec = dict(kind=kind, fmt=list(fmt), writer=False, devices=1, empty=False, unclean=False, dirents_min=0,
                tree=None, fmt_dev=[], extents=[], locked=False, fixture=None, btree_keys=[], device=False,
                size=None, passphrase=None, clear_key=False)
    unknown = set(kw) - set(spec)
    if unknown:
        raise TypeError("R(): no such field %s" % ", ".join(sorted(unknown)))
    spec.update(kw)
    return spec


# format's own passphrase options leave the tree out: the build adds the passphrase.
ENCRYPTED = ["--encrypted", "--no_passphrase"]
CHACHA20 = rb"csum chacha20_poly1305"

# Subvolume::to_text and Snapshot::to_text (fs/snapshots/) as `list -b` prints them: a ro and a
# writable snapshot of the root, a snapshot of another subvolume, a second snapshot tree (a fresh
# subvolume); for the deep row, a leaf 70 or more levels down.
SNAPSHOT_KEYS = [("subvolumes", rb"creation_parent 1 fs_parent 1 ro snapshot live"),
                 ("subvolumes", rb"creation_parent 1 fs_parent 1 snapshot live"),
                 ("subvolumes", rb"creation_parent ([2-9]|\d\d+) fs_parent \d+ ro snapshot live"),
                 ("snapshots", rb" tree 2 depth 0 ")]
DEEP_KEYS = [("snapshots", rb" subvol 1 tree 1 depth (7\d|[89]\d|\d{3,}) skiplist ")]

# Old on-disk milestones: upstream's format refuses --version with --source ("populating ... upgrades
# it to the current version"), so those images are empty.
OLD_VERSIONS = ["1.0", "1.1", "1.9", "1.24", "1.33", "1.37"]

WINDI_ROWS = {
    "v1.40-plain": R("plain"),
    # The pure engine panics writing lz4 or gzip at upstream 11c35f7: the corpus writer (the pin plus
    # writer-fix.patch) writes them.
    "compress-lz4": R("compressible", ["--compression=lz4"], writer=True, extents=[rb"compress lz4\b"]),
    "compress-gzip": R("compressible", ["--compression=gzip"], writer=True, extents=[rb"compress gzip\b"]),
    "compress-zstd": R("compressible", ["--compression=zstd"], extents=[rb"compress zstd\b"]),
    "names": R("names"),
    **{"v%s-empty" % v: R("empty", ["--version=" + v], empty=True) for v in OLD_VERSIONS},
    "unclean": R("many", unclean=True),
    "casefold": R("casefold", ["--casefold"]),
    "big-dir": R("bigdir", dirents_min=2),
    "multi-2dev": R("plain", devices=2),
    "encrypted": R("plain", ENCRYPTED, tree="v1.40-plain", locked=True, extents=[CHACHA20]),
    "encrypted-zstd": R("compressible", ENCRYPTED + ["--compression=zstd"], tree="compress-zstd", locked=True,
                        extents=[CHACHA20, rb"compress zstd\b"]),
    "encrypted-big-dir": R("bigdir", ENCRYPTED, tree="big-dir", dirents_min=2, locked=True, extents=[CHACHA20]),
    # subvolumes and snapshots, added by the fixture
    "snapshots": R("snapshots", fixture="snapshots", btree_keys=SNAPSHOT_KEYS),
    "snapshots-deep": R("snapshots-deep", fixture="snapshots-deep", btree_keys=SNAPSHOT_KEYS[:1] + DEEP_KEYS),
}

ANDROID_UUID = "8a3c1e52-6b0d-4c3f-9f1e-0123456789ab"


def android(kind, label, fmt=(), **kw):
    """A row with the fixed UUID and the label @label that its consumer's images have."""
    return R(kind, ["--uuid=" + ANDROID_UUID, "--fs_label=" + label] + list(fmt), **kw)


# A label ends in the consumer's own name of the kind, which is not always the row's.
ANDROID_ROWS = {
    "smoke": android("smoke", "abfs-smoke"),
    "smoke-zstd": android("smoke-compressible", "abfs-compressed", ["--compression=zstd"],
                          extents=[rb"compress zstd\b"]),
    "smoke-encrypted": android("smoke", "abfs-encrypted", ENCRYPTED, tree="smoke", locked=True, clear_key=True,
                               passphrase=b"androidbcachefs test passphrase\n", extents=[CHACHA20]),
    "smoke-many": android("smoke-many", "abfs-many", dirents_min=2),
    "usb-stick": android("usb-stick", "abfs-usb-stick", size=256 << 20),
}
# The rows of both consumers (profile android-next). symlinks holds all of the consumer's kind `links`.
NEXT_ROWS = {
    "symlinks": android("symlinks", "abfs-links"),
    "smoke-mixed": android("smoke-mixed", "abfs-smoke-mixed"),  # the base of damaged-dirent, and healthy
}
# Links, special files, renamed and deleted subvolumes; its nodes are small, so that the inodes fill several.
# Healthy, and the base of TRUST_DAMAGED and INODE_NODES.
TRUST_KEYS = [("dirents", rb": block -> \d+ type blk\b"), ("subvolumes", rb"\bdeleted\b")]
TRUST_ROWS = {"trust": R("trust", ["--btree_node_size=64k"], fixture="trust", btree_keys=TRUST_KEYS)}
ROWS = {**WINDI_ROWS, **ANDROID_ROWS, **NEXT_ROWS, **TRUST_ROWS}

# winbcachefs's rows on real partitions (its realdev.py): never images; only their trees are made here.
# Their device-only fields (members, partitions) stay with the consumer.
DEVICE_ROWS = {
    "dev-plain": R("bulk", tree="dev-bulk", device=True),
    "dev-zstd": R("compressible", ["--compression=zstd"], tree="compress-zstd", extents=[rb"compress zstd\b"],
                  device=True),
    "dev-lz4": R("compressible", ["--compression=lz4"], writer=True, tree="compress-lz4",
                 extents=[rb"compress lz4\b"], device=True),
    **{"dev-" + c: R("bulk", ["--data_checksum=" + c, "--metadata_checksum=" + c], tree="dev-bulk",
                    extents=[rb"csum %s\b" % c.encode()], device=True)
       for c in ("crc32c", "crc64", "xxhash")},
    # format writes most file data once on big members: the small one has both copies
    "dev-replicas": R("bulk", ["--replicas=2"], devices=2, tree="dev-bulk", device=True),
    "dev-replicas-small": R("bulk", ["--replicas=2"], devices=2, tree="dev-bulk", fmt_dev=["--fs_size=128M"],
                            extents=[rb"durability: 2\b"], device=True),
    "dev-ec": R("bulk", ["--replicas=2", "--erasure_code"], devices=3, tree="dev-bulk",
                extents=[rb"stripe_ptr: "], device=True),
    "dev-encrypted-nopass": R("bulk", ENCRYPTED, tree="dev-bulk", extents=[CHACHA20], device=True),
    "dev-encrypted": R("bulk", ENCRYPTED, tree="dev-bulk", extents=[CHACHA20], locked=True, device=True),
}
SPECS = {**ROWS, **DEVICE_ROWS}

# Refusal rows: a copy of the base row's image with its superblock changed by superblock.FUNCTION(img,
# *ARGS), every copy's checksum made again. (base, function, args)
REFUSALS = {
    "future-minor-ok": ("v1.40-plain", "set_version", (1, 99)),
    "future-incompat": ("v1.40-plain", "set_version_incompat", (1, 99)),
    "future-major": ("v1.40-plain", "set_version", (2, 0)),
    "unknown-incompat": ("v1.40-plain", "set_feature", (62,)),
    "unknown-incompat-hi": ("v1.40-plain", "set_feature", (64,)),
    # the clean bit cleared on a cleanly written image: its journal holds nothing
    "clean-bit-cleared": ("v1.40-plain", "clear_clean", ()),
    # scrypt's N 2^40: its memory cannot be had
    "scrypt-huge": ("encrypted", "set_scrypt_n", (40,)),
}

# Damaged rows: a copy of the base row's image, broken by `FIXTURE --damage IMG OPS` with the ops file
# holding @ops, one line but in TRUST_DAMAGED. (base, ops)
WINDI_DAMAGED = {
    "dangling-subvol": ("snapshots", "dangling-subvol /keep/ghost 999"),
    "subvol-loop": ("snapshots", "subvol-loop /vol/x/back"),
    "drop-subvol": ("snapshots", "drop-subvol /snaps/s2"),
}
NEXT_DAMAGED = {
    # described by OUT/ROW/damaged.tsv, see damaged_text()
    "damaged-dirent": ("smoke-mixed", "dangling-dirent /mixed/ghost 999999"),
}
# Several ops each. All keys and checksums are the engine's: only what they say does not agree.
CUT_OFF = """\
cut-off truncate /cut/truncated.bin 5000
cut-off insert /cut/inserted.bin 4096 8192
cut-off collapse /cut/collapsed.bin 4096 4096
cut-off inserted /cut/finished.bin 4096 8192"""
TRUST_DAMAGED = {
    "wrong-entries": ("trust", """\
wrong-entry /names/to-file /names/good.txt
wrong-entry /names/to-folder /names/folder
wrong-entry /names/to-subvolume /vols/a
entry-type /kinds/file-as-folder d
entry-type /kinds/file-as-link l
entry-type /kinds/folder-as-file f
entry-type /kinds/link-as-file f
drop-entry /links/b/lost
drop-data /text/gone
inode-size /text/longer 16"""),
    "cut-off": ("trust", CUT_OFF),
    "cut-off-clean": ("trust", CUT_OFF),
}
DAMAGED = {**WINDI_DAMAGED, **NEXT_DAMAGED, **TRUST_DAMAGED}
CRASHED = ("cut-off",)  # the fixture ends without shutting the filesystem down (--crash)

# Rows with one bit changed in the btree node that holds the inode of a directory (inodenode.py), described by
# OUT/ROW/damaged.tsv. (base, the directory)
INODE_NODES = {"damaged-inodes": ("trust", b"many/d07")}

# Partition rows: a disk image with a partition table (partition.py), a stub first partition and the base
# row's image as the second. (base, table)
PARTITIONS = {
    "partition-gpt": ("smoke", "gpt"),
    "partition-mbr": ("smoke", "mbr"),
}

DAMAGED_HEADER = "# path\tstate (bytes as \\xHH)\n"  # of damaged.tsv

# winbcachefs's CI rows (corpus.py SUBSET) and its bundle's (BUNDLE_ROWS)
SUBSET = ("v1.40-plain", "compress-zstd", "names", "v1.37-empty", "casefold", "multi-2dev", "encrypted", "snapshots")
BUNDLE_ROWS = ("v1.40-plain", "compress-zstd", "names", "v1.37-empty", "casefold", "multi-2dev", "encrypted",
               "unclean", "snapshots")

DEFAULT_PROFILE = "smoke"  # what bti build makes when neither --profile nor --row is given

# Profiles of the rows above. winbcachefs's hold its own rows only: a new row joins them when it adopts it.
PROFILES = {
    "smoke": (("smoke",), "the default of `bti build`: one 64 MiB image, `bcachefs` only"),
    "android": (tuple(ANDROID_ROWS), "an Android reader: files, directories and symlinks only"),
    "android-next": (tuple(PARTITIONS) + tuple(NEXT_DAMAGED) + ("symlinks", "snapshots", "v1.37-empty", "multi-2dev"),
                     "what an Android reader takes up next: partitions, damage, symlinks, snapshots, devices"),
    "windi-subset": (SUBSET + tuple(REFUSALS), "winbcachefs CI (port-corpus)"),
    "windi-bundle": (BUNDLE_ROWS + tuple(REFUSALS) + tuple(WINDI_DAMAGED), "winbcachefs `corpus.py bundle`"),
    "windi-full": (tuple(WINDI_ROWS) + tuple(REFUSALS) + tuple(WINDI_DAMAGED),
                   "winbcachefs `scripts/verify.sh 1`"),
    "old-versions": (tuple("v%s-empty" % v for v in OLD_VERSIONS), "old on-disk versions"),
    "compression": (("compress-lz4", "compress-gzip", "compress-zstd"), "compressed extents"),
    "snapshots": (("snapshots", "snapshots-deep") + tuple(WINDI_DAMAGED),
                  "subvolumes, snapshots, damaged subvolumes"),
    "refusals": (tuple(REFUSALS), "superblocks a reader must refuse (or read, future-minor-ok)"),
    "trust": (tuple(TRUST_ROWS) + tuple(TRUST_DAMAGED) + tuple(INODE_NODES),
              "macosbcachefs: entries, inodes and data that do not agree, and healthy links and subvolumes"),
    "device-trees": (tuple(DEVICE_ROWS), "trees for real partitions (gen only)"),
}


def names():
    """Every row name: image rows, device rows, refusal, damaged and partition rows (one namespace)."""
    return list(ROWS) + list(DEVICE_ROWS) + list(REFUSALS) + list(DAMAGED) + list(PARTITIONS) + list(INODE_NODES)


def tree_of(row):
    """The name whose seed @row's tree comes from, and whose manifest it is (manifests/NAME.*)."""
    return SPECS[row]["tree"] or row


def generate(row, d):
    """@row's tree in @d/tree, its manifest in @d/manifest.tsv (and its ops in @d/ops.txt)."""
    return trees.gen(tree_of(row), SPECS[row]["kind"], d, SPECS[row]["fixture"])


def base_of(name):
    """The image row that a refusal, damaged or partition row is made from; None for an image row."""
    for table in (REFUSALS, DAMAGED, PARTITIONS, INODE_NODES):
        if name in table:
            return table[name][0]
    return None


def needs(name):
    """The programs building @name takes: bcachefs (format), writer, fixture. A device row: none here."""
    if name in DEVICE_ROWS:
        return []
    if name in DAMAGED:  # the base row's, and the fixture for --damage
        return [n for n in needs(DAMAGED[name][0]) if n != "fixture"] + ["fixture"]
    if base_of(name):
        return needs(base_of(name))
    spec = ROWS[name]  # bcachefs formats, or runs the self-checks of what the writer formatted
    return ["bcachefs"] + (["writer"] if spec["writer"] else []) + (["fixture"] if spec["fixture"] else [])


def passphrase(row):
    """The passphrase line of @row (of its base, for a row made from one); b"" when it is not locked."""
    spec = SPECS[base_of(row) or row]
    return (spec["passphrase"] or PASSPHRASE) if spec["locked"] else b""


def flags(spec):
    """The flags of row spec @spec as `bti list` and index.json show them."""
    out = [f for f in ("writer", "empty", "unclean", "locked", "clear_key") if spec[f]]
    if spec["fixture"]:
        out.append("fixture=" + spec["fixture"])
    if spec["size"]:
        out.append("size=%dMiB" % (spec["size"] >> 20))
    if spec["dirents_min"]:
        out.append("dirents_min=%d" % spec["dirents_min"])
    if spec["extents"] or spec["btree_keys"]:
        out.append("self-checks=%d" % (len(spec["extents"]) + len(spec["btree_keys"])))
    return out


def change_refusal(name, img):
    """The superblock of the image file @img changed as refusal row @name wants."""
    _, function, args = REFUSALS[name]
    getattr(superblock, function)(img, *args)


def refusal_change_text(name):
    _, function, args = REFUSALS[name]
    return " ".join([function] + [str(a) for a in args])


def damaged_text(name, m):
    """damaged.tsv of damaged row @name, whose base has the manifest @m: the path its op damages and the
    healthy entries of the same directory, by raw path."""
    path = manifest.unesc(DAMAGED[name][1].split()[1]).lstrip(b"/")
    head = path.rpartition(b"/")[0]
    states = {p: "healthy" for p in m if p.rpartition(b"/")[0] == head}
    states[path] = "damaged"
    return DAMAGED_HEADER + "".join("%s\t%s\n" % (manifest.esc(p), states[p]) for p in sorted(states))


def node_text(name, there):
    """damaged.tsv of @name, a row of INODE_NODES: its directory, and the other paths whose inodes are in the
    same node, @there."""
    states = dict.fromkeys(there, "same-node")
    states[INODE_NODES[name][1]] = "damaged"
    return DAMAGED_HEADER + "".join("%s\t%s\n" % (manifest.esc(p), states[p]) for p in sorted(states))


def change_of(name):
    """(kind, what is done to the base's image) of refusal, damaged or partition row @name."""
    if name in REFUSALS:
        return "refusal", refusal_change_text(name)
    if name in DAMAGED:
        return "damaged", DAMAGED[name][1].replace("\n", "; ") + (", no shutdown" if name in CRASHED else "")
    if name in INODE_NODES:
        return "damaged", "a bit of the btree node with the inode of /%s" % manifest.esc(INODE_NODES[name][1])
    return "partition", "partition 2 of a disk with a table of type %s" % PARTITIONS[name][1]


def profile_rows(profile):
    return list(PROFILES[profile][0])
