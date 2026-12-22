# AGENTS.md

Rules for anyone, human or agent, changing this repository. The README says what the repository is for.

## Hard rules

1. **Files only.** No block device, partition, mount, loop device or `sudo`, ever. Images are plain files
   in a directory the caller gives (outside this checkout; `bti` refuses the checkout, `/dev`, `/host-dev`,
   `/proc` and `/sys`).
2. **No image in git.** Not `*.img`, not `*.img.gz`, nothing over 5 MiB. CI's hygiene job refuses them.
   Only manifests are committed (`manifests/ROW.tsv`, or `ROW.sha256` past 500 entries).
3. **Standard library only, Python 3.9+.** No `tomllib`, no third-party package, no `match`. Everything
   runs under `python3 -I` (the `bti` entry point puts `lib/` on `sys.path`). Nothing writes bytecode
   or other files into the checkout.
4. **The engine is the caller's.** `bti` never builds, downloads or pins bcachefs. A missing engine is
   BLOCKED (exit 3), never skipped or passed. `fixture/build.sh` and `writer/build-writer.sh` build
   against the tree or pin the caller names, and never write into that tree.
5. **Manifest schema v1 is frozen** ([docs/format.md](docs/format.md)). Changing the header, the escaping
   or the order would change every committed manifest and every consumer's parser. A new schema gets a
   new header, and v1 keeps being written.
6. **A seed change is a manifest change.** If a tree generator, a seed or a row's `tree` changes, its
   committed manifest changes in the same commit, with the reason in the message. Never edit a manifest
   by hand: regenerate it with `bti gen ROW DIR`.
7. **Images, not expectations.** This repository describes what an image *is*. What a reader must do
   with it (exit codes, messages, golden outputs) belongs to each consumer. The one exception is
   [docs/engine-findings.md](docs/engine-findings.md), engine bugs all ports share: a port changes only its own status.

## Before committing

```sh
python3 -I -m unittest discover tests
./bti check-manifests
./bti list --markdown > docs/rows.md     # when rows or profiles changed (a test checks it)
```

The workflow is linted with actionlint, the shell scripts with shellcheck. Every source file carries
`SPDX-License-Identifier: GPL-2.0-only` in its first three lines (`#` or `//` comment).

## Layout

```
bti                 entry point (python3 -I safe)
lib/bti/            cli, rows (ROWS, PROFILES), trees, manifest (v1), superblock, hostile, partition,
                    build, pack, matrix
manifests/          committed manifests, checked by `bti check-manifests`
fixture/            the bc-fixture crate; fixture/build.sh --tools DIR builds it against a bcachefs-tools
writer/             build-writer.sh (the pin as arguments) and writer-fix.patch
tests/              unit tests (stand-ins only: no format, no device)
docs/format.md      manifest schema v1, ops.txt, variants.tsv, bti build's output, index.json, partitions.json,
                    damaged.tsv, bti pack
docs/rows.md        every row and profile (generated)
docs/engine-findings.md   engine bugs the ports share, with each port's status
```

`fixture/build.sh` writes `fixture/bcachefs-tools` (a link) and `fixture/Cargo.lock` (seeded from the
caller's tree), both ignored by git, and builds only in a target directory outside this checkout. Never
commit a `Cargo.lock` here: the caller's tree locks the dependencies. Shell scripts pass
`shellcheck` (CI runs it).
