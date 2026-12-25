# SPDX-License-Identifier: GPL-2.0-only
"""bti build: the images of the rows asked for, their manifests and OUT/index.json (docs/format.md).

The image half of winbcachefs's corpus.py (bd3971c): format_cmd, checked/run, lock, blank,
holds_files, format_killed, make_image, build, images_of, and the image self-checks (check_extents,
the dirents_min count, `fsck -n` on fixture rows). The engines are the caller's: @bcachefs formats and
runs every self-check, @writer formats the writer rows (lz4, gzip), @fixture applies the ops of the
fixture rows and the damage of the damaged rows. partition.py makes the partition rows, with no engine.
A row whose engine was not given is BLOCKED, never skipped or passed.

Output, for each row: OUT/ROW/ROW.img (ROW-0.img ROW-1.img ... for several devices), OUT/ROW/manifest.tsv
(rows with a tree), OUT/ROW/ROW.abfs.manifest (those the projection can carry), OUT/ROW/ops.txt (fixture and
damaged rows), OUT/ROW/passphrase (locked rows and their refusal copies), OUT/ROW/ROW-clear-key.img
(clear_key rows: the image before set-passphrase), OUT/ROW/partitions.json (partition rows),
OUT/ROW/damaged.tsv (rows.NEXT_DAMAGED, rows.INODE_NODES), OUT/ROW/tree/ (with keep_tree). Then OUT/index.json.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time

from . import inodenode, manifest, partition, rows, superblock

PASSPHRASE = rows.PASSPHRASE
IMAGE_SIZE = 64 << 20
KILL_AFTER = 0.4  # seconds into an unclean image's format, about a third of its run on winbcachefs's box
KILL_RETRIES = 5  # rebuilds, each with twice the delay, while the kill lands before the first file
TIMEOUT = 600  # seconds for a self-check's run of the engine
INDEX = "index.json"
PARTITIONS = "partitions.json"  # a partition row's description of its disk image
DAMAGED = "damaged.tsv"  # what is damaged and what is healthy in the damaged directory
SCHEMA = 1

# A row that fails stops, but not the run
STOPS = (OSError, RuntimeError, ValueError, subprocess.SubprocessError)

# What to run to get a missing engine, for the BLOCKED message
HOW = {
    "bcachefs": "--bcachefs-bin BIN: the caller's own bcachefs (bti never builds or pins one)",
    "writer": "--writer-bin BIN: writer/build-writer.sh --url URL --sha SHA --src DIR --target-dir DIR",
    "fixture": "--fixture-bin BIN: fixture/build.sh --tools BCACHEFS_TOOLS --target-dir DIR",
}
OPTION = {"bcachefs": "--bcachefs-bin", "writer": "--writer-bin", "fixture": "--fixture-bin"}


class Failed(RuntimeError):
    """A row's build or self-check failed: exit 1."""


# running the engine

def run(cmd, timeout=TIMEOUT, secret=b""):
    """@secret on stdin, where upstream's tools read a locked filesystem's passphrase. Without one stdin
    is an empty pipe, so they refuse at once: on /dev/null upstream asks systemd-ask-password instead,
    and may wait for it."""
    return subprocess.run(cmd, capture_output=True, timeout=timeout, input=secret)


def checked(cmd, secret=b""):
    """@cmd's stdout; a failure is an error that holds all it said."""
    r = run(cmd, timeout=None, secret=secret)
    if r.returncode:
        raise Failed("%s exited %d\n--- stdout\n%s--- stderr\n%s" % (
            subprocess.list2cmdline(cmd), r.returncode, r.stdout.decode(errors="replace"),
            r.stderr.decode(errors="replace")))
    return r.stdout


def file_sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


# the image makers (corpus.py's)

def images_of(row, d):
    """The image files of @row in its directory @d: one per device; a row made from another has one."""
    n = rows.ROWS[row]["devices"] if row in rows.ROWS else 1
    if n == 1:
        return [os.path.join(d, row + ".img")]
    return [os.path.join(d, "%s-%d.img" % (row, i)) for i in range(n)]


def clear_key_of(row, d):
    """The file that keeps @row's image as it was before set-passphrase; None for a row without one."""
    return os.path.join(d, row + "-clear-key.img") if row in rows.ROWS and rows.ROWS[row]["clear_key"] else None


def format_cmd(row, bcachefs, tree, targets):
    spec = rows.SPECS[row]
    devs = [a for t in targets for a in spec["fmt_dev"] + [t]]
    return [bcachefs, "format"] + ([] if spec["empty"] else ["--source=" + tree]) + spec["fmt"] + devs


secret = rows.passphrase  # the line to give a row's engine runs on stdin


def lock(bcachefs, targets, passphrase=PASSPHRASE):
    """@passphrase set on a filesystem formatted with its key in the clear."""
    checked([bcachefs, "set-passphrase"] + targets, secret=passphrase)


def blank(imgs, size):
    for img in imgs:
        if os.path.exists(img):
            os.remove(img)
        with open(img, "wb") as f:
            f.truncate(size)


def holds_files(bcachefs, imgs):
    """Whether @bcachefs sees a dirent besides lost+found."""
    r = run([bcachefs, "list", "-b", "dirents"] + imgs)
    return any(b" type dirent " in line and b": lost+found -> " not in line for line in r.stdout.splitlines())


def format_killed(cmd, bcachefs, imgs, size=None):
    """@imgs as @cmd leaves them when it is killed with some, but not all, of its files written."""
    size = IMAGE_SIZE if size is None else size
    for attempt in range(KILL_RETRIES + 1):
        blank(imgs, size)
        p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(KILL_AFTER * 2 ** attempt)
        p.kill()
        p.wait()
        if superblock.fields(imgs[0])["clean"] != 0:
            raise Failed("the format finished before it was killed: the image is clean")
        if holds_files(bcachefs, imgs):
            return
    raise Failed("the format was killed before it wrote a file, %d times" % (KILL_RETRIES + 1))


def make_image(cmd, bcachefs, imgs, killed=False, size=None):
    """New image files @imgs of @size bytes, formatted by @cmd; @killed: unclean, see format_killed()."""
    size = IMAGE_SIZE if size is None else size
    if killed:
        format_killed(cmd, bcachefs, imgs, size)
    else:
        blank(imgs, size)
        checked(cmd)


def make_row(row, d, engines):
    """@row's tree, manifest and images in @d: formatted by the writer (writer rows) or bcachefs, locked,
    then changed by the fixture with the row's ops."""
    spec = rows.ROWS[row]
    tree, _ = rows.generate(row, d)
    imgs = images_of(row, d)
    maker = engines["writer"] if spec["writer"] else engines["bcachefs"]
    make_image(format_cmd(row, maker, tree, imgs), maker, imgs, killed=spec["unclean"], size=spec["size"])
    if spec["clear_key"]:
        shutil.copyfile(imgs[0], clear_key_of(row, d))
    if spec["locked"]:
        lock(maker, imgs, secret(row))
    if spec["fixture"]:
        checked([engines["fixture"], imgs[0], os.path.join(d, "ops.txt")])
    return imgs


def make_refusal(name, d, base_img):
    """A copy of the base row's image with its superblock changed as refusal row @name wants."""
    img = images_of(name, d)[0]
    shutil.copyfile(base_img, img)
    rows.change_refusal(name, img)
    return [img]


def make_damaged(name, d, base_img, fixture):
    """A copy of the base row's image, broken by `FIXTURE --damage IMG d/ops.txt`, the row's ops."""
    img, ops = images_of(name, d)[0], os.path.join(d, "ops.txt")
    shutil.copyfile(base_img, img)
    with open(ops, "w", newline="\n") as f:
        f.write(rows.DAMAGED[name][1] + "\n")
    checked([fixture, "--damage"] + (["--crash"] if name in rows.CRASHED else []) + [img, ops])
    if superblock.fields(img)["clean"] != (name not in rows.CRASHED):
        raise Failed("the clean bit of %s is not what the row wants" % img)
    return [img]


def make_inode_node(name, d, base_img, bcachefs):
    """A copy of the base row's image with one bit changed in a node of the inodes, and d/damaged.tsv."""
    img, described, directory = images_of(name, d)[0], os.path.join(d, DAMAGED), rows.INODE_NODES[name][1]
    if os.path.exists(described):  # an earlier build's, as in make_partition()
        os.remove(described)
    texts = [checked([bcachefs, "list", "-b"] + what + [base_img]) for what in (
        ["dirents"], ["inodes"], ["inodes", "-m", "nodes"])] + [checked([bcachefs, "show-super", base_img])]
    start, length, seed, there = inodenode.find(directory, *texts)
    shutil.copyfile(base_img, img)
    inodenode.damage(img, start, length, seed)
    with open(described, "w", newline="\n") as f:
        f.write(rows.node_text(name, there))
    return [img]


def make_partition(name, d, base_img):
    """A disk image whose second partition is the base row's image, and d/partitions.json. The partition is
    read back: it must be that image."""
    base, table = rows.PARTITIONS[name]
    img, described = images_of(name, d)[0], os.path.join(d, PARTITIONS)
    if os.path.exists(described):  # an earlier build's: --reuse takes an image only with its description
        os.remove(described)
    what = partition.make(img, table, base_img, base)
    if what["partitions"][1]["sha256"] != file_sha(base_img):
        raise Failed("partition 2 of %s is not the image of %s" % (img, base))
    with open(described, "w", newline="\n") as f:
        f.write(partition.text(what))
    return [img]


def write_damaged(name, d, base_manifest):
    """d/damaged.tsv of damaged row @name (rows.NEXT_DAMAGED)."""
    with open(os.path.join(d, DAMAGED), "w", newline="\n") as f:
        f.write(rows.damaged_text(name, manifest.read_manifest(base_manifest)))


# the self-checks: the image really is what its row says

def self_checks(row, imgs, bcachefs, clear_key=None):
    """{check: result} of image row @row, and the failures. Keys: the `list -b BTREE` patterns of
    extents/btree_keys, the dirent btree nodes (dirents_min), the unclean row's state, `fsck -n` on
    fixture rows, and that the image @clear_key opens without a passphrase."""
    spec, out, bad, listed = rows.ROWS[row], {}, [], {}
    key = secret(row)
    for btree, want in [("extents", e) for e in spec["extents"]] + spec["btree_keys"]:
        if btree not in listed:
            listed[btree] = run([bcachefs, "list", "-b", btree] + imgs, secret=key).stdout
        ok = re.search(want, listed[btree]) is not None
        out["list -b %s: %s" % (btree, want.decode())] = ok
        if not ok:
            bad.append("no key in %s shows %r" % (btree, want))
    if spec["dirents_min"]:
        r = run([bcachefs, "list", "-b", "dirents", "-m", "nodes"] + imgs, secret=key)
        n = r.stdout.count(b"type btree_ptr")
        out["dirent btree nodes"] = {"min": spec["dirents_min"], "got": n}
        if n < spec["dirents_min"]:
            bad.append("dirents in %d btree nodes, want %d or more" % (n, spec["dirents_min"]))
    if spec["unclean"]:
        unclean = superblock.fields(imgs[0])["clean"] == 0 and holds_files(bcachefs, imgs)
        out["unclean: clean bit 0, files written"] = unclean
        if not unclean:
            bad.append("not unclean with files written")
    if spec["fixture"]:
        r = run([bcachefs, "fsck", "-n"] + imgs, secret=key)
        out["fsck -n"] = r.returncode == 0
        if r.returncode:
            bad.append("fsck -n exited %d: %s" % (r.returncode, (r.stdout[-300:] + r.stderr[-300:]).decode(
                errors="replace")))
    if clear_key:
        opens = out["clear key: files listed without a passphrase"] = holds_files(bcachefs, [clear_key])
        if not opens:
            bad.append("%s does not open without a passphrase" % os.path.basename(clear_key))
    return out, bad


# selection

def select(profiles, names):
    """The rows to build for @profiles and @names: image rows first (with the bases the other rows are made
    from), then refusal, damaged and partition rows, each in `bti list` order; and row -> the first profile
    that asked for it (None: --row, or a base built for another row). Raises KeyError or ValueError for an
    unknown profile or row, or a device row."""
    asked = {}
    for p in profiles:
        if p not in rows.PROFILES:
            raise KeyError("no such profile: %s (profiles: %s)" % (p, ", ".join(rows.PROFILES)))
        for r in rows.profile_rows(p):
            asked.setdefault(r, p)
    for r in names:
        if r not in rows.names():
            raise KeyError("no such row: %s (bti list)" % r)
        asked.setdefault(r, None)
    device = [r for r in asked if r in rows.DEVICE_ROWS]
    if device:
        raise ValueError("%s: device rows are trees only (bti gen ROW DIR), never images" % ", ".join(device))
    want = set(asked) | {rows.base_of(r) for r in asked if rows.base_of(r)}
    order = [r for r in rows.names() if r in want]
    return order, {r: asked.get(r) for r in order}, set(asked)


def blocked_by(row, engines):
    """The engines @row needs that were not given (or are not executable files)."""
    return [e for e in rows.needs(row) if not engines.get(e)]


def usable(path):
    return bool(path) and os.path.isfile(path) and os.access(path, os.X_OK)


# index.json

def git_state(root):
    """{"commit", "dirty"} of the checkout @root; nulls when it is not a git checkout."""
    try:
        head = subprocess.run(["git", "-C", root, "rev-parse", "HEAD"], capture_output=True, timeout=60)
        status = subprocess.run(["git", "-C", root, "status", "--porcelain", "--untracked-files=no"],
                                capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return {"commit": None, "dirty": None}
    if head.returncode or status.returncode:
        return {"commit": None, "dirty": None}
    return {"commit": head.stdout.decode().strip(), "dirty": bool(status.stdout.strip())}


def engine_info(path):
    """{"path", "sha256", "version"} of an engine; version is `BIN version`'s output, or None."""
    try:
        r = run([path, "version"], timeout=60)
        version = r.stdout.decode(errors="replace").strip() if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        version = None
    return {"path": os.path.abspath(path), "sha256": file_sha(path), "version": version or None}


def image_entries(imgs):
    return [{"name": os.path.basename(i), "sha256": file_sha(i), "bytes": os.path.getsize(i)} for i in imgs]


def row_entry(row, profile, requested):
    """The parts of @row's index entry that come from its spec."""
    base = rows.base_of(row)
    e = {"profile": profile, "requested": requested, "base": base, "needs": rows.needs(row),
         "images": [], "manifest": None, "manifest_sha256": None, "self_checks": None, "passphrase": None,
         "ops": None, "clear_key": None, "abfs_manifest": None, "abfs_skipped": None, "partitions": None,
         "damaged": None}
    if base:
        kind, change = rows.change_of(row)
        e.update(kind=kind, tree=rows.tree_of(base) if row in rows.PARTITIONS else None, format_args=None,
                 devices=1, flags=[], change=change)
        return e
    spec = rows.ROWS[row]
    names = [os.path.basename(i) for i in images_of(row, "")]
    e.update(kind=spec["kind"], tree=rows.tree_of(row), devices=spec["devices"], flags=rows.flags(spec),
             format_args=format_cmd(row, "bcachefs", "{tree}", names)[1:])
    return e


def write_abfs(row, d):
    """@d/ROW.abfs.manifest, the projection of @d/manifest.tsv: (its path, None), or (None, why it cannot be)."""
    path = os.path.join(d, row + ".abfs.manifest")
    try:
        data = manifest.abfs_text(manifest.read_manifest(os.path.join(d, "manifest.tsv")))
    except manifest.Unrepresentable as e:
        if os.path.exists(path):  # an earlier build's
            os.remove(path)
        return None, str(e)
    with open(path, "wb") as f:
        f.write(data)
    return path, None


def write_index(out, index):
    path = os.path.join(out, INDEX)
    with open(path + ".tmp", "w", newline="\n") as f:
        json.dump(index, f, indent=1, sort_keys=True)
        f.write("\n")
    os.replace(path + ".tmp", path)
    return path


def read_index(out):
    with open(os.path.join(out, INDEX)) as f:
        index = json.load(f)
    if index.get("schema") != SCHEMA:
        raise ValueError("%s: schema %r, not %d" % (os.path.join(out, INDEX), index.get("schema"), SCHEMA))
    return index


# build

def build(out, profiles=(), names=(), bcachefs=None, writer=None, fixture=None, reuse=False, self_check=True,
          keep_tree=False, log=None):
    """The rows of @profiles and @names built in @out, and OUT/index.json written: the exit code, 0 done,
    1 a row failed (its build or a self-check), 3 a row was blocked (an engine not given), 1 before 3."""
    log = log or sys.stdout
    order, profile_of, requested = select(profiles, names)
    given = {"bcachefs": bcachefs, "writer": writer, "fixture": fixture}
    engines = {k: v for k, v in given.items() if usable(v)}
    os.makedirs(out, exist_ok=True)
    index = {"schema": SCHEMA, "bti": git_state(rows.ROOT), "rows": {},
             "engines": {k: engine_info(v) for k, v in sorted(engines.items())}}
    for k, v in given.items():
        if v and k not in engines:
            log.write("bti build: %s %s: not an executable file\n" % (OPTION[k], v))
    fresh = set()  # rows whose images were made in this run
    failed = blocked = 0
    for row in order:
        entry = row_entry(row, profile_of[row], row in requested)
        index["rows"][row] = entry
        d = os.path.join(out, row)
        start = time.monotonic()
        missing = blocked_by(row, engines)
        base = rows.base_of(row)
        if missing:
            entry["status"] = "blocked"
            entry["why"] = "; ".join("needs %s" % HOW[e] for e in missing)
            blocked += 1
            log.write("%-20s BLOCKED: %s\n" % (row, entry["why"]))
            continue
        if base and index["rows"][base]["status"] not in ("built", "reused"):
            entry["status"] = "failed"
            entry["why"] = "its base row %s was not built" % base
            failed += 1
            log.write("%-20s FAIL: %s\n" % (row, entry["why"]))
            continue
        try:
            os.makedirs(d, exist_ok=True)
            imgs = images_of(row, d)
            clear = clear_key_of(row, d)
            # a row made from another is reused only with that one reused
            also = [clear] if clear else [os.path.join(d, PARTITIONS)] if row in rows.PARTITIONS else \
                [os.path.join(d, DAMAGED)] if row in rows.INODE_NODES else []
            there = all(map(os.path.exists, imgs + also))
            take = reuse and there and not (base and base in fresh)
            if base:
                base_img = images_of(base, os.path.join(out, base))[0]
                if not take and row in rows.REFUSALS:
                    make_refusal(row, d, base_img)
                elif not take and row in rows.PARTITIONS:
                    make_partition(row, d, base_img)
                elif not take and row in rows.INODE_NODES:
                    make_inode_node(row, d, base_img, engines["bcachefs"])
                elif not take:
                    make_damaged(row, d, base_img, engines["fixture"])
                if row in rows.NEXT_DAMAGED:
                    write_damaged(row, d, os.path.join(out, base, "manifest.tsv"))
                if row in rows.PARTITIONS:  # what a reader of its bcachefs partition finds: the base's tree
                    shutil.copyfile(os.path.join(out, base, "manifest.tsv"), os.path.join(d, "manifest.tsv"))
            else:
                if take:
                    rows.generate(row, d)
                else:
                    make_row(row, d, engines)
            if not base or row in rows.PARTITIONS:
                m = os.path.join(d, "manifest.tsv")
                entry["manifest"] = os.path.relpath(m, out)
                entry["manifest_sha256"] = file_sha(m)
                abfs, entry["abfs_skipped"] = write_abfs(row, d)
                entry["abfs_manifest"] = os.path.relpath(abfs, out) if abfs else None
            if not base:
                if self_check:
                    entry["self_checks"], bad = self_checks(row, imgs, engines["bcachefs"], clear)
                    if bad:
                        raise Failed("self-check: " + "; ".join(bad))
                if not keep_tree:
                    shutil.rmtree(os.path.join(d, "tree"), ignore_errors=True)
            if secret(row):
                with open(os.path.join(d, "passphrase"), "wb") as f:
                    f.write(secret(row))
            if not take:
                fresh.add(row)
            entry["images"] = image_entries(imgs)
            if clear:
                entry["clear_key"] = image_entries([clear])[0]
            for key, name in (("passphrase", "passphrase"), ("ops", "ops.txt"), ("partitions", PARTITIONS),
                              ("damaged", DAMAGED)):
                if os.path.exists(os.path.join(d, name)):
                    entry[key] = os.path.join(row, name)
            entry["status"] = "reused" if take else "built"
            log.write("%-20s %s %5.1fs%s\n" % (row, entry["status"], time.monotonic() - start,
                                              "" if base or not self_check else "  self-checks ok"))
        except STOPS as e:
            entry["status"] = "failed"
            entry["why"] = "%s: %s" % (type(e).__name__, e)
            failed += 1
            log.write("%-20s FAIL: %s\n" % (row, entry["why"]))
        log.flush()
    write_index(out, index)
    done = sum(e["status"] in ("built", "reused") for e in index["rows"].values())
    log.write("bti build: %d rows in %s: %d done, %d failed, %d blocked\n" % (len(order), out, done, failed,
                                                                          blocked))
    return 1 if failed else 3 if blocked else 0
