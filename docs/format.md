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
never holds a space. The fixture (winbcachefs's `bcw-fixture` today, `bc-fixture` from S2) applies them
in order to a formatted image:

| Op | Meaning |
|---|---|
| `subvol PATH` | a new, empty subvolume |
| `mkdir PATH` | a directory, mode 0755 |
| `touch PATH MODE MTIME_NS` | an empty file, octal MODE, mtime in nanoseconds |
| `rename SRC DST` | a file renamed over a file, in one subvolume |
| `unlink PATH` | a file or an empty directory removed |
| `snapshot SRC DST [ro]` | a snapshot of the subvolume whose root is SRC; `ro`: read-only |

A damaged row's ops file holds the one line of `DAMAGED` in `lib/bti/rows.py`. It is applied with
`--damage` (S2).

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

## Coming later

- S2: `bti build`'s output (`OUT/ROW/ROW.img`, `OUT/ROW/manifest.tsv`, `OUT/index.json`) and `bti pack`.
- S4: the `abfs` projection (`bti manifest --format abfs`), which writes Android's manifest format from v1.
