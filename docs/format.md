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
`bti diff` (below) prints them.

### What v1 is not

- It does not record ownership, xattrs, ACLs, hard-link identity or sparse layout.
- On a host whose text files end lines in CRLF, `write_manifest()` writes CRLF (it is frozen as it is).
  The committed and canonical form is LF. `manifest.text()` always gives the LF bytes.
- A v2, if one is ever needed, gets a new header line, and `bti manifest --format v1` keeps writing v1.

## The `abfs` projection

Another consumer's manifest format, unchanged. `bti manifest --format abfs FILE` writes it from a v1
manifest, and `bti build` writes it as `OUT/ROW/ROW.abfs.manifest`. It has no header; one line per entry,
sorted by the raw path bytes:

```
TYPE\tSIZE\tSHA256\tPATH\tTARGET\n
d     -     -                      PATH   -
f     bytes sha256 of the content  PATH   -
l     bytes sha256 of the target   PATH   TARGET
```

- `PATH` and `TARGET` are the bytes they are: nothing is escaped.
- `perm` and `mtime` are dropped. A symlink's `sha256`, `-` in v1, is that of its target's bytes.
- The root's `lost+found`, which v1 leaves out, is there: `d\t-\t-\tlost+found\t-\n`, in its sorted place.
- It cannot carry a path or target that holds a tab or a newline (the row `names`), nor a kind other than
  `d`, `f` and `l` (the FIFO of `v1.40-plain`). `bti manifest --format abfs` then writes nothing on stdout,
  names the entry and exits 1. `bti build` writes no `ROW.abfs.manifest` and records why (`abfs_skipped`).

The `android` rows' projections, and that of `symlinks` without its directory `symlinks/`, are byte for byte
what their consumer's own scripts make of the same trees (`tests/test_abfs.py` holds their sha256).

## `bti diff [--fields LIST] A B`

Compares two manifests, each v1 or abfs (told apart by v1's header line). Two v1 manifests are compared on
all six fields; otherwise both as the abfs projection has them, on `kind`, `size`, `sha256` and `target`
(a v1 side gets its `lost+found` and its symlinks' sha256 first). `--fields` names fewer, comma-separated:
`path` (always compared), `type` or `kind`, `perm`, `size`, `mtime`, `sha256`, `target`. The output is
`manifest.diff`'s lines and a count of the paths that differ. Exit codes: 0 equal (nothing printed), 1
different, 2 usage: a file that is no manifest (or is empty, or cut short), or a field not both have.

## `bti matrix --truth DIR [--truth DIR]... --reader NAME=DIR [--reader NAME=DIR]...`

What several readers made of one or more image sets, against generator truth. A **set** is a `bti build`
output, named by its directory's name. Give the sets oldest engine first (refused when the versions in
`index.json` say otherwise). A **reader** is a directory its consumer filled; `bti` runs no reader:

```
DIR/ROW/outcome.json         {"class": "ok" | "refused" | "crash" | "hang", "code": N}
DIR/ROW/manifest.tsv         class ok, rows with a tree: what it read, as v1 ...
DIR/ROW/ROW.abfs.manifest    ... or as abfs (manifest.tsv wins if both are there)
```

With several sets, these lie under `DIR/SET/`. A row only readers have (a hostile variant from `bti
mutate`, say) gets a line too, of type `extra`.

A reader named `old` or `PLATFORM-old` was built from the first set's engine; every other reader from the
last set's. Each cell is `=` (equal to the truth on the fields both manifests have), `≠ N` (N paths
differ), or the class. `!` marks a failed cell, `?` one to review, and `(...)` an informative one.

| Cell | Rule |
|---|---|
| any | fails on `crash` or `hang`, or without a valid `outcome.json` (`missing`, `invalid`) |
| **required**: a reader on a set of its own engine or an older one | an image row must be `=`; `refused`, `≠ N`, `no manifest` and `bad manifest` fail |
| **informative**: an old reader on a newer set | an image row's other outcomes are only printed: refusing a newer version is fine |
| refusal row, `PLATFORM-old` against `PLATFORM-new` | `ok` then `refused` fails; `refused` then `ok` is for review |
| damaged or extra row, the same two | any other change of class is for review |

A refusal, damaged or extra row has no truth, so only its class counts, and what the class *should* be is
the consumer's to check. A partition row is held to its manifest like an image row: its reader opens the
bcachefs partition. On an image row a new reader is not compared with the old one: on an older set
both must equal the truth, so they equal each other. A row the set itself failed to build, or whose
manifest is not the one `index.json` describes, is `no truth` and fails. Exit codes: 0 no failure, 1 a
failure, 2 usage. Images are not compared: their bytes are not reproducible.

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
| `rename SRC DST` | in one subvolume: a file renamed over a file, or a directory or a subvolume to a new name |
| `unlink PATH` | a file or an empty directory removed |
| `link SRC DST` | another name, DST, for the file SRC, in one subvolume; its inode remembers the newest |
| `mknod PATH KIND MODE MTIME_NS` | a special file; KIND: `p` pipe, `s` socket, `c:MAJOR:MINOR` or `b:MAJOR:MINOR` device |
| `delete-subvol PATH` | the subvolume whose root is PATH deleted; its snapshots stay |
| `snapshot SRC DST [ro]` | a snapshot of the subvolume whose root is SRC; `ro`: read-only |

A damaged row's ops file holds the lines of `DAMAGED` in `lib/bti/rows.py`. It is applied with
`bc-fixture --damage IMG OPS`, which also takes the ops that break an image. The engine writes what they
change, with valid checksums. With `--crash` too, the fixture ends without a shutdown, all it did being in the
journal on disk: the image is unclean.

| Op | Meaning |
|---|---|
| `dangling-subvol PATH ID` | a subvolume dirent at PATH to subvolume ID, which does not exist |
| `dangling-dirent PATH INUM` | a regular file's dirent at PATH to inode INUM (4097 or more), which does not exist in any snapshot; refused when it does |
| `subvol-loop PATH` | a subvolume dirent at PATH, in a subvolume other than the first, to the first: a loop |
| `drop-subvol PATH` | the subvolume key of the subvolume whose root is PATH deleted, its dirent left |
| `wrong-entry PATH TARGET` | a new dirent at PATH to the inode, or the subvolume, that TARGET is; the inode is left as it is and names TARGET as its place |
| `entry-type PATH TYPE` | the dirent at PATH says another type than its inode: `f` file, `d` directory, `l` symlink |
| `drop-entry PATH` | the dirent at PATH deleted; the inode is left as it is |
| `drop-data PATH` | every extent of a file or symlink deleted, its size kept |
| `inode-size PATH SIZE` | the size in the inode of a file or symlink changed, its extents kept |
| `cut-off truncate PATH SIZE` | the key in `logged_ops` with which a truncate of PATH to SIZE begins; nothing of the truncate itself |
| `cut-off insert PATH OFFSET LENGTH` | the same for LENGTH bytes to be inserted at OFFSET (multiples of 4096) |
| `cut-off collapse PATH OFFSET LENGTH` | the same for LENGTH bytes to be taken out at OFFSET |
| `cut-off inserted PATH OFFSET LENGTH` | the key of an insert in its last state: only the key is left to be deleted |

A later open for writing finishes what a `cut-off` key says and deletes the key: these ops belong into the last
run of the fixture on an image.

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
                                     (a partition row: its base's, the tree in its bcachefs partition)
OUT/ROW/ops.txt                      fixture rows: their ops; damaged rows: their --damage ops
OUT/ROW/ROW.abfs.manifest            rows with a tree the abfs projection can carry
OUT/ROW/passphrase                   locked rows, and refusal rows made from one: the row's passphrase and `\n`
OUT/ROW/ROW-clear-key.img            clear_key rows: the image before set-passphrase; opens without a passphrase
OUT/ROW/partitions.json              partition rows: the table, and what each partition holds (below)
OUT/ROW/damaged.tsv                  damaged-dirent, damaged-inodes: what is damaged, and what is not (below)
OUT/ROW/tree/                        only with --keep-tree
```

Without `--profile` or `--row` it builds the profile `smoke`. The passphrase is `test-only passphrase`
unless the row has its own (`lib/bti/rows.py`); it protects nothing. An image is 64 MiB unless the row has a
size. The `android` rows, `symlinks` and `smoke-mixed` have a fixed UUID and a label, so their images must
not be used together where a UUID has to be unique. A kept `tree/` has no `lost+found`.

These are winbcachefs's `corpus.py` paths (`WORK/ROW/ROW.img`, `WORK/ROW/manifest.tsv`), so its check half
can take `OUT` as its `WORK`. A refusal or damaged row is `OUT/NAME/NAME.img`: a copy of its base row's
image, changed (refusal: the superblock, every copy's checksum made again; damaged: `bc-fixture --damage
[--crash] IMG OUT/NAME/ops.txt`, or for `damaged-inodes` one bit in a btree node of the inodes). It has no manifest of its own; its base row's is `OUT/BASE/manifest.tsv`. A partition
row is `OUT/NAME/NAME.img` too, made from its base row's image without any engine.

A locked row is formatted with its key in the clear (`--encrypted --no_passphrase`) and then locked with
`set-passphrase`, the passphrase given on stdin. Every engine run gets stdin as a pipe: the passphrase
line where the row is locked, else empty, so a tool that would ask never waits. The unclean row's format is
killed after 0.4 s, and built again with twice the delay (up to 5 times) while the kill lands before the
first file. It is refused, not retried, if the format finished first.

### `partitions.json`

A partition row's image is a disk of 512-byte sectors with two partitions, each starting on a whole MiB.
Partition 1 (8 MiB) is a **stub**: one boot sector with the signature of NTFS (`partition-gpt`) or exFAT
(`partition-mbr`) and zeros. That is enough to detect it; there is no filesystem to read. Partition 2 is the
base row's image, byte for byte. A last free MiB holds the backup GPT, or nothing (MBR). The GPT has 128
entries and a protective MBR; the MBR has two primary partitions, no extended one. Every ID is fixed, so these
images must not be used together where a disk or partition ID has to be unique. JSON, keys sorted, schema 1:

```
{"schema": 1, "image": "ROW.img", "bytes": N, "sector_size": 512,
 "table": "gpt" | "mbr",
 "disk_id": GUID | "0x" and 8 hex digits,           the GPT's disk GUID, the MBR's disk signature
 "partitions": [{"index": 1 or 2, "type": GUID | "0x07" | "0x83", "id": GUID | null, "name": TEXT | null,
                 "first_sector", "sectors",         as the table has them (GPT: sectors, not the last LBA)
                 "offset", "bytes",                 the same in bytes
                 "sha256",                          of all the partition's bytes
                 "filesystem": "ntfs" | "exfat" | "bcachefs",
                 "stub": bool,                      true: a signature only
                 "row": BASE | null}]}              the row whose image it is, and so whose manifest
```

The types are Microsoft basic data (`ebd0a0a2-...`) and Linux filesystem data (`0fc63daf-...`), `0x07` and
`0x83`: bcachefs has no partition type of its own, so a reader has to look for its superblock.

### `damaged.tsv`

Of `damaged-dirent`: the one directory that `damaged-dirent` damages. A header line, then `PATH\tSTATE` lines, PATH escaped and
sorted as in a v1 manifest and relative to the root:

```
# path\tstate (bytes as \xHH)
mixed/file-0.txt\thealthy
mixed/ghost\tdamaged
...
```

`damaged` is the path the op broke, which is not in the base row's manifest; `healthy` is every other direct
entry of that directory. What lies deeper, and the rest of the image, is as `OUT/BASE/manifest.tsv` has it.
Whether a reader must show the healthy entries or may refuse the directory is its consumer's to say. Where the
damaged entry comes in the directory's on-disk order differs between builds (names are hashed with a random seed).

Of `damaged-inodes`: every path whose inode is in the btree node that was changed. `damaged` is the directory
whose mode has one bit less there (0754 for 0755); `same-node` is every other one, whose inode is as it was. The
node's checksum is wrong, so a reader cannot verify any of them. All else is as `OUT/BASE/manifest.tsv` has it.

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
   "requested": bool,            false: built only as the base of another row
   "kind", "tree", "devices", "flags", "format_args",     from the row; "refusal", "damaged" or "partition", and
                                 null tree and format_args, for a row made from another (partition: its base's tree);
                                 format_args: format's arguments, "{tree}" for the tree, image file names
   "base": BASE | null, "change": TEXT     rows made from another: the base row and what was done to its image
   "needs": ["bcachefs", "writer", "fixture"],            the engines the row takes
   "images": [{"name", "sha256", "bytes"}],
   "manifest": "ROW/manifest.tsv" | null, "manifest_sha256": HEX | null,
   "abfs_manifest": "ROW/ROW.abfs.manifest" | null, "abfs_skipped": why the projection cannot carry the row | null,
   "ops": "ROW/ops.txt" | null, "passphrase": "ROW/passphrase" | null,
   "partitions": "ROW/partitions.json" | null, "damaged": "ROW/damaged.tsv" | null,
   "clear_key": {"name", "sha256", "bytes"} | null,       clear_key rows: ROW-clear-key.img, not one of "images"
   "self_checks": {CHECK: RESULT} | null}}}               null: --no-self-check, or a row made from another
```

The self-checks, run with `--bcachefs-bin` on each image row: `list -b BTREE: PATTERN` (true when the
row's pattern is in `bcachefs list -b BTREE`, for the `extents` and `btree_keys` of `lib/bti/rows.py`),
`dirent btree nodes` (`{"min", "got"}`: the `type btree_ptr` lines of `list -b dirents -m nodes`),
`unclean: clean bit 0, files written`, `fsck -n` (fixture rows; true when it exits 0), and
`clear key: files listed without a passphrase` (clear_key rows). A false one
fails the row. A partition row is read back while it is built: partition 2 must be the base's image. A consumer
uses `images[].sha256` to see that its reads left an image unchanged and that a copy arrived whole. **Image
bytes are not reproducible** across builds (format writes times and a random UUID): only the manifests are.

## `bti pack --from DIR --out OUT`

The image half of a bundle, flat, as winbcachefs's `corpus.py bundle` lays one out. `OUT` must be new or
empty. For every row packed (default: every row of `DIR/index.json` that was built or reused; `--row R`
picks rows, and a row not built is an error):

```
OUT/IMG.img.gz            each image, gzip without a name and with mtime 0, so the same image packs the same
OUT/ROW-clear-key.img.gz  where the row has one, packed as the images are
OUT/ROW.tsv               the row's manifest
OUT/ROW.abfs.manifest     where the row has one
OUT/ROW.passphrase        where the row has one
OUT/ROW.ops.txt           where the row has one
OUT/ROW.partitions.json   where the row has one
OUT/ROW.damaged.tsv       where the row has one
OUT/index.json            DIR's index with only these rows; each image, and "clear_key", has "file" (its
                          .img.gz), and "manifest", "abfs_manifest", "passphrase", "ops", "partitions" and
                          "damaged" name the files here
```

Each image's sha256 is checked against `DIR/index.json` before it is packed. Exit codes: 0 done, 1 a row
not built or an image changed since the build, 2 usage (an unknown row, `OUT` not empty or in this
checkout).
