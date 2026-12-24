# Engine findings

Bugs in bcachefs' engine (`fs/` of bcachefs-tools) that a port found and that can hit the other ports, since all build
the same code. For winbcachefs, androidbcachefs and macosbcachefs; all at upstream 66f0d49 on 2026-12-22.

- **One entry per bug:** what goes wrong, how to see it, the fix, and a status for each port. Facts only, no messages.
- **A port changes only its own status,** with a date: `not checked`, `affected`, `not affected` (say why), `fixed` (its
  patch). Whoever finds a bug writes the entry.
- **Copy a patch only when the entry says "ready".** Then run your own tests: it was tested on another system.
- **Each project checks this list** when a manager starts, and before a release. An entry goes away once every port's
  upstream pin holds the fix.
- What a reader must *do* with an image stays in its own repository; see [AGENTS.md](../AGENTS.md).

| Id | Bug | Fix | Windows | Android | macOS |
|---|---|---|---|---|---|
| [E1](#e1) | journal replay freed at another layout than allocated | ready | fixed (0004) | fixed (0011, 2026-12-22) | fixed (0003) |
| [E2](#e2) | superblock repair panics on a section that does not fit | ready | fixed (0005) | fixed (0012, 2026-12-22) | fixed (0004) |
| [E3](#e3) | damaged keys are dropped and the read still succeeds | ready, in the reader | fixed (`bcw`, 2026-12-23) | detected in the reader, damaged files are refused (2026-12-24); no list for the user yet | not checked |
| [E4](#e4) | `first_bucket` past `nbuckets` is accepted | ready | fixed (0006) | fixed (0013, 2026-12-22) | not checked |
| [E5](#e5) | a dropped journal key with a btree id above 63 panics | ready | fixed (0007) | fixed (0014, 2026-12-22) | not checked |
| [E6](#e6) | panic in `journal/validate.rs:318` | ready | fixed (0008) | fixed (0015, 2026-12-22) | not checked |
| [E7](#e7) | panic in `alloc/accounting_mem.rs:531` | ready | fixed (0009) | fixed (0016, 2026-12-22) | not checked |
| [E8](#e8) | a damaged btree root panics, or its btree is lost in silence | ready | fixed (0007, 0010 to 0012) | fixed (0014, 0017 to 0019, 2026-12-22) | not checked |
| [E9](#e9) | a damaged child pointer keeps the reader busy for ever, or panics | ready | fixed (0013, 2026-12-23) | fixed (0020, 2026-12-23) | not checked |
| [E10](#e10) | a btree root relabelled as an unused btree id panics | none | not affected (`bcw`, 2026-12-23): opens with `norecovery` | not affected any more (2026-12-23): opens with `norecovery`, and says damaged | not checked |
| [E11](#e11) | a btree root relabelled as another btree is lost in silence | none | not affected (`bcw`, 2026-12-23): noticed by the reader | noticed by the reader (2026-12-24) for the four btrees that are never empty; a lost extents root by each file's sector count | not checked |
| [E12](#e12) | a damaged freespace node: the open never ends, at full load | none | not checked | not affected any more (2026-12-23): opens with `norecovery` | not checked |
| [E13](#e13) | a journal bucket that cannot be read: the open waits for ever | none | not checked | ends (2026-12-23): opens with `norecovery`; the answers can be an older state, and the reader knows that a read failed | not checked |
| [E14](#e14) | an accounting node that cannot be read: the open sometimes waits for ever | none | not checked | affected (2026-12-23) | not checked |
| [E15](#e15) | a half-written newest journal entry: the engine drops older ones it needs, and refuses the disk | ready | affected (its manager's note, 2026-12-23) | fixed (0021, 2026-12-23) | not checked |
| [E16](#e16) | two copies of the index, or of the data, on one disk: "no space" on an empty disk | none | not affected (2026-12-23): it only reads | not checked | not checked |
| [E17](#e17) | an old inode is given with success, on a disk not shut down that has a snapshot | in the reader | not checked | fixed in the reader (2026-12-24) | not checked |

Patch numbers are those of each port's own `patches/`. Found by winbcachefs unless an entry says otherwise.

## E1

`JournalReplay::alloc()` allocates at a page's alignment, and the `ThinBox` that owns it frees at 8. That is undefined
behaviour; it shows only with an allocator that looks at the layout. On Windows the process ended with a corrupted heap
after opening an unclean image. Fix: winbcachefs `patches/0004`.

## E2

A superblock section that says it is empty, or longer than the superblock, panics in the repair that runs before the
validation. Fix: winbcachefs `patches/0005`.

- **When it happens** (corrected on 2026-12-22): not by one flipped bit on an image with metadata checksums, because the
  checksum is looked at first; that gives a clean error, or a good copy is used. It takes a checksum made again after the damage,
  or an image whose superblock has none (`--metadata_checksum=none`, and rows such as `v1.33-empty` and `v1.37-empty`); there one
  flipped bit is enough. With copies of the same `seq` the last one read wins, so good copies do not help.
- **Evidence:** `bcachefs-upstream-reports`, `reports/E2-superblock-section-length.md`: unmodified upstream, `testing` and `master`.

## E3

**The important one: files go missing and nobody is told.** The engine deletes a key it finds invalid from the btree node
in memory, logs "flagging btree ... lost data" and goes on. A reader that does not ask for that state reports success.

- **See it:** row `snapshots`, variant `flip-01-block736` of `bti mutate` (one flipped bit). `bcw` listed 51 of 53 paths and
  exported 23 of 24 files with exit 0. Four more variants gave a wrong answer with exit 0. Images differ from build to
  build, so compare every variant's answer with the undamaged image's rather than looking for this one.
- **Fix:** not in the engine. Each reader has to notice the state and tell the user. winbcachefs reads it
  in `crates/bcw/src/damage.rs`: after the answer it looks at the btrees flagged as lost, at nodes and replayed journal entries
  with a wrong checksum, and at missing roots, and ends with an error. It says at the top what each btree means for a reader.
- **For tests:** "no crash, no hang" is not enough. Compare what a successful read returned.

## E4

`validate_member()` (`sb/members.rs:373`) subtracts with a wrap and accepts a member whose `first_bucket` is past its
`nbuckets`. A debug build then panics at `alloc/buckets.rs:1032`. A release build goes on: row `v1.24-empty`, variant
`flip-05-block16128`, ended with an error, but a two-device image made for it exported files of the right size full of
zeroes, with exit 0. Fix: winbcachefs `patches/0006`.

## E5

A journal key that is dropped as invalid and has a btree id above 63 panics in `data_structures/enum_set.rs:63`, through
`set_btrees_lost_data_ever`. Release builds panic too. Found by winbcachefs' journal fuzz target. Fix: winbcachefs `patches/0007`.

## E6

`journal/validate.rs:318`, "its size, checked": one flipped bit in a journal entry whose checksum was made again. Release
builds panic too. Found by the same fuzz target. Fix: winbcachefs `patches/0008`.

## E7

`alloc/accounting_mem.rs:531`, `assertion failed: r.validate(..)`: one flipped bit in a journal entry with a wrong
checksum. Release builds panic too. Found by the same fuzz target. Fix: winbcachefs `patches/0009`.

## E8

A btree root in the journal or superblock that is damaged: a level out of range, a pointer the node cache cannot hold, or
one that names another btree's node. The engine panicked in three ways and lost a whole btree without a word in two. Fix:
winbcachefs `patches/0007` and `0010` to `0012`; take them together and in order. Reviewed on 2026-12-22: 53 sets of healthy
images, formats 1.0 to 1.35, read the same before and after. To know: with 0010 a damaged snapshots root refuses the whole
image, also when it has no snapshots and could be read before. A reader still has to look at the recorded loss, see E3.

## E9

A child pointer in a btree node that is a copy of an earlier sibling, or that has its parent's `seq`, makes a walk over the
btree run for ever at full load. Any reader that lists a directory tree can meet it.

- **Why:** a node read from the disk is checked against its pointer; one found in the cache was not, and the lookup never ended.
- **Fix:** winbcachefs `patches/0013`, on top of 0006 to 0012: such a pointer is an error. Reviewed on 2026-12-23: no healthy
  filesystem refused, also under a read-write stress. Tested on Linux and in the port's own tests; `fsck` ends too, but does not
  repair the pointer.
- **It panics too** (androidbcachefs, 2026-12-23): `btree/iter.rs:694`, "node ending at ..., before the iterator's position
  ...", when the nodes themselves are walked, as `check_topology` does in the open. **One flipped bit is enough, checksums or
  not:** an interior node keeps older versions of a child's pointer in its earlier bsets. A flip in the position of an older
  one makes it a key of its own, a second pointer to a node that is in the cache. The wrong checksum is only noted, the keys
  are kept.
- **See the panic:** an image with 10,000 files; in the root of `backpointers`, an older version of a child's pointer, bit 46
  of its position's `inode` (packed key: byte 21, bit 6, here 0x00 to 0x40). 3 of 3 opens panicked. With `patches/0013` each
  open is refused (`btree_need_topology_repair`). With `recovery_passes_skip_scheduled` the image opens and every file is
  right, 3 of 3.
- **The same flip in `dirents` or `inodes`** (the same image, 8 flips, one open and walk each): 1 panic and 2 endless opens
  or walks; with `recovery_passes_skip_scheduled` no panic but 3 endless ones, so the option does not replace the patch. With
  `patches/0013` all 8 ended either way, right or with an error.

## E10

`fs/btree/check_topology.rs:600`, `expect("a root, after topology_check_root()")`: a btree root in the clean section or in
the journal whose btree id became an unused one below 63. Seen with 40 and 62; 29 is refused cleanly. One flipped bit
(id ^ 0x20) is enough if the checksum is made again or there is none. Release builds panic too. The fixes for E5 and E8 do
not cover it: of 3,816 damaged copies read with them, 152 panicked, all here. Found by androidbcachefs on 2026-12-22, with
read-only options. To see it: change the id of root 17 in the clean section of a cleanly unmounted image to 40.

## E11

The same field, but the new id is that of another btree. With the dirents root of a clean image relabelled as id 3 (one bit,
checksum made again) the filesystem opens as an empty directory: no error, no "lost data", clean close. The same was seen
with the extents root in an unclean journal, with wrong file contents. The fix for E8 covers only a root entry left without
a key. A reader that looks at the recorded loss (E3) cannot see it, as nothing is recorded. Found by androidbcachefs on
2026-12-22.

**winbcachefs, 2026-12-23, E10 and E11:** 13 copies of one cleanly unmounted image, a root in its clean section relabelled: 17, 0, 1, 2, 8 and
13 as 40, 62 and 29, or as another btree. No panic. `list -R` gave the right answer or an error each time, and `export` an error with the
extents root as 1, 3 or 40. `bcw` opens with `norecovery`, so the check passes, where E10 panics, do not run; and it knows which btrees are
never empty, and that an inode with sectors needs extents (`crates/bcw/src/damage.rs`). Not tried: a root in an unclean journal.

## E12

An open, read-only and with `nochanges` too, that never ends and keeps a processor busy, after damage to a node of the
`freespace` btree, which no reader needs. Found by androidbcachefs on 2026-12-23.

- **See it:** a compressed 64 MiB image, cleanly unmounted. In the one node of `freespace`, a leaf, flip a bit in the `seq`
  of its second bset (byte 533 of the node, bit 5, here 0x30 to 0x10). All bsets after the first are lost ("btree node data
  missing: expected 13 sectors, found 1"). 2 of 3 opens did not end, 3 of 3 in the review before; the third was right, with
  the loss on record. The last line of the log, "Running the following recovery passes in the background: check_alloc_info",
  misleads: with `nochanges` that pass is never started.
- **Why:** the engine rewrites the damaged node in memory, and that commit needs a new btree node. The counters say that
  buckets are free, the `freespace` btree has none: `no_buckets_found` (`alloc/bucket_alloc.rs:520`). `bucket_alloc_from()`
  (`:429`) looks in the alloc btree instead only as long as `pass_done` is before `check_alloc_info`, and later passes have
  run by then. `alloc_sectors_wp()` (`alloc/sector_alloc.rs:173`) takes the error for one that was waited for, and tries
  again at once, for ever, with the write point locked. The open, on its way back to read-only, waits for that lock
  (`writepoint_stop()`, `alloc/write_point.rs:328`).
- **Not the compression:** the same flip in a plain 64 MiB image with 10 files: 4 of 4 opens did not end.
- **`recovery_passes_skip_scheduled` does not help:** 7 of 7 opens did not end. With `norecovery` 3 of 3 ended, every file
  right.
- **Upstream:** no patch of ours touches these files. In `master` of 2026-12-22 (4a5d18716) both places read the same; not
  tried there.

## E13

An unclean image whose journal bucket with the last flush cannot be read: the open waits for ever in `journal_replay`,
without load, after "Journal stuck? Waited for 10s, err journal_full". One failed read is enough, as from a bad cable. Found
by androidbcachefs on 2026-12-23.

- **See it:** a 64 MiB image whose writer was killed, its journal 8 buckets, all in use. Let the read of the bucket with the
  last flush fail (here at byte 2228224, entry 68 of 63 to 71), once or each time: 4 of 4 opens did not end, 4 of 4 in the
  review before.
- **Why:** a failed read is only logged (`journal/read.rs`, `read_bucket()`). The replay then starts from the flush before,
  whose entries begin in the oldest bucket: no journal space is left (`available 0`). `journal_replay()`
  (`init/recovery.rs:411`) first writes the message "Starting journal replay" to the journal and waits for space without a
  limit (`res_get_slowpath()`, `journal/journal.rs:1864`). Only the replay that has not begun could free some. `nochanges`
  does not change that.
- **`recovery_passes_skip_scheduled` does not help:** 4 of 4 opens did not end; `journal_replay` always runs. With
  `norecovery` 4 of 4 ended, but the root folder was not that of a normal open of the sound image, with
  `journal_entries_missing` as the only sign (`norecovery` replays no journal; the sound image was not opened with it).
- **For a reader:** a time limit for the open; after a single failed read a new open can succeed.
- **Upstream:** no patch of ours touches this. In `master` of 2026-12-22 (4a5d18716) the message is written first too; not
  tried there.

## E14

An image whose `accounting` leaf cannot be read: now and then the open waits for ever in `journal_replay`, without load and
without a message. Found by androidbcachefs on 2026-12-23.

- **See it:** a cleanly unmounted 64 MiB image with 10,000 files; let each read of one `accounting` leaf (not the root) fail,
  here at byte 15400960. 12 of 143 opens did not end within 25 s, the others were right in 2 to 3 s. Repeat it at least 60
  times.
- **Where:** `check_topology` repairs the gap that the lost leaf left, through keys of its own, so `journal_replay()` flushes
  at its end (`init/recovery.rs:538`) and waits in `flush_pins()` (`journal/reclaim.rs:764`) until every journal pin is gone.
  One stays: that of a btree write buffer, already on the list "flushed". 8 of 8 hangs looked at had it, unchanged for up to
  20 s; waking the waiter does not help.
- **Why** (read, not proved by a fix): the pin's flush only starts the buffer's worker (`btree/write_buffer.rs:411`). Before
  `accounting_replay_done` is set (`init/recovery.rs:448`) the worker may not write accounting keys: it keeps them "for next
  time", and the pin (`btree/write_buffer/flush.rs:532`), and stops (`write_buffer.rs:511`). If the journal's reclaim thread
  asks that early, nobody asks again: a pin on the list "flushed" is not picked twice. So it is a race.
- **A fix to try:** start the write buffers' workers once more after `accounting_replay_done` is set.
- **`recovery_passes_skip_scheduled` seems to avoid it:** 20 of 20 opens ended, also with `norecovery`. Without
  `check_topology` there are no such keys, and that flush is left out.
- **Upstream:** no patch of ours touches this. `master` (4a5d18716) flushes there too, and its worker stops the same way
  (only read, not tried).

## E15

A disk pulled out while the newest journal flush was being written is refused (`fsck_errors_not_fixed`), or read with entries
missing under `errors=continue`, though its journal has all that the flush before needs. Found by winbcachefs (46 of its
60 unclean images looked damaged) and androidbcachefs.

- **See it:** kill `bcachefs format --source` partway, and zero the second half of the newest journal entry that is a flush. Of 40
  such images of 64 MiB 33 were refused; 7 opened with right answers, one of them with `journal_entries_missing`.
- **Why:** `entry_add()` (`journal/read.rs:379`) drops entries below the largest `last_seq` of the flushes read so far, and takes
  it from an entry whose checksum is wrong too. `newest_flush()` then goes back to the flush before the torn one, whose entries,
  or itself, are gone. The second, full read drops the same.
- **Fix:** androidbcachefs `patches/0021`: `last_seq` counts only if the checksum is good. All 40 then answer as without the torn
  entry, also 8 of 10 GiB with a journal of 80 MiB; sound and unclean images as before. Its test is
  `journal_newest_flush_torn`. Not tested: encrypted, several devices, `journal_rewind`, the journal scrub.
- **Without the patch:** the option `read_entire_journal` avoids it, but keeps the whole journal in memory (by default 1/128 of the
  device). It also opens a disk marked unclean whose superblock lists no journal (`clean-bit-cleared`); the patch does not.
- **Upstream** (only read): `master` is the pin 66f0d49. `testing` (607772c13) and `for-1.41` (6a286abb1) have rewritten the
  read, and still take `last_seq` without looking at the checksum. The patch does not apply there as it is.

## E16

A single disk cannot be formatted with two copies of the index (`--metadata_replicas=2`), though upstream's handbook says that a
file system on one device may ask for two copies, and gets the second when a second device is added. This is in the writing half
of the engine: a reader never meets it. Found by winbcachefs, 2026-12-23.

- **See it:** `truncate -s 4G x.img; bcachefs format --metadata_replicas=2 x.img` ends with `ENOSPC_disk_reservation at
  alloc/capacity.rs:886`. Unmodified tools 1.39.7, and 1.40.2 in a VM (kernel 7.3.4). With 1.39.7 at 256 MiB, 1 GiB and 4 GiB: the
  size does not matter. `--data_replicas=2` (1.40.2): the format works, then copying a 5 MB file fails with "No space left on device".
  With `--durability=2` added it works, but writes one real copy.
- **Why** (read, not proved with an older version): since bda6a9e30 and what follows it (2026-09-18) free space is counted by how many
  different devices can hold a copy. With one device the space for two copies is 0. The reason given there is a good one: before,
  space was reported that could not be used, and fewer copies were written than asked for.
- **Upstream:** `master` (b25ace8dd) still counts by devices, only read, not run. The public issues have no report with this error (searched 2026-12-23).

**Not a bug, but a question: why never two copies on one device?** That rule is on purpose. bda6a9e30 says "A device holds at most one
copy of anything", the handbook that the allocator avoids "placing multiple replicas on the same device", and a key with two pointers
to one device is invalid (`ptr_to_duplicate_device`). No reason was found in the source, the handbook or a short web search. So on
one disk the index always has one copy, and one flipped bit in it puts every file under that node in doubt; Btrfs keeps two copies there by
default. The index is small: about 1 MB for 1 GB in 4 files, about 10 MB for 20,000 files of 6 kB (two test images). To allow it, the
allocator, the key check and probably the space accounting and repair would change, and older versions would call the second copy an error, so it
needs a new format version. A fix of the bug above would not bring it. To ask upstream one day, only on the owner's word.

## E17

On a disk that was not shut down and has a snapshot, `inode::find_by_inum` can give an inode as it was before: wrong size, dates and link
count, with success and no message. Found by androidbcachefs, 2026-12-24.

- **See it:** an unclean image whose journal is not replayed (`norecovery`), with a file cut to 1 MiB before a snapshot was taken: it came out
  whole, in its old size.
- **Why** (read in the code): the lookup goes through the key cache. Its fill (`btree/key_cache/fill.rs`, `btree_key_cache_fill`) clears
  `WITH_JOURNAL` and looks in the journal only for a key at the exact position, snapshot included. A newer key of the snapshot above, which a
  normal lookup would find, is missed as long as the journal is not replayed.
- **Avoid it in a reader:** look the inode up without the cache: `subvolume::lookup` for the snapshot, then `inode::find_by_inum_snapshot`
  with empty flags (androidbcachefs `tools/fs-read/src/trust.rs`, `find_inode`). No fix in the engine.
- **Not looked at:** other cached lookups in the engine, opens that replay the journal, whether upstream's newer branches differ.
