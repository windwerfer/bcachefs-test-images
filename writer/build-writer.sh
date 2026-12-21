#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# The writer: upstream bcachefs-tools at the caller's pin plus writer-fix.patch,
# a Linux build used only to *write* the rows the pure engine panics on (lz4,
# gzip: `bti list`, flag writer). Their images are still self-checked by the
# caller's own bcachefs (bti build --bcachefs-bin). Prints the binary's path.
# Never touches a device. From winbcachefs's scripts/corpus/build-writer.sh,
# with the pin passed in instead of read from its UPSTREAM file.
#
# usage: writer/build-writer.sh --url URL --sha SHA --src DIR --target-dir DIR [--toolchain T]
#   --url URL         the bcachefs-tools repository to clone
#   --sha SHA         the commit to build (the caller's upstream pin)
#   --src DIR         the clone (made if missing; a clone with other changes is refused)
#   --target-dir DIR  cargo's target directory
#   --toolchain T     RUSTUP_TOOLCHAIN for the build (default: as the environment has it;
#                     winbcachefs passes its pinned 1.100.0)
set -euo pipefail

die() { echo "build-writer: $*" >&2; exit 2; }

HERE=$(cd -P "$(dirname "$0")" && pwd)
PATCH="$HERE/writer-fix.patch"
URL='' SHA='' SRC='' TARGET='' TOOLCHAIN=${RUSTUP_TOOLCHAIN:-}
while [[ $# -gt 0 ]]; do
    [[ $# -ge 2 ]] || { [[ "$1" == -h || "$1" == --help ]] || die "$1 needs a value"; }
    case "$1" in
        --url) URL=$2 ;;
        --sha) SHA=$2 ;;
        --src) SRC=$2 ;;
        --target-dir) TARGET=$2 ;;
        --toolchain) TOOLCHAIN=$2 ;;
        -h|--help) sed -n '3,17s/^# \{0,1\}//p' "$0"; exit 0 ;;
        *) die "unknown argument $1 (--help)" ;;
    esac
    shift 2
done
[[ -n "$URL" && -n "$SHA" && -n "$SRC" && -n "$TARGET" ]] || die "give --url, --sha, --src and --target-dir (--help)"
[[ "$SHA" =~ ^[0-9a-f]{40}$ ]] || die "--sha $SHA: give the full 40-hex commit"
export GIT_PAGER=cat GIT_EDITOR=true

cloned=
if [[ ! -d "$SRC/.git" ]] && [[ ! -f "$SRC/.git" ]]; then
    git clone --quiet --no-checkout "$URL" "$SRC" >&2
    cloned=1
fi
# a fresh clone is checked out even when its default branch is the pin
if [[ -n "$cloned" || "$(git -C "$SRC" rev-parse HEAD 2>/dev/null)" != "$SHA" ]]; then
    git -C "$SRC" cat-file -e "$SHA^{commit}" 2>/dev/null || git -C "$SRC" fetch --quiet "$URL" "$SHA" >&2
    git -C "$SRC" checkout --quiet --force --detach "$SHA" >&2
fi
# applied once; a tree with anything else in it is refused, not reset
if ! git -C "$SRC" apply --reverse --check "$PATCH" 2>/dev/null; then
    git -C "$SRC" diff --quiet || die "$SRC has other changes"
    git -C "$SRC" apply "$PATCH"
fi
# no rust-toolchain.toml upstream: the caller's toolchain
if [[ -n "$TOOLCHAIN" ]]; then
    export RUSTUP_TOOLCHAIN="$TOOLCHAIN"
fi
(cd "$SRC" && CARGO_TARGET_DIR="$TARGET" cargo build --quiet --release --bin bcachefs) >&2
echo "$TARGET/release/bcachefs"
