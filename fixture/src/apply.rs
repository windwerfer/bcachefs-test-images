// SPDX-License-Identifier: GPL-2.0-only
//! The ops applied to an image through fs/: each one its own transaction,
//! as upstream's src/wrappers/fs.rs and src/commands/fusemount.rs make them.
//! The damage ops write the keys a bug or a bad disk might leave: a dirent to
//! no inode, to another's or of another type, a subvolume dirent to nothing or
//! back at the root, a subvolume key gone, data gone, a size that is wrong, a
//! change of a file's length that was begun.

use std::ffi::CString;
use std::path::Path;
use std::sync::Once;
use std::time::Duration;

use bcachefs_kernel::btree::bkey::prelude::*;
use bcachefs_kernel::btree::bkey::{BkeyI, pos};
use bcachefs_kernel::btree::iter::{BtreeIter, BtreeIterFlags, CommitFlags, UpdateTriggerFlags};
use bcachefs_kernel::c;
use bcachefs_kernel::data::io_misc;
use bcachefs_kernel::errcode::BchError;
use bcachefs_kernel::format::Btree;
use bcachefs_kernel::fs::{Fs, OpenFs};
use bcachefs_kernel::opts::OptsGiven;
use bcachefs_kernel::os::rcu::GraceDomain;
use bcachefs_kernel::posix::dev::dev_t;
use bcachefs_kernel::posix::dirent::{self, DirentTarget, Dirents, RenameMode};
use bcachefs_kernel::posix::dirent_format::DType;
use bcachefs_kernel::posix::inode::{self, InodeUnpacked, Owner};
use bcachefs_kernel::posix::inode_format::InodeFlags;
use bcachefs_kernel::posix::inode_opts::InodeOptChange;
use bcachefs_kernel::posix::logged_ops;
use bcachefs_kernel::posix::logged_ops_format::{
    LoggedOpFinsert, LoggedOpFinsertState, LoggedOpTruncate,
};
use bcachefs_kernel::posix::mode::{
    S_IFBLK, S_IFCHR, S_IFDIR, S_IFIFO, S_IFREG, S_IFSOCK, umode_t,
};
use bcachefs_kernel::posix::namei::{self, CreateFlags};
use bcachefs_kernel::posix::str_hash;
use bcachefs_kernel::snapshots::format::{BCACHEFS_ROOT_SUBVOL, Subvolume, SubvolumeState};
use bcachefs_kernel::snapshots::subvolume::{self, SubvolInum};
use bcachefs_kernel::util::errno::Errno;
use bcachefs_kernel::util::os_str::{OsStr, OsStrExt};

use crate::ops::{CutOff, EntryType, ImgPath, Node, Op};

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
/// With @crash the filesystem is not shut down after them, but what they did is
/// in its journal, on disk: the caller must end the process at once.
pub fn apply_all(image: &Path, ops: &[Op], crash: bool) -> Result<(), String> {
    let fs = open(image)?;
    for (i, op) in ops.iter().enumerate() {
        apply(&fs, op).map_err(|e| format!("op {} ({op:?}): {e}", i + 1))?;
    }
    if crash {
        fs.journal_flush().map_err(|e| err("the journal", &e))?;
        std::mem::forget(fs);
        return Ok(());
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

/// @path made: an inode of @mode, for a device of number @rdev, or with SNAPSHOT
/// a snapshot of @src.
fn create(
    fs: &Fs,
    path: &ImgPath,
    mode: umode_t,
    rdev: dev_t,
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
            rdev,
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
        return Err(format!("{path}: a subvolume; delete-subvol deletes one"));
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

/// The file @src given the name @dst too, which its inode then remembers.
fn link(fs: &Fs, src: &ImgPath, dst: &ImgPath) -> Result<(), String> {
    let (inum, src_u) = resolve(fs, src)?;
    if src_u.bi_mode.is_dir() {
        return Err(format!("{src}: a directory has one name"));
    }
    let (dir, mut dir_u, name) = parent(fs, dst)?;
    let mut inode_u = InodeUnpacked::default();
    fs.trans_commit_do(None, CommitFlags::empty(), |t| {
        namei::link_trans(
            t,
            dir,
            &mut dir_u,
            inum,
            &mut inode_u,
            OsStr::from_bytes(&name),
        )
    })
    .map_err(|e| err(&format!("{src} -> {dst}"), &e))
}

fn mknod(fs: &Fs, path: &ImgPath, node: Node, mode: u16, mtime_ns: i64) -> Result<(), String> {
    let (kind, rdev) = match node {
        Node::Fifo => (S_IFIFO, dev_t::NONE),
        Node::Socket => (S_IFSOCK, dev_t::NONE),
        Node::Char(major, minor) => (S_IFCHR, dev_t::new(major, minor)),
        Node::Block(major, minor) => (S_IFBLK, dev_t::new(major, minor)),
    };
    let none = SubvolInum::default();
    let mode = umode_t(kind.0 | mode);
    let inum = create(fs, path, mode, rdev, none, CreateFlags::empty())?;
    set_times(fs, inum, mtime_ns)
}

/// What the key of subvolume @id says of its state; None without a key.
fn subvol_state(fs: &Fs, id: u32) -> Result<Option<SubvolumeState>, String> {
    let trans = bcachefs_kernel::btree_trans!(fs);
    trans
        .lockrestart_do(|t| {
            let mut iter = BtreeIter::new(
                t,
                Btree::subvolumes,
                pos(0, id.into()),
                BtreeIterFlags::empty(),
            );
            let v = iter.peek_slot(t)?.and_then(subvolume::val);
            Ok(v.map(|v| v.state_compat()))
        })
        .map_err(|e| err(&format!("subvolume {id}"), &e))
}

/// The root of the subvolume, not the first, that @path is.
fn subvol_root(fs: &Fs, path: &ImgPath) -> Result<SubvolInum, String> {
    let (root, root_u) = resolve(fs, path)?;
    if root_u.bi_subvol != root.subvol || root.subvol == BCACHEFS_ROOT_SUBVOL {
        return Err(format!("{path}: not the root of a subvolume but the first"));
    }
    Ok(root)
}

/// How long the engine may take to delete a subvolume, in steps of POLL.
const POLLS: u32 = 3000;
const POLL: Duration = Duration::from_millis(10);

/// The subvolume @path deleted. The unlink leaves that to a worker, which is
/// waited for: a shutdown before it is done would leave the state open.
fn delete_subvol(fs: &Fs, path: &ImgPath) -> Result<(), String> {
    let root = subvol_root(fs, path)?;
    let (dir, mut dir_u, name) = parent(fs, path)?;
    let mut inode_u = InodeUnpacked::default();
    fs.trans_commit_do(None, CommitFlags::NO_ENOSPC, |t| {
        namei::unlink_trans(
            t,
            dir,
            &mut dir_u,
            SubvolInum::default(),
            &mut inode_u,
            OsStr::from_bytes(&name),
            true,
        )
    })
    .map_err(|e| err(&path.to_string(), &e))?;
    for _ in 0..POLLS {
        if subvol_state(fs, root.subvol)?.is_none_or(|s| s == SubvolumeState::deleted) {
            return Ok(());
        }
        std::thread::sleep(POLL);
    }
    Err(format!("{path}: unlinked, but still not deleted"))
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
    if subvol_state(fs, id)?.is_some() {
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
    let root = subvol_root(fs, path)?;
    fs.trans_commit_do(None, CommitFlags::empty(), |t| {
        t.delete(
            Btree::subvolumes,
            pos(0, root.subvol.into()),
            UpdateTriggerFlags::empty(),
        )
    })
    .map_err(|e| err(&format!("{path}: deleting subvolume {}", root.subvol), &e))
}

/// A new dirent at @path to the inode or the subvolume that @target is. The
/// inode is left as it is: it names another place as its own.
fn wrong_entry(fs: &Fs, path: &ImgPath, target: &ImgPath) -> Result<(), String> {
    let (to, to_u) = resolve(fs, target)?;
    if to_u.bi_subvol != 0 {
        return subvol_dirent(fs, path, to_u.bi_subvol);
    }
    let (dir, ..) = parent(fs, path)?;
    if dir.subvol != to.subvol {
        return Err(format!("{path}: in another subvolume than {target}"));
    }
    bare_dirent(fs, path, |_| DirentTarget::Inode {
        inum: to.inum,
        d_type: to_u.d_type(),
    })
}

/// The dirent at @path, to an inode and not to a subvolume: its directory, that
/// one's inode, its name there and the inode's number.
fn inode_entry(
    fs: &Fs,
    path: &ImgPath,
) -> Result<(SubvolInum, InodeUnpacked, Vec<u8>, u64), String> {
    let (dir, dir_u, name) = parent(fs, path)?;
    let to = lookup(fs, dir, &dir_u, &name)?
        .ok_or_else(|| format!("{path}: no such file or directory"))?;
    if to.subvol != dir.subvol {
        return Err(format!("{path}: a subvolume"));
    }
    Ok((dir, dir_u, name, to.inum))
}

/// The dirent at @path made to say that it leads to a @to.
fn entry_type(fs: &Fs, path: &ImgPath, to: EntryType) -> Result<(), String> {
    let (dir, dir_u, name, inum) = inode_entry(fs, path)?;
    let d_type = match to {
        EntryType::File => DType::reg,
        EntryType::Dir => DType::dir,
        EntryType::Symlink => DType::lnk,
    };
    let is = inode::find_by_inum(fs, SubvolInum { inum, ..dir }).map_err(|e| err("inode", &e))?;
    if is.d_type() == d_type {
        return Err(format!("{path}: it is one, so this is no damage"));
    }
    let hash = str_hash::hash_info_init(fs, &dir_u).map_err(|e| err("a directory's hash", &e))?;
    fs.trans_commit_do(None, CommitFlags::empty(), |t| {
        let mut iter = BtreeIter::uninit(t.trans());
        let mut entry = {
            let name = OsStr::from_bytes(&name);
            let flags = BtreeIterFlags::INTENT;
            t.bkey_reassemble(dirent::lookup_key(t, &mut iter, dir, &hash, name, flags)?)?
        };
        entry
            .v_mut()
            .set_target(DirentTarget::Inode { inum, d_type });
        t.update(&iter, entry, UpdateTriggerFlags::empty())
    })
    .map_err(|e| err(&path.to_string(), &e))
}

/// The dirent at @path deleted; its inode still counts it, and remembers it if
/// it did.
fn drop_entry(fs: &Fs, path: &ImgPath) -> Result<(), String> {
    let (dir, dir_u, name, _) = inode_entry(fs, path)?;
    let hash = str_hash::hash_info_init(fs, &dir_u).map_err(|e| err("a directory's hash", &e))?;
    fs.trans_commit_do(None, CommitFlags::empty(), |t| {
        str_hash::delete::<Dirents>(t, &hash, dir, OsStr::from_bytes(&name))
    })
    .map_err(|e| err(&path.to_string(), &e))
}

/// The inode of the file or symlink @path, and what it says.
fn with_data(fs: &Fs, path: &ImgPath) -> Result<(SubvolInum, InodeUnpacked), String> {
    let (inum, inode_u) = resolve(fs, path)?;
    match inode_u.d_type() {
        DType::reg | DType::lnk => Ok((inum, inode_u)),
        _ => Err(format!("{path}: not a file or a symlink")),
    }
}

/// Every extent of @path deleted; its size stays.
fn drop_data(fs: &Fs, path: &ImgPath) -> Result<(), String> {
    let (inum, _) = with_data(fs, path)?;
    let mut sectors = 0;
    io_misc::fpunch(fs, inum, 0, u64::MAX, &mut sectors).map_err(|e| err(&path.to_string(), &e))?;
    match sectors {
        0 => Err(format!("{path}: it has no data")),
        _ => Ok(()),
    }
}

/// The size in @path's inode made @size; its extents stay.
fn inode_size(fs: &Fs, path: &ImgPath, size: u64) -> Result<(), String> {
    let (inum, inode_u) = with_data(fs, path)?;
    if inode_u.bi_size == size {
        return Err(format!("{path}: it has this size, so this is no damage"));
    }
    fs.trans_commit_do(None, CommitFlags::NO_ENOSPC, |t| {
        let mut iter = BtreeIter::uninit(t.trans());
        let mut bi = inode::peek(t, &mut iter, inum, BtreeIterFlags::INTENT)?;
        bi.bi_size = size;
        inode::write(t, &mut iter, &mut bi)
    })
    .map_err(|e| err(&path.to_string(), &e))
}

/// The key that @change of @path begins with, as io_misc.rs's truncate() and
/// fcollapse_finsert() write it in a commit of its own before all else. A later
/// open for writing would finish the change: it must be of the last run.
fn cut_off(fs: &Fs, path: &ImgPath, change: CutOff) -> Result<(), String> {
    let (inum, inode_u) = resolve(fs, path)?;
    let size = inode_u.bi_size;
    // as fallocate(2) and ftruncate(2) take them
    let fits = match change {
        CutOff::Truncate { size: new } => new != size,
        CutOff::Insert { offset, .. } => offset < size,
        CutOff::Collapse { offset, length } => offset + length < size,
    };
    if inode_u.d_type() != DType::reg || !fits {
        return Err(format!("{path}: not a file that can be changed so"));
    }
    let (from, to, state) = match change {
        CutOff::Truncate { size } => {
            let mut op = BkeyI::<LoggedOpTruncate>::new();
            op.v.subvol = inum.subvol.into();
            op.v.inum = inum.inum.into();
            op.v.new_i_size = size.into();
            return fs
                .trans_commit_do(None, CommitFlags::NO_ENOSPC, |t| {
                    logged_ops::start(t, op.as_mut())
                })
                .map_err(|e| err(&path.to_string(), &e));
        }
        CutOff::Insert {
            offset,
            length,
            done,
        } => {
            let state = match done {
                true => LoggedOpFinsertState::LOGGED_OP_FINSERT_finish,
                false => LoggedOpFinsertState::LOGGED_OP_FINSERT_start,
            };
            (offset, offset + length, state)
        }
        CutOff::Collapse { offset, length } => (
            offset + length,
            offset,
            LoggedOpFinsertState::LOGGED_OP_FINSERT_start,
        ),
    };
    let mut op = BkeyI::<LoggedOpFinsert>::new();
    op.v.state = state.into();
    op.v.subvol = inum.subvol.into();
    op.v.inum = inum.inum.into();
    // in sectors: what is at @from goes to @to
    op.v.src_offset = (from >> 9).into();
    op.v.dst_offset = (to >> 9).into();
    op.v.pos = if to > from { u64::MAX } else { from >> 9 }.into();
    fs.trans_commit_do(None, CommitFlags::NO_ENOSPC, |t| {
        logged_ops::start(t, op.as_mut())
    })
    .map_err(|e| err(&path.to_string(), &e))
}

fn snapshot(fs: &Fs, src: &ImgPath, dst: &ImgPath, ro: bool) -> Result<(), String> {
    let (root, root_u) = resolve(fs, src)?;
    if root_u.bi_subvol != root.subvol {
        return Err(format!("{src}: not a subvolume's root"));
    }
    let mut flags = CreateFlags::SUBVOL | CreateFlags::SNAPSHOT;
    if ro {
        flags |= CreateFlags::SNAPSHOT_RO;
    }
    let from = SubvolInum {
        subvol: root.subvol,
        inum: 0,
    };
    create(fs, dst, DIR_MODE, dev_t::NONE, from, flags).map(drop)
}

const DIR_MODE: umode_t = umode_t(S_IFDIR.0 | 0o755);

fn apply(fs: &Fs, op: &Op) -> Result<(), String> {
    let new = |p, mode, flags| create(fs, p, mode, dev_t::NONE, SubvolInum::default(), flags);
    match op {
        Op::Subvol(p) => new(p, DIR_MODE, CreateFlags::SUBVOL).map(drop),
        Op::Mkdir(p) => new(p, DIR_MODE, CreateFlags::empty()).map(drop),
        Op::Touch {
            path,
            mode,
            mtime_ns,
        } => {
            let inum = new(path, umode_t(S_IFREG.0 | mode), CreateFlags::empty())?;
            set_times(fs, inum, *mtime_ns)
        }
        Op::Snapshot { src, dst, ro } => snapshot(fs, src, dst, *ro),
        Op::Rename { from, to } => rename(fs, from, to),
        Op::Unlink(p) => unlink(fs, p),
        Op::Link { src, dst } => link(fs, src, dst),
        Op::Mknod {
            path,
            node,
            mode,
            mtime_ns,
        } => mknod(fs, path, *node, *mode, *mtime_ns),
        Op::DeleteSubvol(p) => delete_subvol(fs, p),
        Op::DanglingSubvol { path, id } => dangling_subvol(fs, path, *id),
        Op::DanglingDirent { path, inum } => dangling_dirent(fs, path, *inum),
        Op::SubvolLoop(p) => subvol_loop(fs, p),
        Op::DropSubvol(p) => drop_subvol(fs, p),
        Op::WrongEntry { path, target } => wrong_entry(fs, path, target),
        Op::EntryType { path, to } => entry_type(fs, path, *to),
        Op::DropEntry(p) => drop_entry(fs, p),
        Op::DropData(p) => drop_data(fs, p),
        Op::InodeSize { path, size } => inode_size(fs, path, *size),
        Op::CutOff { path, change } => cut_off(fs, path, *change),
    }
}
