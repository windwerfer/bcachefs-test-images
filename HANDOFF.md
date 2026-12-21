# Handoff: S1 (bootstrap, no engine), 2026-12-21

Branch `bti-s1`, from `main` b19ca8c (LICENSE only); the work is commit 30224f3. Source: winbcachefs
bd3971c `scripts/corpus/`.
Plan: winbcachefs `docs/agents/plan-shared-corpus.md`, section 9 "S1".

## What S1 delivered

- `bti` entry point (`python3 -I` safe, writes no bytecode) and `lib/bti/`:
  - `trees.py`: winbcachefs's copy. **Every function body is unchanged.** The manifest half (`kind_of`,
    `manifest`, `esc`, `unesc`, `write_manifest`, `read_manifest`) moved verbatim to `manifest.py`, and
    `trees.py` imports it back (`trees.esc is manifest.esc`, tested). The SPDX line is `GPL-2.0-only` (the
    plan's layout), and the docstring has a provenance line.
  - `manifest.py`: schema v1 (frozen), plus `HEADER`, `text()` (LF bytes), `sha256_line()` and `diff()`.
    It is stdlib only and imports nothing else of bti.
  - `superblock.py`: unchanged except for the SPDX line and a provenance line.
  - `hostile.py`: `variants()`/`mutate()` unchanged, plus `seed(row)` (= `20261206:ROW`, corpus.py's
    hostile seed), `listing()` and `line()`.
  - `rows.py`: the image half of `ROWS` (20) and `DEVICE_ROWS` (11, flagged `device=True`, gen only). It
    also has `REFUSALS` (7) as data, `(base, superblock function, args)` instead of lambdas, `DAMAGED` (3)
    as `(base, ops line)`, `SUBSET`, `BUNDLE_ROWS`, and 8 profiles: `windi-subset`, `windi-bundle`,
    `windi-full`, `old-versions`, `compression`, `snapshots`, `refusals`, `device-trees`. Left out (reader
    expectations stay in winbcachefs): `export`, `aliases`, and every exit code and message.
  - `cli.py`: `list [--profile P] [--markdown]`, `gen ROW DIR`, `check-manifests`,
    `mutate IMG [OUTDIR] [--seed S] [--count N] [--list]`, `manifest --format v1 FILE`. Exit codes: 0, 1
    (check failed), 2 (usage, unknown row, refused path). Output paths inside the checkout or under
    `/dev`, `/host-dev`, `/proc`, `/sys` are refused.
- `manifests/`: all 16 `*.tsv` and 3 `*.sha256`, copied byte for byte (no `*.subvolumes`: those are bcw
  goldens and stay in winbcachefs).
- `tests/`: 78 tests in `test_trees`, `test_manifest`, `test_superblock`, `test_hostile`, `test_rows`
  and `test_cli`. Carved from winbcachefs: `Model`, `OpsFile`, `SuperblockFile`, `Variants`, the manifest
  round trip, and `gen` from `Main`. The rest is new (CLI, rows, diff, escaping and order, umask
  independence, and `docs/rows.md` matching `bti list --markdown`).
- `README.md`, `AGENTS.md`, `docs/format.md` (v1, `ops.txt`, `variants.tsv`), `docs/rows.md` (generated),
  `.gitignore`, `.github/workflows/ci.yml`. CI has three jobs. *tests*: unit tests, a Python 3.9 syntax
  floor, `bti check-manifests`, and a check that nothing was written into the checkout. *hygiene*: no
  `*.img` and the like, no file over 5 MiB, SPDX in every Python file. *workflows*: actionlint 1.7.12,
  pinned and SHA-256 checked. The action pins are winbcachefs's.

## Verification (run 2026-12-21, Python 3.13.5, on this box)

1. `python3 -I -m unittest discover tests`: **Ran 78 tests, OK** (about 1 s).
2. `./bti check-manifests`: **exit 0**, "18 trees, 0 failed" (about 21 s, mostly I/O). It notes
   `dev-encrypted.tsv` as "no row's tree" (see below).
3. For every row of winbcachefs `corpus.SPECS` (31 rows: 20 `ROWS` and 11 `DEVICE_ROWS`), I ran
   `corpus.py gen ROW A` and `bti gen ROW B`. `diff -r --no-dereference A B` was empty except GNU diff's
   fixed line for FIFOs ("File … is a fifo while file … is a fifo", which it prints even for identical
   FIFOs). I also compared a stat listing of `tree/`'s contents (type, mode, size, mtime to the
   nanosecond, link target), which `diff -r` does not cover: equal for all. **31 rows, 0 failed.** I did
   not compare the times of `DIR`, `DIR/tree` and the two files, because they are the run's own, in both
   tools.
4. On a copy of a real 64 MiB `v1.40-plain.img` (built earlier by winbcachefs, under
   `/var/tmp/bcw/images/corpus`), `bti mutate --list` gave the same 32 variants as
   `corpus.variants(img, random.Random(seed))`, for both the default seed `20261206:v1.40-plain` and
   `"another seed"`. `bti mutate IMG OUTDIR` wrote 32 images, all byte-identical to `corpus.mutate`'s.
   - Extra cross-checks, all passed: the 7 refusal changes on copies of the real `v1.40-plain`/`encrypted`
     images give the same bytes as corpus.py's lambdas; the image half of all 20 + 11 rows, the row order,
     `DAMAGED`'s ops lines, `SUBSET`, `BUNDLE_ROWS` and the `REFUSALS` names all equal corpus.py's.
5. `/var/tmp/bcw/tools/actionlint .github/workflows/ci.yml` (1.7.12): **exit 0**. shellcheck is not
   installed on this box, so actionlint's shellcheck pass over the `run:` scripts happens only in CI.

The verification scripts lived in `/var/tmp/bti-s1-verify/` and were removed afterwards. winbcachefs was
only read: `git status` is clean at bd3971c, and its `scripts/corpus/` has no new files (imports used
`-I -B`). androidbcachefs was only read: it does show uncommitted edits (`make-test-image.sh`,
`host-smoke.sh`, `image.rs`, from about 15:30 today), but they are not from this session.

## Notes and questions

- **`manifests/dev-encrypted.tsv`** is copied as instructed, but no row uses it. It holds the header only,
  and `dev-encrypted`'s tree is `dev-bulk`, so winbcachefs's `manifest_matches` never reads it either. It
  looks like a stray from winbcachefs c65f138. `check-manifests` prints a `note` and does not fail.
  Owner: delete it here (and in winbcachefs in S3)?
- **Python 3.9 floor**: CI checks syntax only (`ast.parse(feature_version=(3, 9))`), and I found no
  post-3.9 API by grep. Neither sibling repo has a pinned `actions/setup-python`, and I did not invent a
  pin. Adding a real 3.9 job needs that pin (owner's choice).
- **Profiles**: `smoke`, `android` and `android-next` are not defined yet, because their rows come in S4
  and S5. So `bti build`'s default profile `smoke` (plan section 4) has no rows until S4. S2 needs a
  default that exists until then, or `--profile`/`--row` made required.
- The profile `snapshots` and the row `snapshots` share a name, as the plan has them. Profiles and rows
  are separate namespaces.
- **`mutate`'s default seed** comes from the file name. For a multi-device row's first member
  (`multi-2dev-0.img`), pass `--seed 20261206:multi-2dev` to get winbcachefs's hostile variants.
- `bti diff` (CLI) is left for S4 with the `abfs` fields. `manifest.diff()` exists now.

## For S2

- `build.py` takes from winbcachefs corpus.py: `format_cmd`, `checked`/`run` (passphrase on stdin),
  `lock`, `blank`, `holds_files`, `format_killed` (`KILL_AFTER`, `KILL_RETRIES`), `make_image`, `build`,
  `images_of`, `IMAGE_SIZE`, `PASSPHRASE`, and the self-checks (`check_extents` and the `dirents_min`
  count; `fsck -n` on fixture rows). Its tests: `FormatKilled` and `RunStdin` in test_corpus.py.
  `rows.change_refusal()` and `rows.DAMAGED[name][1]` are ready for the refusal and damaged rows.
- The fixture crate is **`bc-fixture`** (not `bti-fixture`, the owner's decision), in `fixture/`. The
  docs already say `bc-fixture`. `.gitignore` already covers `target/` and `fixture/bcachefs-tools`.
- S3 (winbcachefs's kit and `winvm/corpus.sh` copy `trees.py`): `trees.py` now needs `manifest.py` beside
  it *as a package* (`from .manifest import …`). Note that winbcachefs has its own
  `scripts/real/manifest.py`. Copying `lib/bti/` whole avoids any clash.
