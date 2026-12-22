# SPDX-License-Identifier: GPL-2.0-only
"""Manifest schema v1 (docs/format.md): a tree's manifest, its escaping, its writer and reader; its abfs
projection, that format's reader; diff() and compare().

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
ABFS_FIELDS = ("kind", "size", "sha256", "target")  # what the abfs projection keeps
ABFS_KINDS = "dfl"
LOST_FOUND = b"lost+found"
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


class Unrepresentable(ValueError):
    """A manifest the abfs projection cannot carry."""


def to_abfs(m):
    """The entries of v1 manifest @m with the fields the abfs projection keeps, as read_abfs() gives them:
    a symlink's sha256 is its target's, and the root's lost+found, which v1 leaves out, is there."""
    out = {LOST_FOUND: {"kind": "d", "size": 0, "sha256": "-", "target": None}}
    for p, e in m.items():
        sha = hashlib.sha256(e["target"] or b"").hexdigest() if e["kind"] == "l" else e["sha256"]
        out[p] = {"kind": e["kind"], "size": e["size"], "sha256": sha, "target": e["target"]}
    return out


def abfs_problems(m):
    """Why the abfs projection cannot carry @m, one line for each entry in the way; [] when it can."""
    out = []
    for p, e in sorted(m.items()):
        if e["kind"] not in ABFS_KINDS:
            out.append("%s: kind %s, not one of d, f, l" % (esc(p), e["kind"]))
        for what, b in (("path", p), ("symlink target", e["target"] or b"")):
            if b"\t" in b or b"\n" in b:
                out.append("%s: a tab or newline in its %s" % (esc(p), what))
    return out


def abfs_text(m):
    """The abfs projection of v1 manifest @m: `TYPE\\tSIZE\\tSHA256\\tPATH\\tTARGET\\n` lines, path and target as raw
    bytes, sorted by path. Raises Unrepresentable."""
    bad = abfs_problems(m)
    if bad:
        raise Unrepresentable("%s%s" % (bad[0], " (and %d more)" % (len(bad) - 1) if len(bad) > 1 else ""))
    return b"".join(
        b"\t".join((e["kind"].encode(), b"-" if e["kind"] == "d" else b"%d" % e["size"], e["sha256"].encode(), p,
                    e["target"] if e["kind"] == "l" else b"-")) + b"\n"
        for p, e in sorted(to_abfs(m).items()))


def read_abfs(data):
    """path -> dict(kind, size, sha256, target) of the abfs manifest bytes @data. Raises ValueError."""
    out = {}
    for n, line in enumerate(data.split(b"\n")[:-1], 1):
        f = line.split(b"\t")
        if len(f) != 5 or f[0] not in (b"d", b"f", b"l") or not (f[1] == b"-" if f[0] == b"d" else f[1].isdigit()):
            raise ValueError("line %d is not TYPE SIZE SHA256 PATH TARGET" % n)
        if f[3] in out:
            raise ValueError("line %d: %s is there twice" % (n, esc(f[3])))
        out[f[3]] = {"kind": f[0].decode(), "size": 0 if f[0] == b"d" else int(f[1]),
                     "sha256": f[2].decode("ascii", "backslashreplace"), "target": f[4] if f[0] == b"l" else None}
    return out


def load(path):
    """("v1" or "abfs", entries) of the manifest file @path, told apart by v1's header line. Raises OSError,
    or ValueError for what is neither, cut short, or holds a path twice."""
    with open(path, "rb") as f:
        data = f.read()
    if not data.endswith(b"\n"):
        raise ValueError("empty, or its last line is cut short")
    lines = data.splitlines()
    if lines[0] != HEADER.encode().rstrip(b"\n"):
        if lines[0].startswith(b"# "):
            raise ValueError("its first line is not the v1 header")
        return "abfs", read_abfs(data)
    try:
        m = read_manifest(path)
    except (IndexError, ValueError) as e:
        raise ValueError("a line is not v1's: %s" % e)
    if len(m) != len(lines) - 1:
        raise ValueError("%d lines, but %d paths" % (len(lines) - 1, len(m)))
    bad = sorted({e["kind"] for e in m.values()} - set(KINDS))
    if bad:
        raise ValueError("no such kind: %s" % ", ".join(bad))
    return "v1", m


def _shown(field, value):
    if field == "perm":
        return "%04o" % value
    if field == "target":
        return esc(value) if value else "-"
    return str(value)


def _differ(field, x, y):
    return x != y and not (field == "mtime" and UNKNOWN in (x, y))


def differing(a, b, fields=FIELDS):
    """The paths only one of @a and @b has, or whose @fields differ (as diff() compares them)."""
    return sorted(p for p in set(a) | set(b)
                  if p not in a or p not in b or any(_differ(f, a[p][f], b[p][f]) for f in fields))


def common(a, b, fields=None):
    """(entries of @a, entries of @b, fields) for diff() and differing(), of two load() results: as they are
    when both are v1, else both as the abfs projection has them. @fields: names to compare instead of all
    shared ones; "type" is "kind", and "path" is always compared. Raises ValueError for one not shared."""
    v1 = a[0] == b[0] == "v1"
    shared = FIELDS if v1 else ABFS_FIELDS
    if fields is None:
        fields = shared
    else:
        fields = ["kind" if f == "type" else f for f in fields if f != "path"]
        bad = [f for f in fields if f not in shared]
        if bad:
            raise ValueError("%s: not a field %s (those are path, %s)" % (
                ", ".join(bad), "of v1" if v1 else "both manifests have", ", ".join(shared)))
    left, right = [m if v1 or fmt == "abfs" else to_abfs(m) for fmt, m in (a, b)]
    return left, right, fields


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
            if not _differ(f, x, y):
                continue
            out.append("%s: %s %s %s, %s %s" % (esc(p), f, names[0], _shown(f, x), names[1], _shown(f, y)))
    return out
