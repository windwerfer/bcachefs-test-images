# SPDX-License-Identifier: GPL-2.0-only
"""Hostile variants of a built image: truncations and bit flips, deterministic by seed.

variants() and mutate() are winbcachefs's corpus.py ones (bd3971c), unchanged. The runner that reads
the variants (its shards, its crash and hang classes) stays with each consumer: `bti mutate` only
makes them.
"""

import os
import random
import shutil

from . import trees

COUNT = 32  # what variants() yields: 8 truncations, 24 flips


def seed(row):
    """The seed winbcachefs's hostile run gives row @row's variants (corpus.py hostile_shard)."""
    return "%d:%s" % (trees.SEED, row)


def variants(img, rng):
    size = os.path.getsize(img)
    for n in (0, 511, 4096, 8191, 65536, 1 << 20, size // 2, size - 512):
        yield "truncate-%d" % n, ("truncate", n)
    with open(img, "rb") as f:
        data = f.read()
    used = [o for o in range(0, len(data), 4096) if any(data[o:o + 4096])]
    for i in range(24):
        block = rng.choice(used)
        flips = [(block + rng.randrange(4096)) * 8 + rng.randrange(8) for _ in range(rng.choice((1, 1, 4, 32)))]
        yield "flip-%02d-block%d" % (i, block // 4096), ("flip", flips)


def mutate(src, dst, how):
    shutil.copyfile(src, dst)
    if how[0] == "truncate":
        os.truncate(dst, how[1])
        return
    with open(dst, "r+b") as f:
        for bit in how[1]:
            f.seek(bit // 8)
            b = f.read(1)
            f.seek(bit // 8)
            f.write(bytes([b[0] ^ (1 << (bit % 8))]))


def listing(img, seed_text, count=COUNT):
    """The first @count variants of @img from the seed @seed_text (a string, as random.Random takes it)."""
    out = []
    for v in variants(img, random.Random(seed_text)):
        if len(out) == count:
            break
        out.append(v)
    return out


def line(name, how):
    """One variants.tsv line: name, truncate or flip, the size or the bits (comma-separated)."""
    arg = str(how[1]) if how[0] == "truncate" else ",".join(map(str, how[1]))
    return "%s\t%s\t%s\n" % (name, how[0], arg)
