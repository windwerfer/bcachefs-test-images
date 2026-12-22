# SPDX-License-Identifier: GPL-2.0-only
"""bti matrix: what several readers made of one or more image sets, against generator truth (docs/format.md,
"bti matrix").

A set is a `bti build` output, the oldest engine's first. A reader's directory holds, for each row it read,
ROW/outcome.json and, when it read the row, ROW/manifest.tsv (v1) or ROW/ROW.abfs.manifest; with several
sets, under a directory named as the set's. This compares; it runs no reader.
"""

import json
import os
import re

from . import build, manifest

CLASSES = ("ok", "refused", "crash", "hang")
SHOWN = 5  # differences listed for a failed cell


class Bad(ValueError):
    """A request bti matrix refuses: exit 2."""


class Cell:
    """One reader's result on one row: its outcome class (None: no valid outcome), the text shown, what is
    wrong with it whoever read it (@broken), and what a required cell must not have (@wrong)."""
    def __init__(self, text, cls=None, broken=None, wrong=None, detail=()):
        self.text, self.cls, self.broken, self.wrong, self.detail = text, cls, broken, wrong, list(detail)
        self.failed = self.required = False

    def shown(self):
        return self.text + " !" if self.failed else self.text if self.required else "(%s)" % self.text


def version(index):
    """The numbers of the version of the engine that formatted a set, or None."""
    found = re.search(r"\d+(?:\.\d+)+", (index["engines"].get("bcachefs") or {}).get("version") or "")
    return tuple(map(int, found.group().split("."))) if found else None


def sets_of(truths):
    """[(name, directory, index)] of the build outputs @truths, which must be given oldest engine first."""
    out = []
    for d in truths:
        try:
            index = build.read_index(d)
        except (OSError, ValueError) as e:
            raise Bad("--truth %s: not a bti build output: %s" % (d, e))
        if not index["rows"]:
            raise Bad("--truth %s: it has no rows" % d)
        out.append((os.path.basename(os.path.realpath(d)), d, index))
    names = [name for name, _, _ in out]
    if len(set(names)) != len(names):
        raise Bad("--truth: two sets named %s; a set is named by its directory" % ", ".join(
            sorted({n for n in names if names.count(n) > 1})))
    known = [(version(index), name) for name, _, index in out if version(index)]
    for (v, name), (w, later) in zip(known, known[1:]):
        if v > w:
            raise Bad("--truth: %s was made by a newer engine than %s; give the oldest first" % (name, later))
    return out


def readers_of(given, sets):
    """{name: directory} of the NAME=DIR strings @given."""
    out = {}
    for g in given:
        name, eq, d = g.partition("=")
        if not (name and eq and d):
            raise Bad("--reader %s: not NAME=DIR" % g)
        if name in out:
            raise Bad("--reader %s: given twice" % name)
        for sub in [os.path.join(d, s[0]) for s in sets] if len(sets) > 1 else [d]:
            if not os.path.isdir(sub):
                raise Bad("--reader %s: no directory %s" % (name, sub))
        out[name] = d
    return out


def pairs(names):
    """[(old, new)] of the readers named PLATFORM-old and PLATFORM-new."""
    return [(n, n[:-3] + "new") for n in names if re.search(r"(^|-)old$", n) and n[:-3] + "new" in names]


def pin(name, sets):
    """The index of the newest set reader @name must read: the first for `old`, else the last."""
    return 0 if re.search(r"(^|-)old$", name) else len(sets) - 1


def outcome(d):
    """The class and the code of @d/outcome.json. Raises OSError or ValueError."""
    with open(os.path.join(d, "outcome.json"), encoding="utf-8") as f:
        o = json.load(f)
    if not isinstance(o, dict) or o.get("class") not in CLASSES:
        raise ValueError("its class is not one of %s" % ", ".join(CLASSES))
    return o["class"], o.get("code")


def read_cell(row, d, truth):
    """The Cell of row @row that a reader left in @d; @truth: the row's load()ed manifest, or None for a row
    of which only the outcome class counts."""
    try:
        cls, code = outcome(d)
    except FileNotFoundError:
        return Cell("missing", broken="no %s" % os.path.join(d, "outcome.json"))
    except (OSError, ValueError) as e:
        return Cell("invalid", broken="%s: %s" % (os.path.join(d, "outcome.json"), e))
    if cls in ("crash", "hang"):
        return Cell(cls, cls, broken="%s (code %s)" % (cls, code))
    if truth is None:
        return Cell(cls, cls)
    if cls == "refused":
        return Cell(cls, cls, wrong="refused (code %s)" % code)
    path = os.path.join(d, "manifest.tsv")
    if not os.path.exists(path):
        path = os.path.join(d, row + ".abfs.manifest")
    try:
        got = manifest.load(path)
    except FileNotFoundError:
        return Cell("no manifest", cls, wrong="ok, but neither manifest.tsv nor %s in %s" % (
            os.path.basename(path), d))
    except (OSError, ValueError) as e:
        return Cell("bad manifest", cls, wrong="%s: %s" % (path, e))
    a, b, fields = manifest.common(truth, got)
    n = len(manifest.differing(a, b, fields))
    if not n:
        return Cell("=", cls)
    why = "%d paths differ from the truth" % n
    if got[0] == "abfs" and manifest.abfs_problems(truth[1]):
        why += "; an abfs manifest cannot carry this row, the reader must write v1"
    return Cell("\u2260 %d" % n, cls, wrong=why, detail=manifest.diff(a, b, fields, ("truth", "reader")))


def truth_of(entry, d):
    """The load()ed manifest of an image or partition row's index @entry in set @d. Raises OSError or ValueError."""
    if entry["status"] not in ("built", "reused"):
        raise ValueError("%s, so there is no truth: %s" % (entry["status"], entry.get("why")))
    path = os.path.join(d, entry["manifest"])
    if build.file_sha(path) != entry["manifest_sha256"]:
        raise ValueError("%s is not the manifest %s describes" % (path, build.INDEX))
    return manifest.load(path)


def extra_rows(dirs, known):
    """The rows only the readers have (hostile variants of an image, say): sorted."""
    return sorted({n for d in dirs for n in os.listdir(d)
                   if n not in known and os.path.exists(os.path.join(d, n, "outcome.json"))})


def table(head, lines):
    width = [max(len(line[i]) for line in [head] + lines) for i in range(len(head))]
    return "".join("  ".join(c.ljust(w) for c, w in zip(line, width)).rstrip() + "\n" for line in [head] + lines)


def compare_classes(kind, old, new):
    """("fail" or "review", why), or None: how the outcome of a row without a truth moved from cell @old to @new."""
    if None in (old.cls, new.cls) or old.cls == new.cls or new.cls in ("crash", "hang"):
        return None
    if kind == "refusal" and (old.cls, new.cls) == ("ok", "refused"):
        return "fail", "read before, now refused"
    return "review", "%s before, now %s" % (old.cls, new.cls)


def matrix(truths, given, out):
    """The tables of the sets @truths (directories) and readers @given (NAME=DIR) written to @out: 0, or 1
    when a required cell failed. Raises Bad."""
    sets = sets_of(truths)
    readers = readers_of(given, sets)
    failures, reviews, required = [], [], 0
    for i, (name, d, index) in enumerate(sets):
        dirs = {r: os.path.join(p, name) if len(sets) > 1 else p for r, p in readers.items()}
        kinds = {row: e["kind"] if e["base"] else "image" for row, e in index["rows"].items()}
        kinds.update((row, "extra") for row in extra_rows(dirs.values(), kinds))
        lines = []
        for kind in ("image", "partition", "refusal", "damaged", "extra"):
            for row in [r for r in kinds if kinds[r] == kind]:
                truth, where = None, "%s: %s" % (name, row)
                try:
                    if kind in ("image", "partition"):
                        truth = truth_of(index["rows"][row], d)
                    elif kind != "extra" and index["rows"][row]["status"] not in ("built", "reused"):
                        raise ValueError("%s: %s" % (index["rows"][row]["status"], index["rows"][row].get("why")))
                except (OSError, ValueError) as e:
                    failures.append(("%s: the set's own row: %s" % (where, e), []))
                    lines.append([row, kind] + ["no truth !"] * len(readers))
                    continue
                cells = {r: read_cell(row, os.path.join(p, row), truth) for r, p in dirs.items()}
                for r, c in cells.items():
                    c.required = i <= pin(r, sets)
                    required += c.required
                    why = c.broken or (c.wrong if c.required else None)
                    if why:
                        c.failed = True
                        failures.append(("%s: %s: %s" % (where, r, why), c.detail))
                # With a truth, a new reader equal to it equals an old one that is too: nothing more to compare.
                for old, new in pairs(readers) if truth is None else ():
                    moved = compare_classes(kind, cells[old], cells[new])
                    if moved and moved[0] == "fail":
                        cells[new].failed = True
                        failures.append(("%s: %s: %s (%s)" % (where, new, moved[1], old), []))
                    elif moved:
                        cells[new].text += " ?"
                        reviews.append("%s: %s: %s (%s)" % (where, new, moved[1], old))
                lines.append([row, kind] + [cells[r].shown() for r in readers])
        engine = (index["engines"].get("bcachefs") or {}).get("version") or "of unknown version"
        out.write("set %s (bcachefs %s)\n%s\n" % (name, engine, table(["row", "type"] + list(readers), lines)))
    out.write("= equal to the truth, \u2260 N paths differ, ! failed, ? for review, (...) informative\n")
    for r in reviews:
        out.write("REVIEW: %s\n" % r)
    for why, detail in failures:
        out.write("FAIL: %s\n" % why + "".join("    %s\n" % line for line in detail[:SHOWN]))
        if len(detail) > SHOWN:
            out.write("    ... and %d more\n" % (len(detail) - SHOWN))
    out.write("bti matrix: %d sets, %d readers, %d required cells: %d failures, %d for review\n" % (
        len(sets), len(readers), required, len(failures), len(reviews)))
    return 1 if failures else 0
