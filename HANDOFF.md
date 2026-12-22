# Handoff

Newest first; the three newest sessions are kept.

## S4 (Android rows, abfs, diff, matrix), 2026-12-22

Branch `bti-s4`, from `main` 0a67790. Commits: 2d03011 (code, manifests, tests, docs) and this file. Source:
androidbcachefs 28b849f `scripts/make-test-image.sh` and `scripts/tree-manifest.py` (read only). Plan:
winbcachefs `docs/agents/plan-shared-corpus.md`, sections 4, 5, 7 and 9 "S4". Answers A1 to A6 as confirmed.

### What S4 delivered

- **Rows** (`rows.ANDROID_ROWS`), each with Android's fixed UUID and its label. The label ends in Android's
  *kind*, not our row name:

  | Row | Android kind | Label | Entries (v1) | Manifest |
  |---|---|---|---|---|
  | `smoke` | `smoke` | `abfs-smoke` | 13 | `smoke.tsv` |
  | `smoke-zstd` | `compressed` | `abfs-compressed` | 17 | `smoke-zstd.tsv` |
  | `smoke-encrypted` | `encrypted` | `abfs-encrypted` | 13 | `smoke.tsv` (tree of `smoke`) |
  | `smoke-many` | `many` | `abfs-many` | 10,014 | `smoke-many.sha256` |
  | `usb-stick` (256 MiB) | `usb-stick` | `abfs-usb-stick` | 14 | `usb-stick.tsv` |

  The 20 winbcachefs rows are `rows.WINDI_ROWS` now; `ROWS` is both. `windi-full` is still 20 + 7 + 3.
- **`bti build`**: `--profile smoke` by default; row fields `size`, `passphrase`, `clear_key`. The clear-key copy
  is in `index.json` as `clear_key`, *not* in `images`. Also new there: `abfs_manifest`, `abfs_skipped` (schema
  still 1, keys only added). `--reuse` needs the clear-key copy too. `bti pack` takes both files along.
- **`bti manifest --format abfs`**, **`bti diff`**, **`bti matrix`**: rules in docs/format.md.
  `manifest.load()` reads either format and refuses an empty or cut-short file, so a reader that died while
  writing is not "equal".
- `tests/test_abfs.py` pins the sha256 of Android's own manifest of each kind, so CI notices a row that no
  longer fits Android without needing its checkout.
- The README no longer names androidbcachefs (Q3). The name stays in `lib/` only inside the test data itself (the
  SHAKE seed, `hello.txt`, the passphrase). CI needed no change.

### Decisions in `bti matrix` the plan left open (owner: object if you disagree)

- With several `--truth`, a reader's results are under `DIR/SET/ROW/`, SET being the truth directory's name; with
  one, under `DIR/ROW/`. Truths are given oldest engine first (checked against `index.json`'s versions).
- `old`/`PLATFORM-old` has the first set's pin, any other name the last set's. With three or more sets there is
  no name for a middle pin: such a reader is held to every set.
- A missing or invalid `outcome.json` fails in every cell, informative ones too: it might hide a crash. A row the
  truth set itself failed or was blocked on also fails.
- Refusal rows: `ok` then `refused` fails (`future-minor-ok`). Damaged and hostile rows: any change of class that
  is not a crash or hang is for review.
- New against old on an image row is not compared separately: both must equal the truth on the older sets.

### Verification (run 2026-12-22 on this box, on commit 2d03011; ORACLE 1.39.7, Python 3.13.5)

1. **abfs, byte for byte**: `cmp` of `bti gen ROW` + `bti manifest --format abfs` against `tree-manifest.py`:
   **identical for all 5** (14, 18, 14, 10,015 and 15 lines). The reference trees come from
   `make-test-image.sh`'s embedded Python, extracted and run as it is. The script itself was **not** run: it
   applies patches and builds inside androidbcachefs, which was read-only here.
2. **Default build**, no `--profile` or `--row`: exit 0, **1.587 s** wall (2.485 s on its first run). Limit 30 s.
3. **`--profile android`**: exit 0, 5 done, **25.2 s** (`smoke-many` 17.4 s). `smoke-encrypted-clear-key.img`,
   `passphrase` and all five `.abfs.manifest` are there; `index.json` has 2d03011, `dirty: false`.
4. Beyond the brief: androidbcachefs's prebuilt `abfs-host-smoke` read all five images and the clear-key copy
   (the locked one with `OUT/ROW/passphrase`). `bti matrix` on its manifests: every image row `=`, exit 0. The
   clear-key copy's manifest is the locked image's. The images' sha256 did not change.
5. `./bti check-manifests`: exit 0, 22 trees, 0 failed. `python3 -I -m unittest discover tests`: 132 tests, OK.
   All 21 Python files parse with `feature_version=(3, 9)`. actionlint and shellcheck 0.10.0: clean.
6. Regression, just before the commit: `--profile windi-full` with ORACLE and WRITER: 25 done, 0 failed, 5
   blocked. **The 5 fixture rows were not built**: S2's `/var/tmp/bti-fixture-win` is gone. Their code path is
   covered only by the stand-in tests in this session.
7. The four-way table (two sets, old and new readers) ran only on stand-in directories, never with real old and
   new engines.
8. winbcachefs and androidbcachefs, and both `bcachefs-tools`: HEAD and `git status --ignored` the same before
   and after.

### Notes for the next sessions

- **androidbcachefs's switch**: map `--kind` to the rows above. Names differ: `clear-key.img` is
  `ROW-clear-key.img`, `KIND.manifest` is `ROW.abfs.manifest`, and `.img.sha256` is in `index.json`. A kept
  `tree/` has no `lost+found` directory (the `.abfs.manifest` lists it).
- Its script has a sixth kind, `links` (directory symlinks, chains, loops), which the plan and this brief do not
  have. S5's `symlinks` row should cover it.
- An engine asks on its inherited stdin for a locked image's passphrase, `show-super` too: always give it a pipe.

## S2 (build, fixture, writer, profiles), 2026-12-21

Branch `bti-s2`, from `main` 1400f95. Commits: 6a2ea0f (`fixture/`), c4396ad (`writer/`), a3e162a (`bti build`,
`bti pack`, `index.json`, tests, docs, CI), and this file. Source: winbcachefs bd3971c
`crates/bcw-fixture/` and `scripts/corpus/` (`corpus.py`'s image half, `build-writer.sh`, `writer-fix.patch`).
Plan: winbcachefs `docs/agents/plan-shared-corpus.md`, section 9 "S2".

### What S2 delivered

- `lib/bti/build.py` and `bti build --out DIR (--profile P | --row R)... [--bcachefs-bin] [--writer-bin]
  [--fixture-bin] [--reuse] [--no-self-check] [--keep-tree]`:
  - From corpus.py, unchanged in behaviour: `format_cmd`, `run`/`checked` (stdin always a pipe, the
    passphrase on it for locked rows), `lock`, `blank`, `holds_files`, `format_killed` (`KILL_AFTER` 0.4 s,
    doubled, `KILL_RETRIES` 5), `make_image`, `images_of`, `IMAGE_SIZE`, `PASSPHRASE`.
  - Refusal rows are `OUT/NAME/NAME.img`, a copy of the base image changed by `rows.change_refusal`.
    Damaged rows are `OUT/NAME/NAME.img`, changed by `bc-fixture --damage IMG OUT/NAME/ops.txt`. Bases are
    built first, even when not asked for (`"requested": false`).
  - The self-checks run with `--bcachefs-bin`: the `extents`/`btree_keys` patterns, the dirent btree nodes,
    the unclean state, and `fsck -n` on fixture rows. A failed one fails the row.
  - BLOCKED: a row whose engine is not given (or is not an executable file) is reported with the way to
    get that engine, and the other rows still build. Exit codes: 0, 1 (failed; 1 wins over 3), 2 (usage),
    3 (blocked).
  - `--profile` or `--row` is required (owner's decision 2). Device rows are refused (gen only).
- `OUT/index.json`, schema 1 (docs/format.md): `bti` commit and dirty, `engines` (path, sha256, `BIN
  version`), and per row: status, profile, requested, kind, tree, devices, flags, format_args, base,
  change, needs, images (name, sha256, bytes), manifest and its sha256, ops, passphrase, self_checks.
- `lib/bti/pack.py` and `bti pack --from DIR --out DIR [--row R]...`: flat `IMG.img.gz` (reproducible gzip:
  no name, mtime 0), `ROW.tsv`, `ROW.passphrase`, `ROW.ops.txt` and a filtered `index.json`. Each image is
  checked against the build's index first.
- `fixture/` (crate `bc-fixture`, owner's decision 4): the sources of `bcw-fixture` with only the renames,
  the SPDX lines and one doc comment changed. The oracle test reads `BC_FIXTURE_ORACLE`, then `BCW_ORACLE`.
  `fixture/build.sh --tools DIR [--target-dir DIR] [--test ORACLE] [--offline]` works like this:
  - It links `fixture/bcachefs-tools` to DIR and seeds `fixture/Cargo.lock` from `DIR/Cargo.lock`. It lets
    cargo trim that lock, then refuses any package that is not exactly as DIR locks it.
  - It passes DIR's `[patch.crates-io]` table (relative paths made absolute: androidbcachefs patches
    `linux-keyutils` to `../third_party/`) and `DIR/.cargo/config.toml` (`RUSTC_BOOTSTRAP` for fs/,
    errno/, vstructs/), each through `cargo --config`.
  - It builds `--locked` in a target directory that must lie outside the checkout and DIR.
  - Three fixes were needed beyond the plan. Cargo makes a path dependency under a workspace's directory a
    member of that workspace, so `[workspace] exclude = ["bcachefs-tools"]`. Cargo reads its config only
    from the cwd, hence the `--config` for the tree's `.cargo/config.toml`. And a `[patch]` applies only
    from the root manifest, hence the patch table.
- `writer/build-writer.sh --url URL --sha SHA --src DIR --target-dir DIR [--toolchain T]`, and
  `writer/writer-fix.patch` byte for byte.
- `manifests/dev-encrypted.tsv` deleted (owner's decision 1). `rows.flags()` moved from `cli.py`.
- `tests/test_build.py`, 25 tests: `FormatKilled` and `RunStdin` from test_corpus.py, plus build,
  `index.json`, BLOCKED, self-check failures, failure-over-block, reuse, keep-tree, refusals of `bti
  build`, selection order, pack round trip, reproducible gzip, and pack refusals. They use stand-in engines
  (Python scripts that log every call and what stdin held), with 2 MiB images.
- Docs and CI:
  - README (build, pack, engines), AGENTS.md (layout, rule 4), docs/format.md (build output, `index.json`,
    pack, the `--damage` ops), and docs/rows.md regenerated.
  - CI, owner's decision 3 kept (3.9 syntax floor plus the runner's Python). The SPDX check now covers
    `*.sh`, `*.rs` and `*.toml`, a tracked `Cargo.lock` is refused, and shellcheck runs on `*.sh`.

### Verification (run 2026-12-21 on this box; `. /var/tmp/bcw/env.sh`)

ORACLE `/var/tmp/bcw/oracle-target/release/bcachefs` (`version` 1.39.7), WRITER
`/var/tmp/bcw/writer-target/release/bcachefs` (1.40.2), NATIVE `/var/tmp/bcachefs-windows-target/debug/bcw`.
Python 3.13.5, cargo 1.100.1 (stable; winbcachefs pins 1.100.0).

1. `python3 -I -m unittest discover tests`: **Ran 103 tests, OK**.
2. `./bti check-manifests`: **exit 0**, "18 trees, 0 failed", **no `note` line**.
3. `CARGO_TARGET_DIR=/var/tmp/bti-fixture-win fixture/build.sh --tools
   /workspaces/bcachefs/winbcachefs/bcachefs-tools --test "$ORACLE"` (tree at 991b73d): **exit 0**, 11 unit
   and 4 oracle tests pass. The oracle test binary run by hand with `--nocapture` and
   `BC_FIXTURE_ORACLE=$ORACLE`: 4 passed, no "not run". Without the variable it prints "not run" 3 times,
   so the tests really ran the oracle. Only rustc's `stable_features` warnings for upstream's
   `#![feature(allocator_api)]` (1.100.1).
4. The same with `--tools /workspaces/bcachefs/androidbcachefs/bcachefs-tools` (f0ee9f1cd) into
   `/var/tmp/bti-fixture-andi`: **exit 0**, the same 11 + 4 tests pass (checked by hand as well).
   `git status` of androidbcachefs and its `bcachefs-tools` was **identical before and after**. Its untracked
   `tools/target/` predates this session.
5. `./bti build --profile windi-full --bcachefs-bin "$ORACLE" --writer-bin "$WRITER" --fixture-bin
   /var/tmp/bti-fixture-win/release/bc-fixture --out /var/tmp/bti-s2/full`: **exit 0**, "30 rows: 30
   done, 0 failed, 0 blocked" (20 + 7 + 3), about 2.5 min.
   - `index.json` checks: sorted-key bytes, every image's sha256 and size, every manifest equal to the
     committed one (or its sha256), 18 self-checks all true.
   - Run again on the committed code (a3e162a), with steps 1, 2 and 6 repeated: the same results. Its
     `index.json` has `"bti": {"commit": "a3e162a…", "dirty": false}`, and the build took 1 min 11 s.
6. winbcachefs's unchanged `corpus.py bundle /var/tmp/bti-s2/full "$ORACLE" "$NATIVE" /var/tmp/bti-s2/bundle
   /var/tmp/bti-fixture-win/release/bc-fixture` (run `python3 -I -B`): **exit 0, "images 9, checks 561,
   passes 561"**.
   - Its `bundle.json` holds the 10 base images byte-identical to bti's (reused, not rebuilt). Its own
     refusal copies are byte-identical to bti's.
   - Its damaged copies differ from bti's, as expected: the fixture's writes are not byte-reproducible.
   - So an extra check, `/var/tmp/bti-s2/verify/all_rows.py`, imports corpus.py and runs its
     `check_images` on all 20 rows and on bti's *own* refusal and damaged images, with native `bcw` in
     bcw.exe's place: **"images 20, checks 26388, passes 26388"**, exit 0.
   - winbcachefs `git status` is clean at bd3971c. `scripts/corpus/__pycache__/` predates this session
     (Dec 15 to 17).
7. `/var/tmp/bcw/tools/actionlint .github/workflows/ci.yml` (1.7.12, shellcheck 0.10.0 on `PATH`, so the
   `run:` scripts were checked too): **exit 0**. `shellcheck fixture/build.sh writer/build-writer.sh`:
   **clean**.
8. Also: `writer/build-writer.sh --url /var/tmp/bcw/writer-pin --sha 66f0d49… --src /var/tmp/bti-s2/writer-src
   --target-dir /var/tmp/bti-s2/writer-target --toolchain 1.100.0` built from a fresh clone: **exit 0**,
   the patch applied. `bti pack` of the full output: **exit 0**, 30 rows, 37 MB of `.img.gz`.

Left in `/var/tmp`: `/var/tmp/bti-fixture-win` (836 MB, the bc-fixture build used above, kept for S3),
`/var/tmp/bti-s2/logs/` and `/var/tmp/bti-s2/verify/all_rows.py` (small). Everything else was removed: the
images, the bundle, the pack, the writer clone and build, and `/var/tmp/bti-fixture-andi`.

### Notes for S3 (and later)

- winbcachefs's bundle and check half take bti's `OUT` as their `WORK` unchanged. Base images are reused.
  Refusal and damaged copies are made again by corpus.py at `WORK/BASE/NAME.img` (bti's own are at
  `OUT/NAME/NAME.img`). S3 can switch corpus.py to bti's (`index.json` `base`).
- winbcachefs CI builds the fixture in `crates/bcw-fixture` (`.../target/release/bcw-fixture`). S3: `fixture/build.sh --tools
  bcachefs-tools --target-dir …`, with `RUSTUP_TOOLCHAIN=1.100.0` if the pin matters. The binary is now
  `bc-fixture`. `BCW_ORACLE` still works for its oracle test.
- `fixture/build.sh` needs the git dependencies (funty-2 etc.) fetched once. `--offline` after that.
  Only one build at a time per checkout (the link and the lock are shared).
- `index.json` `engines.fixture.version` is null: `bc-fixture` has no `version` subcommand (it exits 2).
  Adding one is a small S3/S4 item if consumers want it.
- `--reuse` still needs the engines of the rows (a writer row without `--writer-bin` is BLOCKED even
  if its image exists). That is strict on purpose: the self-checks need `--bcachefs-bin` anyway.
- Plan Q6 (fixture against another tree): it builds and passes its oracle test against both patched
  trees. Pure upstream was not tried.
- A path dependency's workspace: if `fixture/` is ever nested deeper, keep the `exclude`, or fs/ silently
  joins the wrong workspace ("workspace.dependencies was not defined").

## S1 (bootstrap, no engine), 2026-12-21

Branch `bti-s1`, from `main` b19ca8c (LICENSE only); the work is commit 30224f3. Source: winbcachefs
bd3971c `scripts/corpus/`.
Plan: winbcachefs `docs/agents/plan-shared-corpus.md`, section 9 "S1".

### What S1 delivered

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

### Verification (run 2026-12-21, Python 3.13.5, on this box)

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

### Notes and questions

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

### For S2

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
