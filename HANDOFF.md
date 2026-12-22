# Handoff

Newest first; the three newest sessions are kept.

## S5 (symlinks, partitions, a dangling dirent), 2026-12-22

Branch `bti-s5`, from `main` aa73c5c. Commits: d73cd04 (`bc-fixture`'s new op), 51614bf (rows, `partition.py`,
manifests, tests, docs) and this file. Plan: winbcachefs `docs/agents/plan-shared-corpus.md`, sections 6 and 9
"S5". Android's kind `links` is taken from androidbcachefs b21afaa `scripts/make-test-image.sh` (read only).

### What S5 delivered

- **`symlinks`** (79 entries, 61 links): the smoke tree and two directories. `links/` is Android's kind `links`,
  names and targets unchanged; `symlinks/` is the plan's own list (to a file and a directory, `a/b -> ../c`,
  escaping, absolute, dangling, to itself, a two-link loop, a chain of 41, a 4095-byte target). Both lists have
  names of their own, so both are carried.
- **`damaged-dirent`**: `smoke-mixed` broken by the new op `dangling-dirent /mixed/ghost 999999`. `damaged.tsv`
  lists the damaged path and every healthy direct entry of `mixed/`.
- **`smoke-mixed`** (26 entries), a new image row the plan does not name: a damaged row needs a base row, and the
  smoke tree has no `mixed/`. It is also the healthy control.
- **`partition-gpt`, `partition-mbr`** (74 MiB): `lib/bti/partition.py`, no engine. An 8 MiB stub with an NTFS or
  exFAT boot sector, then the image of `smoke`. `partitions.json` describes them.
- **Profile `android-next`**: the four rows, `snapshots`, `v1.37-empty`, `multi-2dev`. Needs `--fixture-bin`.
- `index.json`: keys `partitions` and `damaged` added on every row (schema still 1). `bti pack` takes both files.

### Choices the plan left open (owner: object if you disagree)

- The profiles `windi-*` and `snapshots` keep exactly the rows they had: winbcachefs adds the new ones when it
  adopts them. `rows.DAMAGED` holds all damaged rows, `WINDI_DAMAGED` the three old ones.
- A partition row is a type of its own (`partition`) with base `smoke`. It has its own copy of `smoke`'s
  `manifest.tsv` and abfs manifest, because a reader of its partition 2 must find that tree. So `bti matrix` holds
  it to that manifest, and a reader that cannot read a partition table fails the row there.
- The build reads partition 2 back and fails the row unless it is the base's image, byte for byte.
- Partition types are Linux data (GPT) and 0x83 (MBR): bcachefs has none of its own. All IDs are fixed.
- `dangling-dirent` writes a regular file's dirent, takes inode numbers from 4097, and refuses an inode that exists
  in any snapshot.

### Verification (run 2026-12-22 on this box, on commit 51614bf; ORACLE 1.39.7)

NATIVE is winbcachefs's prebuilt `/var/tmp/bcachefs-windows-target/debug/bcw` (it names bcachefs-tools 66f0d49 and
"commit unknown").

1. `python3 -I -m unittest discover tests`: 148 tests, OK. The partition tables are read by a parser written in
   `tests/test_partition.py`, which shares nothing with the writer; it also refuses tables broken on purpose.
2. `./bti check-manifests`: exit 0, 24 trees, 0 failed. No committed manifest changed; two are new.
3. `fixture/build.sh --tools …/winbcachefs/bcachefs-tools --offline --test "$ORACLE"`: exit 0, 11 unit and 5 oracle
   tests. Not built against androidbcachefs's tree this time.
4. `./bti build --profile android-next`: exit 0, 9 rows done (7 and the bases `smoke`, `smoke-mixed`). No writer.
5. `bcw list -R` against the manifests, and `bcw cat` of every file against its sha256: equal for `symlinks`,
   `smoke-mixed`, and partition 2 cut out of both disk images (which `cmp` finds identical to `smoke.img`).
6. `bcw` on `damaged-dirent`, no panic or hang, image unchanged: `list -R`, `list /mixed`, `export` and
   `cat /mixed/ghost` exit 6 (`inode 1:999999: ENOENT_inode`), nothing exported; `cat` of `/mixed/file-0.txt` and
   `/mixed/sub/below.txt` and `list /mixed/sub` exit 0. ORACLE's `fsck -n` finds `dirent_to_missing_inode` in
   `/mixed` and nothing else.
7. `sgdisk -v` on the GPT image: "No problems found". **sfdisk is not installed**, so no outside tool has checked
   the MBR image; only the unit tests' parser has.
8. `--profile smoke`: exit 0. `--profile windi-full` with ORACLE, WRITER and the new fixture: 30 done, exit 0.
   actionlint and shellcheck: clean (no script or workflow changed).
9. `links/` and the smoke tree of `symlinks` as abfs: byte-identical to Android's `tree-manifest.py` on the tree
   of its script's embedded Python (`links`). A test pins the sha256.

Not tested: any reader on a whole partitioned disk (`bcw` refuses one with exit 4, `invalid_sb_layout`), Android's
reader on the new rows, Windows, 4096-byte sectors.

### Notes for the next sessions

- **winbcachefs**: moving the pin changes none of its profiles' rows. To adopt a row, name it with `--row`; its
  `corpus.py` needs checks for `damaged-dirent` (base `smoke-mixed`, not `snapshots`; the messages above are
  not those of `dangling-subvol`) and something that cuts partition 2 out, or reads a partition table.
- `bcw export` skips symlinks, so only `list -R` shows the targets of `symlinks`.
- **androidbcachefs**: kind `links` is the row `symlinks`, with the extra directory `symlinks/`.
- Generating `symlinks` needs a host filesystem that takes a 4095-byte link target (not XFS).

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
