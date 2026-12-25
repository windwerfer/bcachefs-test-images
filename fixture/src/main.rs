// SPDX-License-Identifier: GPL-2.0-only
//! bc-fixture: builds test images with subvolumes and snapshots. It opens one
//! bcachefs image file read-write and applies an ops file (ops.rs) to its
//! namespace: subvolumes, snapshots, directories, empty files, pipes, sockets,
//! device nodes, hard links, renames and unlinks, through fs/'s own
//! transactions. It writes no file data. Linux only, regular image files only;
//! never a device. With `--damage` it also takes the ops that break an image on
//! purpose, for the hostile rows; with `--crash` it does not shut the filesystem
//! down after them.

mod ops;

#[cfg(unix)]
mod apply;

use std::path::Path;
use std::process::ExitCode;

const USAGE: &str = "usage: bc-fixture [--damage] [--crash] IMAGE OPS\n\
    applies the ops file OPS to the bcachefs image file IMAGE (a regular file, never a device);\n\
    --damage also takes the ops that damage it (dangling-subvol, dangling-dirent,\n\
    subvol-loop, drop-subvol, wrong-entry, entry-type, drop-entry, drop-data, inode-size,\n\
    cut-off); --crash leaves the image as a power cut after the last op would, all of them\n\
    in its journal";

/// Exit codes: 0 done, 1 an op or the open failed, 2 usage or a refused image.
const FAILED: u8 = 1;
const USAGE_EXIT: u8 = 2;

/// Where no image file may live, even behind a symlink.
const DEVICE_TREES: [&str; 4] = ["/dev/", "/host-dev/", "/proc/", "/sys/"];

/// @image, if it may be written: an existing regular file, outside the
/// device trees, once every symlink is followed.
pub fn check_image(image: &Path) -> Result<std::path::PathBuf, String> {
    let shown = image.display();
    for p in [
        image.to_path_buf(),
        std::fs::canonicalize(image).unwrap_or_default(),
    ] {
        if DEVICE_TREES.iter().any(|d| p.starts_with(d)) {
            return Err(format!("{shown}: refused, a path under a device tree"));
        }
    }
    let meta = std::fs::metadata(image).map_err(|e| format!("{shown}: {e}"))?;
    if !meta.is_file() {
        return Err(format!("{shown}: refused, not a regular file"));
    }
    std::fs::canonicalize(image).map_err(|e| format!("{shown}: {e}"))
}

/// Whether @args begin with the option @name, and what is after it.
fn option<'a>(args: &'a [std::ffi::OsString], name: &str) -> (bool, &'a [std::ffi::OsString]) {
    match args.split_first() {
        Some((first, rest)) if first == name => (true, rest),
        _ => (false, args),
    }
}

fn run(args: &[std::ffi::OsString]) -> Result<(), (u8, String)> {
    let (damage, args) = option(args, "--damage");
    let (crash, args) = option(args, "--crash");
    let [image, ops_file] = args else {
        return Err((USAGE_EXIT, USAGE.into()));
    };
    let image = check_image(Path::new(image)).map_err(|e| (USAGE_EXIT, e))?;
    let ops_path = Path::new(ops_file);
    let text = std::fs::read_to_string(ops_path)
        .map_err(|e| (USAGE_EXIT, format!("{}: {e}", ops_path.display())))?;
    let ops = ops::parse(&text, damage)
        .map_err(|e| (USAGE_EXIT, format!("{}: {e}", ops_path.display())))?;
    apply_all(&image, &ops, crash)
}

#[cfg(unix)]
fn apply_all(image: &Path, ops: &[ops::Op], crash: bool) -> Result<(), (u8, String)> {
    let res = apply::apply_all(image, ops, crash).map_err(|e| (FAILED, e));
    if crash && res.is_ok() {
        // before any thread of the filesystem can write more
        std::process::exit(0);
    }
    apply::settle();
    res
}

#[cfg(not(unix))]
fn apply_all(_image: &Path, _ops: &[ops::Op], _crash: bool) -> Result<(), (u8, String)> {
    Err((USAGE_EXIT, "bc-fixture runs on Linux only".into()))
}

fn main() -> ExitCode {
    let args: Vec<std::ffi::OsString> = std::env::args_os().skip(1).collect();
    match run(&args) {
        Ok(()) => ExitCode::SUCCESS,
        Err((code, msg)) => {
            eprintln!("bc-fixture: {msg}");
            ExitCode::from(code)
        }
    }
}

#[cfg(test)]
mod tests {
    #![allow(clippy::unwrap_used)]
    use super::*;

    fn scratch(name: &str) -> std::path::PathBuf {
        let p = std::env::temp_dir().join(format!("bc-fixture-{}-{name}", std::process::id()));
        std::fs::write(&p, b"").unwrap();
        p
    }

    #[test]
    fn a_regular_file_is_taken() {
        let f = scratch("ok.img");
        assert_eq!(check_image(&f).unwrap(), std::fs::canonicalize(&f).unwrap());
        std::fs::remove_file(f).unwrap();
    }

    #[test]
    fn devices_directories_and_missing_files_are_refused() {
        for p in [
            "/dev/null",
            "/dev/sda",
            "/host-dev/sda",
            "/proc/self/mem",
            "/sys/x",
        ] {
            assert!(
                check_image(Path::new(p))
                    .unwrap_err()
                    .contains("device tree"),
                "{p}"
            );
        }
        let dir = std::env::temp_dir();
        assert!(
            check_image(&dir)
                .unwrap_err()
                .contains("not a regular file")
        );
        let gone = dir.join("bc-fixture-surely-not-there.img");
        assert!(check_image(&gone).is_err());
    }

    #[cfg(unix)]
    #[test]
    fn a_symlink_to_a_device_is_refused() {
        let link = std::env::temp_dir().join(format!("bc-fixture-{}-link", std::process::id()));
        std::os::unix::fs::symlink("/dev/null", &link).unwrap();
        assert!(check_image(&link).unwrap_err().contains("device tree"));
        std::fs::remove_file(link).unwrap();
    }

    #[test]
    fn bad_arguments_are_usage_errors() {
        assert_eq!(run(&[]).unwrap_err().0, USAGE_EXIT);
        let f = scratch("args.img");
        let missing_ops = [f.clone().into_os_string(), "/surely/not/there.ops".into()];
        assert_eq!(run(&missing_ops).unwrap_err().0, USAGE_EXIT);
        let ops = scratch("bad.ops");
        std::fs::write(&ops, "frob /a\n").unwrap();
        let bad_ops = [f.clone().into_os_string(), ops.clone().into_os_string()];
        assert!(run(&bad_ops).unwrap_err().1.contains("line 1"));
        std::fs::write(&ops, "drop-subvol /a\n").unwrap();
        let e = run(&bad_ops).unwrap_err();
        assert_eq!(e.0, USAGE_EXIT);
        assert!(e.1.contains("only with --damage"), "{}", e.1);
        for options in [&["--damage"][..], &["--crash"], &["--damage", "--crash"]] {
            let mut short: Vec<std::ffi::OsString> = options.iter().map(Into::into).collect();
            short.push(f.clone().into_os_string());
            assert_eq!(run(&short).unwrap_err().0, USAGE_EXIT, "{options:?}");
        }
        std::fs::remove_file(f).unwrap();
        std::fs::remove_file(ops).unwrap();
    }
}
