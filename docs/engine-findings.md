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
| [E1](#e1) | journal replay freed at another layout than allocated | ready | fixed (0004) | not checked | fixed (0003) |
| [E2](#e2) | superblock repair panics on a section that does not fit | ready | fixed (0005) | not checked | fixed (0004) |
| [E3](#e3) | damaged keys are dropped and the read still succeeds | being written | affected | not checked | not checked |
| [E4](#e4) | `first_bucket` past `nbuckets` is accepted | being written | affected | not checked | not checked |
| [E5](#e5) | a dropped journal key with a btree id above 63 panics | being written | affected | not checked | not checked |
| [E6](#e6) | panic in `journal/validate.rs:318` | being written | affected | not checked | not checked |
| [E7](#e7) | panic in `alloc/accounting_mem.rs:531` | being written | affected | not checked | not checked |

Patch numbers are those of each port's own `patches/`. Found by winbcachefs unless an entry says otherwise.

## E1

`JournalReplay::alloc()` allocates at a page's alignment, and the `ThinBox` that owns it frees at 8. That is undefined
behaviour; it shows only with an allocator that looks at the layout. On Windows the process ended with a corrupted heap
after opening an unclean image. Fix: winbcachefs `patches/0004`.

## E2

A superblock section that says it is empty, or longer than the superblock, panics in the repair that runs before the
validation. A bit flip in a superblock copy is enough. Fix: winbcachefs `patches/0005`.

## E3

**The important one: files go missing and nobody is told.** The engine deletes a key it finds invalid from the btree node
in memory, logs "flagging btree ... lost data" and goes on. A reader that does not ask for that state reports success.

- **See it:** row `snapshots`, variant `flip-01-block736` of `bti mutate` (one flipped bit). `bcw` listed 51 of 53 paths and
  exported 23 of 24 files with exit 0. Four more variants gave a wrong answer with exit 0. Images differ from build to
  build, so compare every variant's answer with the undamaged image's rather than looking for this one.
- **Fix:** not in the engine. Each reader has to notice the state and tell the user. winbcachefs is writing its own; how it
  reads the state will be noted here.
- **For tests:** "no crash, no hang" is not enough. Compare what a successful read returned.

## E4

`validate_member()` (`sb/members.rs:373`) subtracts with a wrap and accepts a member whose `first_bucket` is past its
`nbuckets`. A debug build then panics at `alloc/buckets.rs:1032`. A release build goes on: row `v1.24-empty`, variant
`flip-05-block16128`, ended with an error, but a two-device image made for it exported files of the right size full of
zeroes, with exit 0.

## E5

A journal key that is dropped as invalid and has a btree id above 63 panics in `data_structures/enum_set.rs:63`, through
`set_btrees_lost_data_ever`. Release builds panic too. Found by winbcachefs' journal fuzz target.

## E6

`journal/validate.rs:318`, "its size, checked": one flipped bit in a journal entry whose checksum was made again. Release
builds panic too. Found by the same fuzz target.

## E7

`alloc/accounting_mem.rs:531`, `assertion failed: r.validate(..)`: one flipped bit in a journal entry with a wrong
checksum. Release builds panic too. Found by the same fuzz target.
