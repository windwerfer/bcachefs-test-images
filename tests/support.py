# SPDX-License-Identifier: GPL-2.0-only
"""What the tests share: lib/ on sys.path (python3 -I leaves it out), no bytecode written there, and
synthetic images. No device, no format, no engine.

usage: python3 -I -m unittest discover tests
"""

import os
import struct
import sys

sys.dont_write_bytecode = True
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "lib"))

from bti import superblock as sb  # noqa: E402

COPIES = [8, 2048]  # sectors: the copies at 4 KiB and at 1 MiB
SB_SIZE = (1 << 20) + 4096


def sb_bytes(crypt=True, csum=sb.CSUM_CRC32C_NONZERO, nr=2):
    """An image of SB_SIZE bytes with a superblock copy at each of COPIES: clean, two fields (the
    second the crypt field when @crypt), each checksum right."""
    d = bytearray(SB_SIZE)
    for o in (s * 512 for s in COPIES):
        struct.pack_into("<HH", d, o + sb.SB_VERSION, 1 << 10 | 20, 1 << 10 | 20)
        struct.pack_into("<I", d, o + sb.SB_U64S, 4)
        struct.pack_into("<Q", d, o + sb.SB_FLAGS0, csum << 2 | 2)
        struct.pack_into("<Q", d, o + sb.SB_FLAGS5, 0x1234)
        d[o + sb.SB_LAYOUT + sb.LAYOUT_NR] = nr
        for i, s in enumerate(COPIES):
            struct.pack_into("<Q", d, o + sb.SB_LAYOUT + sb.LAYOUT_OFFSETS + 8 * i, s)
        struct.pack_into("<II", d, o + sb.SB_FIELDS, 2, 1)
        struct.pack_into("<II", d, o + sb.SB_FIELDS + 16, 2, sb.SB_FIELD_CRYPT if crypt else 3)
        struct.pack_into("<I", d, o, sb.checksum(d, o))
    return d


BLOCK = 4096
SIZE = 16 * BLOCK
USED = (0, 5, 9)  # the blocks with data in a test image


def image(path):
    """A SIZE-byte image whose USED blocks hold data, the rest zeros."""
    d = bytearray(SIZE)
    for b in USED:
        d[b * BLOCK:(b + 1) * BLOCK] = bytes([b + 1]) * BLOCK
    with open(path, "wb") as f:
        f.write(d)


# What inodenode.py reads: the lines as bcachefs 1.40 prints them, of /many/d06, /many/d07/{f00.txt,f\x20x} and a
# subvolume /vol with one file. The inodes are in two nodes, the second one from many/d07's on: the bucket 17.
NODE_AT, NODE_SECTORS, NODE_SEED = 17 * 65536 + 8 * 512, 3, 0x2F3CCDC0C68B488


def _dirent(parent, name, to, kind):
    return "u64s 7 type dirent %d:62186101178636333:U32_MAX len 0 ver 0  : %s -> %s type %s\n" % (parent, name, to, kind)


def _inode(inum, mode, kind, seed):
    return ("u64s 18 type inode_v3 0:%d:U32_MAX len 0 ver 0  : \n  mode=%o (%s)\n  flags=(300000)\n  journal_seq=117\n"
            "  hash_seed=%x\n  hash_type=siphash\n  bi_size=0\n\n" % (inum, mode, kind, seed))


def node_texts(last=((20000, 0o40755, "dir", NODE_SEED), (20001, 0o100644, "reg", 7), (20002, 0o100644, "reg", 8))):
    """{arguments after `bcachefs`, without the image: what it prints}; @last: the inodes in the second node."""
    return {
        "list -b dirents": "".join((
            _dirent(4096, "many", 10000, "dir"), _dirent(4096, "vol", "1 -> 2", "subvol"),
            _dirent(10000, "d06", 10001, "dir"), _dirent(10000, "d07", 20000, "dir"),
            _dirent(20000, "f00.txt", 20001, "reg"), _dirent(20000, "f x", 20002, "reg"),
            _dirent(30000, "empty", 30001, "reg"))),
        "list -b inodes": "".join([_inode(4096, 0o40755, "dir", 1), _inode(10000, 0o40755, "dir", 2),
                                   _inode(10001, 0o40700, "dir", 3)] + [_inode(*i) for i in last]),
        "list -b inodes -m nodes": "".join(
            "u64s 11 type btree_ptr_v2 0:%d:U32_MAX len 0 ver 0  : \n  seq af5e2461a7f846b7 written %d min_key %s "
            "durability: 1 \n  ptr:  a.img 0:%d:%d gen 0\n" % n for n in (
                (19999, 113, "POS_MIN", 5, 0), (99999, NODE_SECTORS, "0:20000:0", 17, 8))),
        "show-super": "Device 0:\n  Bucket size:                             64.0k\n  First bucket:   0\n",
    }


def node_bytes(mode=0o40755):
    """The second node: two copies of the inode of many/d07, an older one and the one that counts."""
    old, new = (NODE_SEED.to_bytes(8, "little") + (0x300000 | m << 36).to_bytes(8, "little") for m in (0o40755, mode))
    return (bytes(100) + old + bytes(500) + new + bytes(40)).ljust(NODE_SECTORS * 512, b"\0")
