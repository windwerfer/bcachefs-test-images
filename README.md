# bcachefs-test-images

Seeded test trees, their manifests and the recipes for bcachefs test images, shared by the read-only
bcachefs ports that test against them (winbcachefs today; androidbcachefs to follow). Every byte, mode and
time of a tree comes from a seed, so a row's manifest is the same on every host and is committed here.
Images are not committed. Each consumer builds them from these recipes with its own pinned `bcachefs`.

`bti` is the command line: Python 3.9+, standard library only, nothing to install.

## Status

| Session | What | State |
|---|---|---|
| S1 | trees, rows, profiles, manifest schema v1, `list`, `gen`, `check-manifests`, `mutate`, `manifest` | done |
| S2 | `bti build` (format, lock, unclean kill, fixture, damage, self-checks, `index.json`), `bti pack`, the `bc-fixture` crate (`fixture/`), the writer (`writer/`) | here |
| S4, S5 | Android rows and profiles (`smoke` the default then), the `abfs` manifest projection, `bti diff`/`matrix`; symlink, partition and damaged-dirent rows | later |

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
```

Every row is in [docs/rows.md](docs/rows.md), which `./bti list --markdown` writes.

### Building images

```sh
./bti build --out /var/tmp/x --bcachefs-bin BIN --profile windi-subset     # needs --fixture-bin too (snapshots)
./bti build --out /var/tmp/x --bcachefs-bin BIN --writer-bin W --fixture-bin F --profile windi-full
./bti build --out /var/tmp/x --bcachefs-bin BIN --row v1.40-plain --row future-major
./bti pack --from /var/tmp/x --out /var/tmp/x-packed                       # .img.gz, manifests, index.json
```

`bti build` needs `--profile` or `--row` (both repeatable, and they add up); there is no default profile
until S4 adds `smoke`. Refusal and damaged rows build their base row first. Each row lands in `OUT/ROW/`
(`ROW.img`, or `ROW-0.img` ... for several devices, `manifest.tsv`, and `ops.txt` or `passphrase` where
they apply), and `OUT/index.json` records every row, image sha256 and engine
([docs/format.md](docs/format.md)). Each image row is self-checked with `--bcachefs-bin`: the extents and
keys it is named for, its dirent btree nodes, the unclean state, `fsck -n` after the fixture.
`--reuse` takes the images already in `OUT`, `--no-self-check` skips the checks, `--keep-tree` keeps
`OUT/ROW/tree`. Exit codes: 0 done, 1 a row failed (its build or a self-check), 2 usage, 3 blocked (a row
needs an engine that was not given; the message says how to get it). Image bytes are not reproducible
(format writes times and a random UUID); manifests are.

The engines, all the caller's:

- `--bcachefs-bin`: the caller's own `bcachefs` (its pin, its patches). It formats every row except the
  writer rows and runs every self-check.
- `--writer-bin`: for the writer rows (lz4, gzip), which pure upstream panics on writing.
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
  `BCW_ORACLE` is read too). It is known to build against winbcachefs's and androidbcachefs's patched
  trees. One build at a time per checkout (the link and the lock are shared).

A consumer pins a commit of this repository and calls `bti` from a checkout of it. For example, with
winbcachefs:

```sh
git -C ../bcachefs-test-images checkout "$PINNED_SHA"
python3 -I ../bcachefs-test-images/bti gen names "$WORK/names"
```

And with androidbcachefs, the trees its rows will share once S4 adds them:

```sh
python3 -I ../bcachefs-test-images/bti list --profile old-versions
python3 -I ../bcachefs-test-images/bti gen v1.37-empty /var/tmp/abfs/images/v1.37-empty
```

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
