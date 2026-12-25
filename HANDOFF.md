# Handoff

Newest first; the three newest sessions are kept.

## S6 (entries, inodes and data that do not agree), 2026-12-25

Branch `trust-rows`, from 2807d7e. For macosbcachefs.

- Five rows and the profile `trust`; no other profile or row changed. `trust` is their healthy base.
- New ops of `bc-fixture`: `link`, `mknod`, `delete-subvol`, and for damage `wrong-entry`, `entry-type`, `drop-entry`,
  `drop-data`, `inode-size`, `cut-off`; the option `--crash`. `rename` is as it was; the Model now takes directories
  and subvolumes too.
- `damaged-inodes` needs no op: `lib/bti/inodenode.py` finds the node in what `bcachefs list` prints. It refuses a node
  that also holds an inode which no path of the first subvolume leads to. Inode numbers depend on the CPU the
  format ran on, so that can happen; build the row again then.

### Verification

1. Unit tests and `./bti check-manifests`: pass. The ops' parser compiled alone with `rustc --test`: 9 tests pass.
2. `inodenode.py` on an image of `trust`'s tree as formatted by bcachefs 1.40.2, without the fixture's ops: one byte
   differs, and `bcachefs list -b inodes` reports the node's checksum and shows the mode 0754.
3. In macosbcachefs' `scripts/images/bundle.sh small --export` (Linux, 2026-12-25): the fixture is compiled, its own tests pass,
   all rows of the profile are built, and that project's reader gives the expected answers on them.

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
