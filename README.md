# bcachefs-test-images

Seeded test trees, their manifests and the recipes for bcachefs test images, shared by the read-only
bcachefs ports that test against them (winbcachefs and another consumer, an Android reader). Every byte, mode and
time of a tree comes from a seed, so a row's manifest is the same on every host and is committed here.
Images are not committed. Each consumer builds them from these recipes with its own pinned `bcachefs`.

`bti` is the command line: Python 3.9+, standard library only, nothing to install.

## Status

| Session | What | State |
|---|---|---|
| S1 | trees, rows, profiles, manifest schema v1, `list`, `gen`, `check-manifests`, `mutate`, `manifest` | done |
| S2 | `bti build` (format, lock, unclean kill, fixture, damage, self-checks, `index.json`), `bti pack`, the `bc-fixture` crate (`fixture/`), the writer (`writer/`) | done |
| S4 | the Android rows, profiles `smoke` (the default) and `android`, the `abfs` manifest projection, `bti diff`, `bti matrix` | done |
| S5 | the rows `symlinks`, `damaged-dirent` (from `smoke-mixed`), `partition-gpt` and `partition-mbr`, profile `android-next` | done |
| S6 | the rows `trust`, `wrong-entries`, `cut-off`, `cut-off-clean`, `damaged-inodes`, profile `trust` | the fixture's new ops not compiled yet |

## The rules

- Files only: no block device, no mount, no `sudo`, no loop device. `bti` refuses an output directory
  inside this checkout or under `/dev`, `/host-dev`, `/proc` or `/sys`.
- No image in git (`.gitignore`; CI refuses `*.img` and any file over 5 MiB).
- The engine is passed in, never built or pinned here (`--bcachefs-bin`, `--writer-bin`, `--fixture-bin`). A row
  whose engine is missing is BLOCKED (exit 3), never skipped or passed.
- A committed manifest changes only when its row's tree is meant to change. `bti check-manifests` proves
  that the seed still makes every committed manifest.
- Manifest schema v1 is frozen ([docs/format.md](docs/format.md)).

## Use

```sh
./bti list                                  # every row and profile, and what building each needs
./bti list --profile windi-subset
./bti gen v1.40-plain /var/tmp/x            # /var/tmp/x/tree and /var/tmp/x/manifest.tsv (and ops.txt)
./bti check-manifests                       # exit 0: every row's manifest is the committed one
./bti mutate IMG /var/tmp/hostile           # 32 truncated and bit-flipped copies, and variants.tsv
./bti mutate IMG --list --seed S            # the same variants as lines, nothing written
./bti manifest --format v1 FILE             # a v1 manifest, normalized, on stdout
./bti manifest --format abfs FILE           # its abfs projection: type, size, sha256, path, target, raw bytes
./bti diff [--fields LIST] A B              # two manifests, v1 or abfs, on the fields both have: exit 0 equal, 1 not
./bti matrix --truth OUT --reader NAME=DIR  # what readers made of the images of OUT, against generator truth
```

Every row is in [docs/rows.md](docs/rows.md), which `./bti list --markdown` writes.

### Building images

```sh
./bti build --out /var/tmp/x --bcachefs-bin BIN                            # the default, --profile smoke: seconds
./bti build --out /var/tmp/x --bcachefs-bin BIN --profile android
./bti build --out /var/tmp/x --bcachefs-bin BIN --fixture-bin F --profile android-next
./bti build --out /var/tmp/x --bcachefs-bin BIN --profile windi-subset     # needs --fixture-bin too (snapshots)
./bti build --out /var/tmp/x --bcachefs-bin BIN --writer-bin W --fixture-bin F --profile windi-full
./bti build --out /var/tmp/x --bcachefs-bin BIN --row v1.40-plain --row future-major
./bti pack --from /var/tmp/x --out /var/tmp/x-packed                       # .img.gz, manifests, index.json
```

`--profile` and `--row` are repeatable and add up; with neither, `bti build` takes `--profile smoke` (one
64 MiB image). Refusal, damaged and partition rows build their base row first. Each row lands in `OUT/ROW/`
(`ROW.img`, or `ROW-0.img` ... for several devices, `manifest.tsv`, and where they apply `ROW.abfs.manifest`,
`ops.txt`, `passphrase`, `ROW-clear-key.img`, `partitions.json` and `damaged.tsv`), and `OUT/index.json` records
every row, image sha256 and engine ([docs/format.md](docs/format.md)). Each image row is self-checked with
`--bcachefs-bin`: the extents and keys it is named for, its dirent btree nodes, the unclean state, `fsck -n`
after the fixture, a clear-key copy that opens without a passphrase. `--reuse` takes the images already in
`OUT`, `--no-self-check` skips the checks, `--keep-tree` keeps `OUT/ROW/tree`. Exit codes: 0 done, 1 a row
failed (its build or a self-check), 2 usage, 3 blocked (a row needs an engine that was not given; the message
says how to get it). Image bytes are not reproducible (format writes times and a random UUID); manifests are.

The engines, all the caller's:

- `--bcachefs-bin`: the caller's own `bcachefs` (its pin, its patches). It formats every row except the
  writer rows and runs every self-check.
- `--writer-bin`: for the writer rows (lz4, gzip), which need a small fix for writing offline.
  `writer/build-writer.sh --url URL --sha SHA --src DIR --target-dir DIR [--toolchain T]` clones URL at
  SHA into DIR, applies `writer/writer-fix.patch` once, builds it and prints the binary's path.
- `--fixture-bin`: `bc-fixture` (`fixture/`), which adds the subvolumes and snapshots of the fixture rows
  and breaks the damaged rows (`--damage`). `fixture/build.sh --tools DIR [--target-dir DIR] [--test
  ORACLE]` builds it against the caller's `bcachefs-tools` checkout DIR and prints the binary's path. It
  links `fixture/bcachefs-tools` to DIR, starts `fixture/Cargo.lock` from `DIR/Cargo.lock` (refusing any
  package that is not exactly as DIR locks it), passes DIR's `[patch.crates-io]` table and
  `.cargo/config.toml`, and builds `--locked` in the target directory (`--target-dir` or
  `$CARGO_TARGET_DIR`, outside this checkout and DIR). DIR is only read. `--test ORACLE` also runs the
  crate's tests, its oracle test against the `bcachefs` binary ORACLE (`BC_FIXTURE_ORACLE`; winbcachefs's
  `BCW_ORACLE` is read too). It is known to build against both consumers' patched
  trees. One build at a time per checkout (the link and the lock are shared).

A consumer pins a commit of this repository and calls `bti` from a checkout of it. For example, with
winbcachefs:

```sh
git -C ../bcachefs-test-images checkout "$PINNED_SHA"
python3 -I ../bcachefs-test-images/bti gen names "$WORK/names"
```

And with another consumer, whose reader writes `abfs` manifests:

```sh
python3 -I ../bcachefs-test-images/bti build --profile android --bcachefs-bin "$BIN" --out "$WORK/images"
python3 -I ../bcachefs-test-images/bti diff "$WORK/images/smoke/manifest.tsv" "$WORK/read/smoke.manifest"
```

### Comparing readers

`bti matrix` prints one table per image set, row by reader, and exits 1 when a required cell failed. It runs
no reader: each consumer leaves an `outcome.json`, and a manifest of what it read, per row
([docs/format.md](docs/format.md)). For a rebase, old and new engine on two platforms:

```sh
./bti build --bcachefs-bin OLD --out /var/tmp/m/old-set && ./bti build --bcachefs-bin NEW --out /var/tmp/m/new-set
./bti matrix --truth /var/tmp/m/old-set --truth /var/tmp/m/new-set \
  --reader linux-old=R1 --reader linux-new=R2 --reader windows-old=R3 --reader windows-new=R4
```

### Symlinks, partitions, a damaged directory

- `symlinks` has two directories of links: `links/` (to directories, chained, to the parent, broken, escaping,
  absolute, a loop with trailing slashes) and `symlinks/` (to a file, dangling, to itself, a loop, a chain of 41,
  a target of 4095 bytes). A host filesystem must take a 4095-byte target to generate the tree (ext4 does, XFS
  stops at 1024).
- `partition-gpt` and `partition-mbr` are disk image *files*: a stub partition with an NTFS or exFAT signature,
  then the `smoke` image. `partitions.json` says where each lies. To cut the second one out for a reader that
  takes a bare filesystem: `dd if=ROW.img of=fs.img bs=1M iflag=skip_bytes,count_bytes skip=OFFSET count=BYTES`.
- `damaged-dirent` is `smoke-mixed` with one directory entry that leads to no inode; `damaged.tsv` lists it and the
  healthy entries beside it.

### Entries, inodes and data that do not agree

- `trust` is healthy: hard links (also with the remembered name removed, and renamed), a pipe, a socket, device
  nodes, renamed and deleted subvolumes and snapshots of them. Its inodes are in several btree nodes.
- `wrong-entries`: entries that lead to another file, directory or subvolume, entries of another type than their
  inode, a lost name of a hard link, and symlinks without data or longer than their data.
- `cut-off`, without a shutdown, and `cut-off-clean`, after one: files whose truncate, insert or collapse was begun.
- `damaged-inodes`: one bit changed in a btree node of the inodes; `damaged.tsv` lists the paths in that node.

## Tests

```sh
python3 -I -m unittest discover tests      # no device, no format, no engine (stand-in engines)
./bti check-manifests
fixture/build.sh --tools DIR --target-dir /var/tmp/bti-fixture --test "$ORACLE"   # bc-fixture's own tests
```

## Licence

GPL-2.0-only ([LICENSE](LICENSE)). Every source file carries `SPDX-License-Identifier: GPL-2.0-only`.
The generator comes from winbcachefs (`scripts/corpus/` at bd3971c), `fixture/` from its `crates/bcw-fixture/`
(also bd3971c), and their history stays there.
