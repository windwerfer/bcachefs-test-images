# Formats

What `bti` writes and what a consumer may read. **Manifest schema v1 is frozen.** It is byte for byte the
format winbcachefs's `scripts/corpus/trees.py` has written since its first committed manifest, and every
file in `manifests/` and every consumer's parser depend on it. `lib/bti/manifest.py` is its reference
implementation. It is standard library only and imports nothing else of `bti`, so a consumer may copy or
import it just to read manifests.

## Manifest schema v1

A text file of ASCII lines, each ending in `\n` (LF). It has one header line:

```
# path\tkind\tperm\tsize\tmtime\tsha256\ttarget (bytes as \xHH)
```

(`\t` is a tab; `\xHH` is the literal text.) After the header comes one line per entry: seven fields,
tab-separated.

| Field | Rule |
|---|---|
| `path` | relative to the tree's root, no leading `/`, `/` between components; raw bytes, escaped (below) |
| `kind` | `d` directory, `f` file, `l` symlink, `p` FIFO, `c` character device, `b` block device, `s` socket |
| `perm` | `mode & 0o7777`, four octal digits (`0644`) |
| `size` | file: its bytes; symlink: its target's length; anything else: `0` |
| `mtime` | `SECONDS.NNNNNNNNN` (nine digits of nanoseconds), as the generator set it; `-` where no reader can know it |
| `sha256` | files only: lowercase hex of the content; otherwise `-` |
| `target` | symlinks only: the target, escaped as `path`; otherwise `-` |

**Escaping** (`esc`): bytes 0x21 to 0x7e stay as they are, except `\` (0x5c). Every other byte, the space
included, becomes `\xHH` (two lowercase hex digits). An escaped field therefore never holds a space, tab,
newline or non-ASCII byte. `unesc` also accepts `\\` for a backslash, but `esc` never writes it.

**Order**: lines are sorted by the *raw* path bytes (memcmp order), not by the escaped text. So
`a\x01` comes before `a!`, even though `\` sorts after `!` as text.

**Left out**: the root itself, and the root's `lost+found` (every image has one, made by `format`; a
generated tree has none). A `lost+found` inside a snapshot is an entry like any other.

### Normalization (true of every committed manifest)

1. A tree is generated with every mode and mtime taken from the row's seed. Directories are touched
   last, deepest first (same depth: by path), so neither the host, its `readdir` order nor the umask
   changes a manifest.
2. A directory's size is never recorded: it is the host filesystem's.
3. A fixture row's manifest is what a reader sees from the root after the fixture's ops (`trees.model`):
   a snapshot holds a copy of its source and hides the subvolumes nested in that source.
4. A manifest of more than 500 entries is committed as `manifests/ROW.sha256`: the sha256 of the manifest
   file, in lowercase hex, and a newline. `bti gen` always writes the full manifest.
5. A manifest made on the reader side (from what a reader listed) uses the same writer, so two manifests
   are compared by `manifest.diff`, not by eye.

### Comparing: `manifest.diff(a, b, fields, names)`

The result is one line per difference. First the paths only in `a`, then those only in `b` (`only in A:
PATH`). Then, for each path both have, every field of `fields` (default: all six) that differs
(`PATH: FIELD A X, B Y`). An `mtime` of `-` on either side counts as equal to any mtime.
(`bti diff`, and its fields shared with the `abfs` projection, come with S4.)

### What v1 is not

- It does not record ownership, xattrs, ACLs, hard-link identity or sparse layout.
- On a host whose text files end lines in CRLF, `write_manifest()` writes CRLF (it is frozen as it is).
  The committed and canonical form is LF. `manifest.text()` always gives the LF bytes.
- A v2, if one is ever needed, gets a new header line, and `bti manifest --format v1` keeps writing v1.

## `bti gen ROW DIR`

```
DIR/tree/           the generated tree (DIR/tree is removed and made again; DIR itself is kept)
DIR/manifest.tsv    its v1 manifest; for a fixture row, the manifest after the ops
DIR/ops.txt         fixture rows only: the ops, one per line
```

A row whose `tree` names another row takes that row's seed, so `encrypted` makes the `v1.40-plain`
tree and manifest. Only the contents of `DIR/tree` are seeded: the times of `DIR`, `DIR/tree` and the two
files are those of the run.

### `ops.txt`

One op per line, its words separated by single spaces, each word escaped as a manifest path, so a word
never holds a space. The fixture (`bc-fixture IMG OPS`, `fixture/`) applies them in order to a formatted
image:

| Op | Meaning |
|---|---|
| `subvol PATH` | a new, empty subvolume |
| `mkdir PATH` | a directory, mode 0755 |
| `touch PATH MODE MTIME_NS` | an empty file, octal MODE, mtime in nanoseconds |
| `rename SRC DST` | a file renamed over a file, in one subvolume |
| `unlink PATH` | a file or an empty directory removed |
| `snapshot SRC DST [ro]` | a snapshot of the subvolume whose root is SRC; `ro`: read-only |

A damaged row's ops file holds the one line of `DAMAGED` in `lib/bti/rows.py`. It is applied with
`bc-fixture --damage IMG OPS`, which also takes the ops that break an image: `dangling-subvol PATH ID`
(a subvolume dirent at PATH to subvolume ID, which does not exist), `subvol-loop PATH` (a subvolume dirent
at PATH, in a subvolume other than the first, to the first: a loop), `drop-subvol PATH` (the subvolume
key of the subvolume whose root is PATH deleted, its dirent left).

## `bti mutate IMG OUTDIR`

`OUTDIR/NAME.img` holds each variant, and `OUTDIR/variants.tsv` lists them:

```
# seed SEED
# name\thow\tsize or bits
truncate-0\ttruncate\t0
...
flip-00-block123\tflip\t4038821,4038822
```

There are 8 truncations (to 0, 511, 4096, 8191, 65536 and 1 MiB, half the image, and the image less 512
bytes; a size past the end extends the file with zeros), then 24 flips. Each flip picks one 4 KiB block
that holds a nonzero byte and flips 1, 4 or 32 bits in it. A bit is numbered from the start of the
image: byte `bit // 8`, mask `1 << (bit % 8)`. The draw is Python's `random.Random(SEED)`, with SEED
taken as a string. By default SEED is `20261206:NAME`, where NAME is IMG's file name without `.img`: the
seed winbcachefs's hostile run gives row NAME. `--count N` keeps the first N, and `--list` prints the
lines without writing anything.

## `bti build --out OUT`

```
OUT/index.json                       what was built, by what (below)
OUT/ROW/ROW.img                      one image file; ROW-0.img ROW-1.img ... for a row of several devices
OUT/ROW/manifest.tsv                 rows with a tree: its v1 manifest (equal to manifests/TREE.tsv, or to its sha256)
OUT/ROW/ops.txt                      fixture rows: their ops; damaged rows: the one --damage line
OUT/ROW/passphrase                   locked rows, and refusal rows made from one: `test-only passphrase\n`
OUT/ROW/tree/                        only with --keep-tree
```

These are winbcachefs's `corpus.py` paths (`WORK/ROW/ROW.img`, `WORK/ROW/manifest.tsv`), so its check half
can take `OUT` as its `WORK`. A refusal or damaged row is `OUT/NAME/NAME.img`: a copy of its base row's
image, changed (refusal: the superblock, every copy's checksum made again; damaged: `bc-fixture --damage
IMG OUT/NAME/ops.txt`). It has no manifest of its own; its base row's is `OUT/BASE/manifest.tsv`.

A locked row is formatted with its key in the clear (`--encrypted --no_passphrase`) and then locked with
`set-passphrase`, the passphrase given on stdin. Every engine run gets stdin as a pipe: the passphrase
line where the row is locked, else empty, so a tool that would ask never waits. The unclean row's format is
killed after 0.4 s, and built again with twice the delay (up to 5 times) while the kill lands before the
first file. It is refused, not retried, if the format finished first.

### `index.json`

JSON, keys sorted, indented by one space, ending in a newline. Schema 1:

```
{"schema": 1,
 "bti": {"commit": SHA | null, "dirty": bool | null},       this checkout (dirty: tracked files changed)
 "engines": {NAME: {"path", "sha256", "version"}},         NAME: bcachefs, writer, fixture, those given;
                                                           version: `BIN version`'s output, or null
 "rows": {ROW: {
   "status": "built" | "reused" | "failed" | "blocked",   "why": the reason, when failed or blocked
   "profile": P | null,          the first profile that asked for it (null: --row, or a base built for another row)
   "requested": bool,            false: built only as the base of a refusal or damaged row
   "kind", "tree", "devices", "flags", "format_args",     from the row (null for refusal and damaged rows);
                                 format_args: format's arguments, "{tree}" for the tree, image file names
   "base": BASE | null, "change": TEXT     refusal and damaged rows: the base row and the change made
   "needs": ["bcachefs", "writer", "fixture"],            the engines the row takes
   "images": [{"name", "sha256", "bytes"}],
   "manifest": "ROW/manifest.tsv" | null, "manifest_sha256": HEX | null,
   "ops": "ROW/ops.txt" | null, "passphrase": "ROW/passphrase" | null,
   "self_checks": {CHECK: RESULT} | null}}}               null: --no-self-check, or a refusal or damaged row
```

The self-checks, run with `--bcachefs-bin` on each image row: `list -b BTREE: PATTERN` (true when the
row's pattern is in `bcachefs list -b BTREE`, for the `extents` and `btree_keys` of `lib/bti/rows.py`),
`dirent btree nodes` (`{"min", "got"}`: the `type btree_ptr` lines of `list -b dirents -m nodes`),
`unclean: clean bit 0, files written`, and `fsck -n` (fixture rows; true when it exits 0). A false one
fails the row. A consumer uses `images[].sha256` to see that its reads left an image unchanged and that
a copy arrived whole. **Image bytes are not reproducible** across builds (format writes times and a
random UUID): only the manifests are.

## `bti pack --from DIR --out OUT`

The image half of a bundle, flat, as winbcachefs's `corpus.py bundle` lays one out. `OUT` must be new or
empty. For every row packed (default: every row of `DIR/index.json` that was built or reused; `--row R`
picks rows, and a row not built is an error):

```
OUT/IMG.img.gz            each image, gzip without a name and with mtime 0, so the same image packs the same
OUT/ROW.tsv               the row's manifest
OUT/ROW.passphrase        where the row has one
OUT/ROW.ops.txt           where the row has one
OUT/index.json            DIR's index with only these rows; each image has "file" (its .img.gz), and
                          "manifest", "passphrase" and "ops" name the files here
```

Each image's sha256 is checked against `DIR/index.json` before it is packed. Exit codes: 0 done, 1 a row
not built or an image changed since the build, 2 usage (an unknown row, `OUT` not empty or in this
checkout).

## Coming later

- S4: the `abfs` projection (`bti manifest --format abfs`, and `OUT/ROW/ROW.abfs.manifest`), which writes
  Android's manifest format from v1.
