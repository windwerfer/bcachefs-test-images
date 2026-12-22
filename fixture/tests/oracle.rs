// SPDX-License-Identifier: GPL-2.0-only
//! bc-fixture against upstream's own tool: with BC_FIXTURE_ORACLE (or, as
//! winbcachefs names it, BCW_ORACLE) naming a `bcachefs` binary, format a small
//! image from a tree, apply three ops, and check that the oracle sees the
//! subvolumes and that its `fsck -n` passes. Without either it says so and
//! passes: nothing is claimed.
#![allow(clippy::unwrap_used, clippy::expect_used, clippy::panic)]

use std::path::{Path, PathBuf};
use std::process::Command;

fn oracle() -> Option<PathBuf> {
    std::env::var_os("BC_FIXTURE_ORACLE")
        .or_else(|| std::env::var_os("BCW_ORACLE"))
        .filter(|p| !p.is_empty())
        .map(PathBuf::from)
}

fn scratch_dir(test: &str) -> PathBuf {
    let d = std::env::temp_dir().join(format!("bc-fixture-oracle-{}-{test}", std::process::id()));
    let _ = std::fs::remove_dir_all(&d);
    std::fs::create_dir_all(d.join("tree/base")).unwrap();
    std::fs::create_dir_all(d.join("tree/.stage")).unwrap();
    std::fs::write(d.join("tree/base/a"), b"one\n").unwrap();
    std::fs::write(d.join("tree/.stage/a.v2"), b"two\n").unwrap();
    d
}

fn run(cmd: &mut Command) -> std::process::Output {
    let out = cmd.output().unwrap();
    assert!(
        out.status.success(),
        "{cmd:?}: {}",
        String::from_utf8_lossy(&out.stderr)
    );
    out
}

fn format(oracle: &Path, dir: &Path) -> PathBuf {
    let img = dir.join("f.img");
    std::fs::File::create(&img)
        .unwrap()
        .set_len(64 << 20)
        .unwrap();
    let source = format!("--source={}", dir.join("tree").display());
    run(Command::new(oracle)
        .args(["format", "-q", "--force", &source])
        .arg(&img));
    img
}

#[test]
fn three_ops_give_a_ro_snapshot_that_fsck_accepts() {
    let Some(oracle) = oracle() else {
        eprintln!("BC_FIXTURE_ORACLE (or BCW_ORACLE) not set: not run");
        return;
    };
    let dir = scratch_dir("three");
    let img = format(&oracle, &dir);
    let ops = dir.join("ops.txt");
    std::fs::write(
        &ops,
        "snapshot / /s1 ro\nrename /.stage/a.v2 /base/a\nsubvol /vol\n",
    )
    .unwrap();
    run(Command::new(env!("CARGO_BIN_EXE_bc-fixture"))
        .arg(&img)
        .arg(&ops));

    let keys = run(Command::new(&oracle)
        .args(["list", "-b", "subvolumes"])
        .arg(&img));
    let keys = String::from_utf8_lossy(&keys.stdout);
    assert_eq!(
        keys.lines()
            .filter(|l| l.contains("type subvolume"))
            .count(),
        3,
        "{keys}"
    );
    assert_eq!(keys.matches(" ro snapshot live").count(), 1, "{keys}");
    run(Command::new(&oracle).args(["fsck", "-n"]).arg(&img));
    std::fs::remove_dir_all(dir).unwrap();
}

#[test]
fn an_op_that_fails_exits_1() {
    let Some(oracle) = oracle() else {
        eprintln!("BC_FIXTURE_ORACLE (or BCW_ORACLE) not set: not run");
        return;
    };
    let dir = scratch_dir("fails");
    let img = format(&oracle, &dir);
    let ops = dir.join("ops.txt");
    std::fs::write(&ops, "snapshot /base /s ro\n").unwrap();
    let out = Command::new(env!("CARGO_BIN_EXE_bc-fixture"))
        .arg(&img)
        .arg(&ops)
        .output()
        .unwrap();
    assert_eq!(out.status.code(), Some(1));
    assert!(String::from_utf8_lossy(&out.stderr).contains("not a subvolume's root"));
    std::fs::remove_dir_all(dir).unwrap();
}

#[test]
fn a_device_is_refused_before_anything_is_opened() {
    let out = Command::new(env!("CARGO_BIN_EXE_bc-fixture"))
        .args(["/dev/null", "/dev/null"])
        .output()
        .unwrap();
    assert_eq!(out.status.code(), Some(2));
    assert!(String::from_utf8_lossy(&out.stderr).contains("refused"));
}

#[test]
fn damage_ops_break_the_image_as_named() {
    let Some(oracle) = oracle() else {
        eprintln!("BC_FIXTURE_ORACLE (or BCW_ORACLE) not set: not run");
        return;
    };
    let dir = scratch_dir("damage");
    let img = format(&oracle, &dir);
    let ops = dir.join("ops.txt");
    std::fs::write(&ops, "subvol /vol\nmkdir /vol/x\nsnapshot / /s1 ro\n").unwrap();
    run(Command::new(env!("CARGO_BIN_EXE_bc-fixture"))
        .arg(&img)
        .arg(&ops));
    std::fs::write(
        &ops,
        "dangling-subvol /base/ghost 999\nsubvol-loop /vol/x/back\ndrop-subvol /s1\n",
    )
    .unwrap();
    run(Command::new(env!("CARGO_BIN_EXE_bc-fixture"))
        .arg("--damage")
        .arg(&img)
        .arg(&ops));

    let keys = run(Command::new(&oracle)
        .args(["list", "-b", "subvolumes"])
        .arg(&img));
    let keys = String::from_utf8_lossy(&keys.stdout);
    assert_eq!(
        keys.lines()
            .filter(|l| l.contains("type subvolume"))
            .count(),
        2,
        "{keys}"
    );
    let fsck = Command::new(&oracle)
        .args(["fsck", "-n"])
        .arg(&img)
        .output()
        .unwrap();
    assert!(!fsck.status.success(), "fsck -n accepted a damaged image");
    std::fs::remove_dir_all(dir).unwrap();
}

#[test]
fn a_dangling_dirent_names_an_inode_that_does_not_exist() {
    let Some(oracle) = oracle() else {
        eprintln!("BC_FIXTURE_ORACLE (or BCW_ORACLE) not set: not run");
        return;
    };
    let dir = scratch_dir("dirent");
    let img = format(&oracle, &dir);
    let ops = dir.join("ops.txt");
    let list = |btree: &str| {
        let out = run(Command::new(&oracle).args(["list", "-b", btree]).arg(&img));
        String::from_utf8_lossy(&out.stdout).into_owned()
    };
    let damage = || {
        Command::new(env!("CARGO_BIN_EXE_bc-fixture"))
            .arg("--damage")
            .args([&img, &ops])
            .output()
            .unwrap()
    };
    std::fs::write(&ops, "dangling-dirent /base/ghost 999999\n").unwrap();
    let out = damage();
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );

    let dirents = list("dirents");
    let ghosts: Vec<_> = dirents
        .lines()
        .filter(|l| l.contains(": ghost -> 999999 type reg"))
        .collect();
    assert_eq!(ghosts.len(), 1, "{dirents}");
    // the healthy entry beside it is still there, and nothing made the inode
    let a = dirents
        .lines()
        .find(|l| l.contains(": a -> "))
        .unwrap_or_else(|| panic!("{dirents}"));
    assert!(!list("inodes").contains(":999999:"));
    let fsck = Command::new(&oracle)
        .args(["fsck", "-n"])
        .arg(&img)
        .output()
        .unwrap();
    assert!(!fsck.status.success(), "fsck -n accepted a damaged image");

    // an inode that exists is refused: the dirent would not dangle
    let inum = a
        .split_once(": a -> ")
        .and_then(|(_, rest)| rest.split(' ').next())
        .unwrap();
    std::fs::write(&ops, format!("dangling-dirent /base/other {inum}\n")).unwrap();
    let out = damage();
    assert_eq!(out.status.code(), Some(1));
    assert!(String::from_utf8_lossy(&out.stderr).contains("exists: not a dangling dirent"));
    std::fs::remove_dir_all(dir).unwrap();
}
