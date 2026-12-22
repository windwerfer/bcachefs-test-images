// SPDX-License-Identifier: GPL-2.0-only
//! The ops applied to an image through fs/: each one its own transaction,
//! as upstream's src/wrappers/fs.rs and src/commands/fusemount.rs make them.
//! The damage ops write the keys a bug or a bad disk might leave: a dirent to
//! no inode, a subvolume dirent to nothing or back at the root, a subvolume
//! key gone.

use std::ffi::CString;
use std::path::Path;
use std::sync::Once;

use bcachefs_kernel::btree::bkey::pos;
use bcachefs_kernel::btree::iter::{BtreeIter, BtreeIterFlags, CommitFlags, UpdateTriggerFlags};
use bcachefs_kernel::c;
use bcachefs_kernel::errcode::BchError;
use bcachefs_kernel::format::Btree;
use bcachefs_kernel::fs::{Fs, OpenFs};
use bcachefs_kernel::opts::OptsGiven;
use bcachefs_kernel::os::rcu::GraceDomain;
use bcachefs_kernel::posix::dev::dev_t;
use bcachefs_kernel::posix::dirent::{self, DirentTarget, RenameMode};
use bcachefs_kernel::posix::dirent_format::DType;
use bcachefs_kernel::posix::inode::{self, InodeUnpacked, Owner};
use bcachefs_kernel::posix::inode_format::InodeFlags;
use bcachefs_kernel::posix::inode_opts::InodeOptChange;
use bcachefs_kernel::posix::mode::{S_IFDIR, S_IFREG, umode_t};
use bcachefs_kernel::posix::namei::{self, CreateFlags};
use bcachefs_kernel::posix::str_hash;
use bcachefs_kernel::snapshots::format::{BCACHEFS_ROOT_SUBVOL, Subvolume};
use bcachefs_kernel::snapshots::subvolume::{self, SubvolInum};
use bcachefs_kernel::util::errno::Errno;
use bcachefs_kernel::util::os_str::{OsStr, OsStrExt};

use crate::ops::{ImgPath, Op};

static INIT: Once = Once::new();

/// Before the process leaves: the frees the Fs drop deferred, then the RCU
/// callbacks those queued (as winbcachefs's crates/bcw engine::settle()).
pub fn settle() {
    if INIT.is_completed() {
        bcachefs_kernel::util::maybe_rcu_alloc::barrier();
        GraceDomain::RCU.barrier();
    }
}

fn open(image: &Path) -> Result<OpenFs, String> {
    INIT.call_once(bcachefs_kernel::os::shrinker::linux_shrinkers_init);
    let dev = CString::new(image.as_os_str().as_encoded_bytes())
        .map_err(|_| "an image path with a NUL byte".to_string())?;
    let mut opts = OptsGiven::default();
    OpenFs::open([dev.as_c_str()].into_iter(), &mut opts, None)
        .map_err(|e| format!("{}: not opened: {e}", image.display()))
}

/// Every op in @ops applied to @image, in order; the first failure ends it.
pub fn apply_all(image: &Path, ops: &[Op]) -> Result<(), String> {
    let fs = open(image)?;
    for (i, op) in ops.iter().enumerate() {
        apply(&fs, op).map_err(|e| format!("op {} ({op:?}): {e}", i + 1))?;
    }
    drop(fs);
    Ok(())
}

fn err(what: &str, e: &BchError) -> String {
    format!("{what}: {e}")
}

/// @path's inode, from the root: the subvolume it is reached in, and itself.
fn resolve(fs: &Fs, path: &ImgPath) -> Result<(SubvolInum, InodeUnpacked), String> {
    let mut at = SubvolInum::ROOT;
    let mut at_u = inode::find_by_inum(fs, at).map_err(|e| err("/", &e))?;
    for (depth, name) in path.0.iter().enumerate() {
        let here = || ImgPath(path.0.get(..=depth).unwrap_or_default().to_vec());
        match lookup(fs, at, &at_u, name)? {
            Some(next) => at = next,
            None => return Err(format!("{}: no such file or directory", here())),
        }
        at_u = inode::find_by_inum(fs, at).map_err(|e| err(&here().to_string(), &e))?;
    }
    Ok((at, at_u))
}

/// @name in directory @dir, if it is there.
fn lookup(
    fs: &Fs,
    dir: SubvolInum,
    dir_u: &InodeUnpacked,
    name: &[u8],
) -> Result<Option<SubvolInum>, String> {
    if !dir_u.bi_mode.is_dir() {
        return Err(format!("{}: not a directory", name.escape_ascii()));
    }
    let hash = str_hash::hash_info_init(fs, dir_u).map_err(|e| err("a directory's hash", &e))?;
    match dirent::lookup(fs, dir, &hash, OsStr::from_bytes(name)) {
        Ok(i) => Ok(Some(i)),
        Err(e) if e.matches(Errno::ENOENT) => Ok(None),
        Err(e) => Err(err("a lookup", &e)),
    }
}

/// @path's directory, and its name there.
fn parent(fs: &Fs, path: &ImgPath) -> Result<(SubvolInum, InodeUnpacked, Vec<u8>), String> {
    let (dir_path, name) = path.split_last().ok_or("`/` has no parent")?;
    let (dir, dir_u) = resolve(fs, &dir_path)?;
    if !dir_u.bi_mode.is_dir() {
        return Err(format!("{dir_path}: not a directory"));
    }
    Ok((dir, dir_u, name.to_vec()))
}

/// @path made: an inode of @mode, or with SNAPSHOT a snapshot of @src.
fn create(
    fs: &Fs,
    path: &ImgPath,
    mode: umode_t,
    src: SubvolInum,
    flags: CreateFlags,
) -> Result<SubvolInum, String> {
    let (dir, mut dir_u, name) = parent(fs, path)?;
    let mut new_inode = InodeUnpacked::default();
    let mut new_subvol = Subvolume::default();
    inode::init_early(fs, &mut new_inode);
    fs.trans_commit_do(None, CommitFlags::empty(), |t| {
        namei::create_trans(
            t,
            dir,
            &mut dir_u,
            &mut new_inode,
            &mut new_subvol,
            Some(OsStr::from_bytes(&name)),
            Owner::ROOT,
            mode,
            dev_t::NONE,
            None,
            None,
            src,
            flags,
        )
    })
    .map_err(|e| err(&path.to_string(), &e))?;
    let subvol = if new_inode.bi_subvol != 0 {
        new_inode.bi_subvol
    } else {
        dir.subvol
    };
    Ok(SubvolInum {
        subvol,
        inum: new_inode.bi_inum,
    })
}

/// @inum's atime, mtime and ctime set to @mtime_ns.
fn set_times(fs: &Fs, inum: SubvolInum, mtime_ns: i64) -> Result<(), String> {
    // 0..1e9 fits any isize
    let nsec = isize::try_from(mtime_ns.rem_euclid(1_000_000_000)).map_err(|e| e.to_string())?;
    let ts = c::timespec64 {
        tv_sec: mtime_ns.div_euclid(1_000_000_000),
        tv_nsec: nsec,
    };
    // fs time is signed; the inode keeps its bits
    let t = fs.timespec_to_time(ts).cast_unsigned();
    fs.trans_commit_do(None, CommitFlags::NO_ENOSPC, |tr| {
        let mut iter = BtreeIter::uninit(tr.trans());
        let mut bi = inode::peek(tr, &mut iter, inum, BtreeIterFlags::INTENT)?;
        bi.bi_atime = t;
        bi.bi_mtime = t;
        bi.bi_ctime = t;
        inode::write(tr, &mut iter, &mut bi)
    })
    .map_err(|e| err("setting times", &e))
}

/// @inode, as an unlink or an overwriting rename left it in @subvol, deleted
/// if that was its last name.
fn rm_if_unlinked(fs: &Fs, subvol: u32, inode: &InodeUnpacked) -> Result<(), String> {
    if !inode.flag(InodeFlags::unlinked) {
        return Ok(());
    }
    inode::rm(
        fs,
        SubvolInum {
            subvol,
            inum: inode.bi_inum,
        },
    )
    .map_err(|e| err("deleting an unlinked inode", &e))
}

fn unlink(fs: &Fs, path: &ImgPath) -> Result<(), String> {
    let (dir, mut dir_u, name) = parent(fs, path)?;
    let target = lookup(fs, dir, &dir_u, &name)?
        .ok_or_else(|| format!("{path}: no such file or directory"))?;
    if target.subvol != dir.subvol {
        return Err(format!("{path}: a subvolume; deleting one is not an op"));
    }
    let mut inode_u = InodeUnpacked::default();
    fs.trans_commit_do(None, CommitFlags::NO_ENOSPC, |t| {
        namei::unlink_trans(
            t,
            dir,
            &mut dir_u,
            SubvolInum::default(),
            &mut inode_u,
            OsStr::from_bytes(&name),
            false,
        )
    })
    .map_err(|e| err(&path.to_string(), &e))?;
    rm_if_unlinked(fs, dir.subvol, &inode_u)
}

fn rename(fs: &Fs, from: &ImgPath, to: &ImgPath) -> Result<(), String> {
    let (src_dir, _, src_name) = parent(fs, from)?;
    let (dst_dir, dst_dir_u, dst_name) = parent(fs, to)?;
    if src_dir.subvol != dst_dir.subvol {
        return Err(format!("{from} -> {to}: across subvolumes"));
    }
    let mode = match lookup(fs, dst_dir, &dst_dir_u, &dst_name)? {
        Some(_) => RenameMode::BCH_RENAME_OVERWRITE,
        None => RenameMode::BCH_RENAME,
    };
    let (mut src_dir_u, mut dst_dir_u, mut src_inode_u, mut dst_inode_u) = Default::default();
    let (mut src_opt_change, mut dst_opt_change) = <(InodeOptChange, InodeOptChange)>::default();
    fs.trans_commit_do(None, CommitFlags::empty(), |t| {
        namei::rename_trans(
            t,
            src_dir,
            &mut src_dir_u,
            dst_dir,
            &mut dst_dir_u,
            &mut src_inode_u,
            &mut dst_inode_u,
            OsStr::from_bytes(&src_name),
            OsStr::from_bytes(&dst_name),
            mode,
            &mut src_opt_change,
            &mut dst_opt_change,
        )
    })
    .map_err(|e| err(&format!("{from} -> {to}"), &e))?;
    // What the rename left to do, after its commit
    let trans = bcachefs_kernel::btree_trans!(fs);
    src_opt_change
        .finish(&trans)
        .map_err(|e| err("finishing a rename", &e))?;
    dst_opt_change
        .finish(&trans)
        .map_err(|e| err("finishing a rename", &e))?;
    drop(trans);
    if mode == RenameMode::BCH_RENAME_OVERWRITE {
        rm_if_unlinked(fs, dst_dir.subvol, &dst_inode_u)?;
    }
    Ok(())
}

/// Whether subvolume @id has a key.
fn subvol_exists(fs: &Fs, id: u32) -> Result<bool, String> {
    let trans = bcachefs_kernel::btree_trans!(fs);
    trans
        .lockrestart_do(|t| {
            let mut iter = BtreeIter::new(
                t,
                Btree::subvolumes,
                pos(0, id.into()),
                BtreeIterFlags::empty(),
            );
            Ok(iter.peek_slot(t)?.and_then(subvolume::val).is_some())
        })
        .map_err(|e| err(&format!("subvolume {id}"), &e))
}

/// Whether any snapshot has an inode @inum.
fn inode_exists(fs: &Fs, inum: u64) -> Result<bool, String> {
    let trans = bcachefs_kernel::btree_trans!(fs);
    match trans.lockrestart_do(|t| inode::find_any_snapshot(t, inum)) {
        Ok(_) => Ok(true),
        Err(e) if e.matches(Errno::ENOENT) => Ok(false),
        Err(e) => Err(err(&format!("inode {inum}"), &e)),
    }
}

/// A dirent at @path, a new name, to @target; nothing else changed, as a
/// damaged image would have it.
fn bare_dirent(
    fs: &Fs,
    path: &ImgPath,
    target: impl Fn(SubvolInum) -> DirentTarget,
) -> Result<(), String> {
    let (dir, dir_u, name) = parent(fs, path)?;
    fs.trans_commit_do(None, CommitFlags::empty(), |t| {
        let mut offset = 0;
        dirent::create(
            t,
            dir,
            &dir_u,
            OsStr::from_bytes(&name),
            target(dir),
            &mut offset,
            str_hash::SetFlags::MUST_CREATE,
            UpdateTriggerFlags::empty(),
        )
    })
    .map_err(|e| err(&path.to_string(), &e))
}

/// A subvolume dirent at @path to subvolume @child.
fn subvol_dirent(fs: &Fs, path: &ImgPath, child: u32) -> Result<(), String> {
    bare_dirent(fs, path, |dir| DirentTarget::Subvol {
        child,
        parent: dir.subvol,
    })
}

/// A regular file's dirent at @path to inode @inum, which must not exist.
fn dangling_dirent(fs: &Fs, path: &ImgPath, inum: u64) -> Result<(), String> {
    if inode_exists(fs, inum)? {
        return Err(format!("inode {inum} exists: not a dangling dirent"));
    }
    bare_dirent(fs, path, |_| DirentTarget::Inode {
        inum,
        d_type: DType::reg,
    })
}

fn dangling_subvol(fs: &Fs, path: &ImgPath, id: u32) -> Result<(), String> {
    if subvol_exists(fs, id)? {
        return Err(format!("subvolume {id} exists: not a dangling dirent"));
    }
    subvol_dirent(fs, path, id)
}

fn subvol_loop(fs: &Fs, path: &ImgPath) -> Result<(), String> {
    let (dir, ..) = parent(fs, path)?;
    if dir.subvol == BCACHEFS_ROOT_SUBVOL {
        return Err(format!("{path}: in the first subvolume, so not a loop"));
    }
    subvol_dirent(fs, path, BCACHEFS_ROOT_SUBVOL)
}

/// The subvolume key of the subvolume whose root @path is, deleted.
fn drop_subvol(fs: &Fs, path: &ImgPath) -> Result<(), String> {
    let (root, root_u) = resolve(fs, path)?;
    if root_u.bi_subvol != root.subvol || root.subvol == BCACHEFS_ROOT_SUBVOL {
        return Err(format!("{path}: not the root of a subvolume but the first"));
    }
    fs.trans_commit_do(None, CommitFlags::empty(), |t| {
        t.delete(
            Btree::subvolumes,
            pos(0, root.subvol.into()),
            UpdateTriggerFlags::empty(),
        )
    })
    .map_err(|e| err(&format!("{path}: deleting subvolume {}", root.subvol), &e))
}

fn apply(fs: &Fs, op: &Op) -> Result<(), String> {
    let dir_mode = umode_t(S_IFDIR.0 | 0o755);
    let none = SubvolInum::default();
    match op {
        Op::Subvol(p) => create(fs, p, dir_mode, none, CreateFlags::SUBVOL).map(drop),
        Op::Mkdir(p) => create(fs, p, dir_mode, none, CreateFlags::empty()).map(drop),
        Op::Touch {
            path,
            mode,
            mtime_ns,
        } => {
            let inum = create(
                fs,
                path,
                umode_t(S_IFREG.0 | mode),
                none,
                CreateFlags::empty(),
            )?;
            set_times(fs, inum, *mtime_ns)
        }
        Op::Snapshot { src, dst, ro } => {
            let (root, root_u) = resolve(fs, src)?;
            if root_u.bi_subvol != root.subvol {
                return Err(format!("{src}: not a subvolume's root"));
            }
            let mut flags = CreateFlags::SUBVOL | CreateFlags::SNAPSHOT;
            if *ro {
                flags |= CreateFlags::SNAPSHOT_RO;
            }
            create(
                fs,
                dst,
                dir_mode,
                SubvolInum {
                    subvol: root.subvol,
                    inum: 0,
                },
                flags,
            )
            .map(drop)
        }
        Op::Rename { from, to } => rename(fs, from, to),
        Op::Unlink(p) => unlink(fs, p),
        Op::DanglingSubvol { path, id } => dangling_subvol(fs, path, *id),
        Op::DanglingDirent { path, inum } => dangling_dirent(fs, path, *inum),
        Op::SubvolLoop(p) => subvol_loop(fs, p),
        Op::DropSubvol(p) => drop_subvol(fs, p),
    }
}
