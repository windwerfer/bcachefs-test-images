# SPDX-License-Identifier: GPL-2.0-only
"""A btree node of the inodes with one bit changed: the mode of one directory, 0755 before and 0754 after.
The node's checksum is left as it was, so it is wrong now, and nothing in the node can be verified.

No op of the fixture: the engine makes a checksum for all that it writes. Where the node is, and which paths
have their inodes there, is taken from what `bcachefs list` and `bcachefs show-super` print. The copy of the
inode that counts is the last one written to the node.
"""

import re

ROOT_INODE = 4096  # of a filesystem's first subvolume
SECTOR = 512
DIR_0755 = 0o40755
MODE_AT = 12  # an inode_v3's value: hash_seed u64, then the flags, whose bits 36 to 51 are the mode
MODE_SHIFT = 4
UNITS = {"": 1, "k": 1 << 10, "M": 1 << 20}

DIRENT = re.compile(rb"^u64s \d+ type dirent (\d+):\d+:\w+ len 0 ver \d+  : (.*) -> (\d+) type (\w+)$", re.M)
SUBVOLUME = re.compile(rb" -> \d+$")  # what DIRENT takes for the name of one
INODE = re.compile(rb"^u64s \d+ type inode_v3 0:(\d+):\w+ .*\n  mode=(\d+) .*\n(?:  .*\n)*?  hash_seed=([0-9a-f]+)$", re.M)
NODE = re.compile(rb"^u64s \d+ type btree_ptr_v2 0:(\d+):\w+ .*\n  seq \w+ written (\d+) min_key (?:0:(\d+):\d+|POS_MIN) .*\n"
                  rb"  ptr: .* 0:(\d+):(\d+) gen \d+", re.M)
BUCKET = re.compile(rb"^\s*Bucket size:\s+(\d+)(?:\.0+)?([kM]?)$", re.M)


def paths(dirents):
    """path -> inode number, of all that is reached from the root without entering another subvolume."""
    inside = {}
    for parent, name, inum, kind in DIRENT.findall(dirents):
        if not SUBVOLUME.search(name):
            inside.setdefault(int(parent), []).append((name, int(inum), kind))
    out, stack = {}, [(b"", ROOT_INODE)]
    while stack:
        head, parent = stack.pop()
        for name, inum, kind in inside.get(parent, ()):
            out[head + name] = inum
            if kind == b"dir":
                stack.append((head + name + b"/", inum))
    return out


def find(directory, dirents, inodes, nodes, super_text):
    """(where the node with @directory's inode starts in the image, its bytes that were written, the inode's
    hash_seed, the paths whose inodes are in the node), from the four texts."""
    names = paths(dirents)
    if directory not in names:
        raise ValueError("%r: not found in the dirents" % directory)
    inum = names[directory]
    keys = {int(i): (int(mode, 8), int(seed, 16)) for i, mode, seed in INODE.findall(inodes)}
    if keys.get(inum, (0, 0))[0] != DIR_0755:
        raise ValueError("%r: not a directory of mode 0755" % directory)
    leaves = [(int(low or 0), int(high), int(bucket), int(sector), int(written))
              for high, written, low, bucket, sector in NODE.findall(nodes)]
    here = [leaf for leaf in leaves if leaf[0] <= inum <= leaf[1]]
    size = BUCKET.search(super_text)
    if len(leaves) < 2 or len(here) != 1 or not size:
        raise ValueError("the inodes are in %d nodes, %d of them for %r" % (len(leaves), len(here), directory))
    low, high, bucket, sector, written = here[0]
    others = {i for i in keys if low <= i <= high} - set(names.values())
    if others:  # the root, or what is in another subvolume: more than the named paths would be hit
        raise ValueError("the node of %r has inodes that no path in the first subvolume leads to: %s" % (
            directory, sorted(others)))
    start = bucket * int(size[1]) * UNITS[size[2].decode()] + sector * SECTOR
    return start, written * SECTOR, keys[inum][1], sorted(p for p, i in names.items() if low <= i <= high)


def damage(img, start, length, seed):
    """The bit changed in the last inode with this hash_seed in the @length bytes at @start of @img."""
    with open(img, "r+b") as f:
        f.seek(start)
        node = f.read(length)
        at = node.rfind(seed.to_bytes(8, "little"))
        mode = int.from_bytes(node[at + MODE_AT:at + MODE_AT + 3], "little") >> MODE_SHIFT & 0xFFFF
        if at < 0 or mode != DIR_0755:
            raise ValueError("%s: the inode is not in the node at %d as it should be" % (img, start))
        f.seek(start + at + MODE_AT)
        f.write(bytes([node[at + MODE_AT] ^ 1 << MODE_SHIFT]))
