#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Builds bc-fixture against the caller's bcachefs-tools and prints the binary's
# path. bti never builds or pins bcachefs: the tree (its fs/, its Cargo.lock and
# its [patch.crates-io] table) is the caller's, and is only read.
#
# usage: fixture/build.sh --tools DIR [--target-dir DIR] [--test ORACLE] [--offline]
#   --tools DIR       a bcachefs-tools checkout (fs/, Cargo.toml, Cargo.lock), as
#                     the caller builds its own bcachefs from (patched or not)
#   --target-dir DIR  cargo's target directory (default: $CARGO_TARGET_DIR); it
#                     must lie outside this checkout and outside --tools
#   --test ORACLE     also run the crate's tests, tests/oracle.rs against the
#                     bcachefs binary ORACLE (BC_FIXTURE_ORACLE)
#   --offline         cargo --offline (every crate already fetched)
#
# What it reads of DIR: fs/ and what it depends on, Cargo.lock, the
# [patch.crates-io] table of Cargo.toml and .cargo/config.toml (its [env]).
# What it writes: the link fixture/bcachefs-tools -> DIR, fixture/Cargo.lock
# (both ignored by git), TARGET/bc-fixture-patch.toml and the build in TARGET.
# The lock file starts as DIR/Cargo.lock; cargo then drops what bc-fixture does
# not use and adds bc-fixture itself, and the build is refused if any other
# package is not exactly as DIR/Cargo.lock has it. The build is --locked.
# One build at a time per checkout: the link and the lock file are shared.
set -euo pipefail
export LC_ALL=C

die() { echo "fixture/build.sh: $*" >&2; exit 2; }

HERE=$(cd -P "$(dirname "$0")" && pwd)
ROOT=$(dirname "$HERE")
TOOLS='' TARGET=${CARGO_TARGET_DIR:-} ORACLE='' OFFLINE=()
while [[ $# -gt 0 ]]; do
    case "$1" in
        --tools) [[ $# -ge 2 ]] || die "--tools needs a directory"; TOOLS=$2; shift 2 ;;
        --target-dir) [[ $# -ge 2 ]] || die "--target-dir needs a directory"; TARGET=$2; shift 2 ;;
        --test) [[ $# -ge 2 ]] || die "--test needs the oracle's path"; ORACLE=$2; shift 2 ;;
        --offline) OFFLINE=(--offline); shift ;;
        -h|--help) sed -n '3,24s/^# \{0,1\}//p' "$0"; exit 0 ;;
        *) die "unknown argument $1 (--help)" ;;
    esac
done
[[ -n "$TOOLS" ]] || die "give --tools DIR, a bcachefs-tools checkout"
[[ -f "$TOOLS/fs/Cargo.toml" && -f "$TOOLS/Cargo.toml" && -f "$TOOLS/Cargo.lock" ]] \
    || die "$TOOLS: no fs/Cargo.toml, Cargo.toml and Cargo.lock: not a bcachefs-tools checkout"
TOOLS=$(cd -P "$TOOLS" && pwd)
[[ -n "$TARGET" ]] || die "give --target-dir DIR or set CARGO_TARGET_DIR (e.g. under /var/tmp)"
mkdir -p "$TARGET"
TARGET=$(cd -P "$TARGET" && pwd)
for inside in "$ROOT" "$TOOLS"; do
    case "$TARGET/" in
        "$inside"/*) die "--target-dir $TARGET is inside $inside: give a directory elsewhere" ;;
    esac
done
if [[ -n "$ORACLE" ]]; then
    [[ -x "$ORACLE" && -f "$ORACLE" ]] || die "--test $ORACLE: not an executable file"
    ORACLE=$(cd -P "$(dirname "$ORACLE")" && pwd)/$(basename "$ORACLE")
fi

LINK="$HERE/bcachefs-tools"
if [[ -e "$LINK" || -L "$LINK" ]] && [[ ! -L "$LINK" ]]; then
    die "$LINK exists and is not a link: remove it"
fi
ln -sfn "$TOOLS" "$LINK"

# The tree's [patch.crates-io] table (one entry per line, as upstream writes it),
# relative paths made absolute: a patch applies only from the root manifest.
PATCH="$TARGET/bc-fixture-patch.toml"
awk -v tools="$TOOLS" '
    /^\[/ { inside = ($0 == "[patch.crates-io]"); if (inside) print; next }
    !inside || /^[[:space:]]*(#|$)/ { next }
    /^[A-Za-z0-9_-]+[[:space:]]*=[[:space:]]*\{.*\}[[:space:]]*$/ {
        line = $0
        if (match(line, /path[[:space:]]*=[[:space:]]*"[^"\/][^"]*"/)) {
            spec = substr(line, RSTART, RLENGTH)
            sub(/path[[:space:]]*=[[:space:]]*"/, "", spec)
            line = substr(line, 1, RSTART - 1) "path = \"" tools "/" spec substr(line, RSTART + RLENGTH)
        }
        print line
        next
    }
    { printf "fixture/build.sh: cannot read this [patch.crates-io] line of %s/Cargo.toml: %s\n", tools, $0 > "/dev/stderr"; bad = 1 }
    END { exit bad }
' "$TOOLS/Cargo.toml" > "$PATCH" || die "$TOOLS/Cargo.toml: [patch.crates-io] not understood"

export CARGO_TARGET_DIR="$TARGET"
# The tree's own cargo configuration (its [env]: RUSTC_BOOTSTRAP for fs/,
# errno/ and vstructs/ alone), which cargo finds only from inside the tree.
CARGO=(cargo)
if [[ -f "$TOOLS/.cargo/config.toml" ]]; then
    CARGO+=(--config "$TOOLS/.cargo/config.toml")
fi
CARGO+=(--config "$PATCH")
MANIFEST="$HERE/Cargo.toml"

# The lock: the tree's, trimmed to what bc-fixture uses, nothing new resolved.
cp "$TOOLS/Cargo.lock" "$HERE/Cargo.lock"
"${CARGO[@]}" metadata --quiet "${OFFLINE[@]}" --format-version 1 --manifest-path "$MANIFEST" > /dev/null
packages() {  # name version source of each [[package]] of lock file $1
    awk '/^\[\[package\]\]/ { if (n != "") print n, v, s; n = v = ""; s = "-"; p = 1; next }
         /^\[/ { if (n != "") print n, v, s; n = ""; p = 0; next }
         p && /^name = / { n = $3 } p && /^version = / { v = $3 } p && /^source = / { s = $3 }
         END { if (n != "") print n, v, s }' "$1" | sort -u
}
new=$(comm -23 <(packages "$HERE/Cargo.lock") <(packages "$TOOLS/Cargo.lock") | grep -v '^"bc-fixture" ' || true)
if [[ -n "$new" ]]; then
    echo "fixture/build.sh: these packages are not in $TOOLS/Cargo.lock as they are:" >&2
    echo "$new" >&2
    exit 1
fi

"${CARGO[@]}" build --quiet "${OFFLINE[@]}" --locked --release --manifest-path "$MANIFEST" >&2
if [[ -n "$ORACLE" ]]; then
    BC_FIXTURE_ORACLE="$ORACLE" "${CARGO[@]}" test --quiet "${OFFLINE[@]}" --locked --release \
        --manifest-path "$MANIFEST" >&2
fi
echo "$TARGET/release/bc-fixture"
