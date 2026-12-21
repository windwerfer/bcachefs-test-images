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
