# bcachefs-test-images

Seeded test trees, their manifests and the recipes for bcachefs test images, shared by the read-only
bcachefs ports that test against them (winbcachefs today; androidbcachefs to follow). Every byte, mode and
time of a tree comes from a seed, so a row's manifest is the same on every host and is committed here.
Images are not committed. Each consumer builds them from these recipes with its own pinned `bcachefs`.

`bti` is the command line: Python 3.9+, standard library only, nothing to install.

## Status

| Session | What | State |
|---|---|---|
| S1 | trees, rows, profiles, manifest schema v1, `list`, `gen`, `check-manifests`, `mutate`, `manifest` | here |
| S2 | `bti build` (format, lock, unclean kill, fixture, damage, self-checks), `bti pack`, the `bc-fixture` crate, the writer | next |
| S4, S5 | Android rows and the `abfs` manifest projection, `bti diff`/`matrix`; symlink, partition and damaged-dirent rows | later |

## The rules

- Files only: no block device, no mount, no `sudo`, no loop device. `bti` refuses an output directory
  inside this checkout or under `/dev`, `/host-dev`, `/proc` or `/sys`.
- No image in git (`.gitignore`; CI refuses `*.img` and any file over 5 MiB).
- The engine is passed in, never built or pinned here (S2: `--bcachefs-bin`, `--writer-bin`, `--fixture-bin`).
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
python3 -I -m unittest discover tests      # no device, no format, no engine
./bti check-manifests
```

## Licence

GPL-2.0-only ([LICENSE](LICENSE)). Every source file carries `SPDX-License-Identifier: GPL-2.0-only`.
The generator comes from winbcachefs (`scripts/corpus/` at bd3971c), and its history stays there.
