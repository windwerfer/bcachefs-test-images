# SPDX-License-Identifier: GPL-2.0-only
"""Manifest schema v1 (docs/format.md): a tree's manifest, its escaping, its writer and reader, and
diff().

v1 is frozen. kind_of(), manifest(), esc(), unesc(), write_manifest() and read_manifest() are
winbcachefs's trees.py ones (bd3971c), moved here unchanged; trees.py imports them back. Stdlib only
and nothing else of bti imported, so a consumer may import this file on its own to read manifests.
"""

import hashlib
import os
import stat

HEADER = "# path\tkind\tperm\tsize\tmtime\tsha256\ttarget (bytes as \\xHH)\n"
FIELDS = ("kind", "perm", "size", "mtime", "sha256", "target")
KINDS = "dfplcbs"
# A manifest of more entries is committed as its sha256 only (manifests/ROW.sha256).
INLINE_MAX = 500
UNKNOWN = "-"  # an mtime no reader can know: diff() takes it as equal to any


def kind_of(st_mode):
    for test, k in ((stat.S_ISDIR, "d"), (stat.S_ISREG, "f"), (stat.S_ISLNK, "l"),
                    (stat.S_ISFIFO, "p"), (stat.S_ISCHR, "c"), (stat.S_ISBLK, "b"), (stat.S_ISSOCK, "s")):
        if test(st_mode):
            return k
    return "?"


def manifest(tree):
    """path (bytes) -> dict(kind, perm, size, mtime, sha256, target), from the generated tree."""
    out = {}
    btree = os.fsencode(tree)
    for dirpath, dirnames, filenames in os.walk(btree):
        for name in dirnames + filenames:
            full = os.path.join(dirpath, name)
            rel = os.path.relpath(full, btree)
            st = os.lstat(full)
            k = kind_of(st.st_mode)
            # a directory's size is the host filesystem's, not the generator's
            e = {"kind": k, "perm": st.st_mode & 0o7777, "size": st.st_size if k in "fl" else 0,
                 "mtime": "%d.%09d" % divmod(st.st_mtime_ns, 10**9), "sha256": "-", "target": None}
            if k == "f":
                with open(full, "rb") as f:
                    e["sha256"] = hashlib.sha256(f.read()).hexdigest()
            if k == "l":
                e["target"] = os.readlink(full)
            out[rel] = e
    return out


def esc(b):
    return "".join(chr(c) if 0x21 <= c < 0x7f and c != 0x5c else "\\x%02x" % c for c in b)


def unesc(s):
    out, i = bytearray(), 0
    while i < len(s):
        if s[i] == "\\":
            if s[i + 1] == "\\":
                out += b"\\"
                i += 2
            else:
                out.append(int(s[i + 2:i + 4], 16))
                i += 4
        else:
            out += s[i].encode()
            i += 1
    return bytes(out)


def write_manifest(m, path):
    with open(path, "w") as f:
        f.write("# path\tkind\tperm\tsize\tmtime\tsha256\ttarget (bytes as \\xHH)\n")
        for p in sorted(m):
            e = m[p]
            f.write("%s\t%s\t%04o\t%d\t%s\t%s\t%s\n" % (esc(p), e["kind"], e["perm"], e["size"], e["mtime"],
                                                       e["sha256"], esc(e["target"]) if e["target"] else "-"))


def read_manifest(path):
    """What write_manifest() wrote there, as manifest() gave it."""
    out = {}
    with open(path) as f:
        for line in f:
            if line.startswith("# "):
                continue
            p, kind, perm, size, mtime, sha256, target = line.rstrip("\n").split("\t")
            out[unesc(p)] = {"kind": kind, "perm": int(perm, 8), "size": int(size), "mtime": mtime,
                             "sha256": sha256, "target": unesc(target) if kind == "l" else None}
    return out


def text(m):
    """The bytes write_manifest() writes for @m on a host whose text files end lines in \\n."""
    return (HEADER + "".join(
        "%s\t%s\t%04o\t%d\t%s\t%s\t%s\n" % (esc(p), e["kind"], e["perm"], e["size"], e["mtime"], e["sha256"],
                                           esc(e["target"]) if e["target"] else "-")
        for p, e in sorted(m.items()))).encode("ascii")


def sha256_line(data):
    """What manifests/ROW.sha256 holds for the manifest bytes @data."""
    return (hashlib.sha256(data).hexdigest() + "\n").encode("ascii")


def _shown(field, value):
    if field == "perm":
        return "%04o" % value
    if field == "target":
        return esc(value) if value else "-"
    return str(value)


def diff(a, b, fields=FIELDS, names=("A", "B")):
    """What differs between manifests @a and @b (path -> entry), one line each: the paths only one of
    them has, then each of @fields that differs on a path both have. An mtime of "-" is equal to any."""
    unknown = [f for f in fields if f not in FIELDS]
    if unknown:
        raise ValueError("no such manifest field: %s" % ", ".join(unknown))
    out = ["only in %s: %s" % (names[0], esc(p)) for p in sorted(set(a) - set(b))]
    out += ["only in %s: %s" % (names[1], esc(p)) for p in sorted(set(b) - set(a))]
    for p in sorted(set(a) & set(b)):
        for f in fields:
            x, y = a[p][f], b[p][f]
            if x == y or f == "mtime" and UNKNOWN in (x, y):
                continue
            out.append("%s: %s %s %s, %s %s" % (esc(p), f, names[0], _shown(f, x), names[1], _shown(f, y)))
    return out
