# SPDX-License-Identifier: GPL-2.0-only
"""bti pack: the image half of a bundle, for a run elsewhere (docs/format.md, "bti pack").

From a `bti build` output FROM, into a new or empty directory OUT, flat (as winbcachefs's
`corpus.py bundle` lays its bundle out): OUT/IMG.img.gz for every image of the rows packed, OUT/ROW.tsv
(the row's manifest), OUT/ROW.abfs.manifest, OUT/ROW.passphrase,
OUT/ROW.ops.txt, OUT/ROW.partitions.json and OUT/ROW.damaged.tsv where the row has them, and OUT/index.json:
FROM's index with only the rows packed, each image naming its "file". Every image is checked against
FROM's index before it is packed. The gzip bytes are reproducible (no name, mtime 0).
"""

import gzip
import os
import shutil

from . import build

DONE = ("built", "reused")


class Refused(ValueError):
    """A pack bti refuses: exit 2 (an unknown row, OUT not empty) or exit 1 (a row not built)."""
    def __init__(self, why, code):
        super().__init__(why)
        self.code = code


def gz(src, dst):
    with open(src, "rb") as f, open(dst, "wb") as raw, \
            gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as z:
        shutil.copyfileobj(f, z, 1 << 20)


def pack(out, src, names=()):
    """The rows @names (default: every row FROM built) of the build in @src packed into @out: their
    names. Raises Refused."""
    index = build.read_index(src)
    for n in names:
        if n not in index["rows"]:
            raise Refused("%s: %s has no row %s" % (n, os.path.join(src, build.INDEX), n), 2)
    names = list(names) or [n for n, e in index["rows"].items() if e["status"] in DONE]
    bad = ["%s (%s)" % (n, index["rows"][n]["status"]) for n in names if index["rows"][n]["status"] not in DONE]
    if bad:
        raise Refused("not built, so not packed: %s" % ", ".join(bad), 1)
    if os.path.exists(out) and (not os.path.isdir(out) or os.listdir(out)):
        raise Refused("OUT %s: give a new or empty directory" % out, 2)
    os.makedirs(out, exist_ok=True)
    packed = dict(index, rows={})
    for n in names:
        e = dict(index["rows"][n])
        d = os.path.join(src, n)
        packs = []
        for img in e["images"] + ([e["clear_key"]] if e.get("clear_key") else []):
            path = os.path.join(d, img["name"])
            if build.file_sha(path) != img["sha256"]:
                raise Refused("%s: not the image %s describes (changed since the build)" % (
                    path, os.path.join(src, build.INDEX)), 1)
            gz(path, os.path.join(out, img["name"] + ".gz"))
            packs.append(dict(img, file=img["name"] + ".gz"))
        if e.get("clear_key"):
            e["clear_key"] = packs.pop()
        e["images"] = packs
        if e["manifest"]:
            shutil.copyfile(os.path.join(src, e["manifest"]), os.path.join(out, n + ".tsv"))
            e["manifest"] = n + ".tsv"
        for key, suffix in (("abfs_manifest", ".abfs.manifest"), ("passphrase", ".passphrase"), ("ops", ".ops.txt"),
                            ("partitions", ".partitions.json"), ("damaged", ".damaged.tsv")):
            if e.get(key):
                shutil.copyfile(os.path.join(src, e[key]), os.path.join(out, n + suffix))
                e[key] = n + suffix
        packed["rows"][n] = e
    build.write_index(out, packed)
    return names
