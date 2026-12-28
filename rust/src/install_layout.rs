//! Target layout and locking for the managed installer.
//!
//! This layer never reads or updates installed skill trees, receipts or
//! deployment transactions. Embedded state is reserved for explicit recovery
//! before migration. Ordinary operations require the private external sibling.

use rustix::{
    fd::OwnedFd,
    fs::{self, AtFlags, FileType, FlockOperation, Mode, OFlags, Stat},
    io::Errno,
    process::geteuid,
};
use std::{
    error::Error,
    ffi::{OsStr, OsString},
    fmt,
    os::unix::ffi::OsStrExt,
    path::{Component, Path, PathBuf},
};

#[derive(Debug)]
pub enum LayoutError {
    InvalidTarget,
    UnsafeParent,
    MissingTarget,
    LegacyState,
    BothStates,
    PrivateStateRequired,
    InvalidPath(PathBuf),
    InvalidLock,
    Busy,
    Moved,
    CrossFilesystem,
    PendingTransaction,
    Io(&'static str, std::io::Error),
}

impl fmt::Display for LayoutError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::InvalidTarget => f.write_str("invalid target: root, '..', and Skillstore state paths are reserved"),
            Self::UnsafeParent => f.write_str("creating Skillstore state requires an existing caller-owned parent not writable by other users"),
            Self::MissingTarget => f.write_str("skills target is missing while installation state exists"),
            Self::LegacyState => f.write_str("this installer requires external state; run migrate-state first"),
            Self::BothStates => f.write_str("both legacy and external Skillstore state exist; inspect before proceeding"),
            Self::PrivateStateRequired => f.write_str("Skillstore state directory must be owned by the caller with mode 0700"),
            Self::InvalidPath(path) => write!(f, "installation paths cannot contain symlinks or non-directories: {}", path.display()),
            Self::InvalidLock => f.write_str("invalid or missing Skillstore lock file"),
            Self::Busy => f.write_str("installation is busy; retry after the writer finishes"),
            Self::Moved => f.write_str("Skillstore target, state, or lock moved while opening it; retry"),
            Self::CrossFilesystem => f.write_str("skills and Skillstore state must be on the same filesystem"),
            Self::PendingTransaction => f.write_str("pending installation transaction; run status with explicit --target to recover it"),
            Self::Io(step, error) => write!(f, "{step}: {error}"),
        }
    }
}

impl Error for LayoutError {}

const PRIVATE_DIR: Mode = Mode::from_bits_retain(0o700);
const PRIVATE_FILE: Mode = Mode::from_bits_retain(0o600);
const TARGET_DIR: Mode = Mode::from_bits_retain(0o755);

fn io_step(step: &'static str) -> impl FnOnce(Errno) -> LayoutError {
    move |error| LayoutError::Io(step, error.into())
}

fn dir_flags() -> OFlags {
    OFlags::RDONLY | OFlags::DIRECTORY | OFlags::NOFOLLOW | OFlags::CLOEXEC
}

fn descriptor_id(fd: &OwnedFd) -> Result<Identity, LayoutError> {
    fs::fstat(fd)
        .map(|stat| Identity::from(&stat))
        .map_err(io_step("inspect installation descriptor"))
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
struct Identity {
    dev: u64,
    ino: u64,
}

impl From<&Stat> for Identity {
    fn from(stat: &Stat) -> Self {
        Self {
            dev: stat.st_dev as u64,
            ino: stat.st_ino as u64,
        }
    }
}

fn directory_at(
    parent: &OwnedFd,
    leaf: &OsStr,
    path: &Path,
) -> Result<Option<OwnedFd>, LayoutError> {
    match fs::openat(parent, leaf, dir_flags(), Mode::empty()) {
        Ok(fd) => Ok(Some(fd)),
        Err(Errno::NOENT) => Ok(None),
        Err(Errno::NOTDIR | Errno::LOOP) => Err(LayoutError::InvalidPath(path.to_owned())),
        Err(error) => Err(io_step("open installation directory")(error)),
    }
}

fn filesystem_root() -> Result<OwnedFd, LayoutError> {
    fs::open("/", dir_flags(), Mode::empty()).map_err(io_step("open filesystem root"))
}

#[derive(Debug)]
struct ParentChain {
    path: PathBuf,
    fd: OwnedFd,
    identities: Vec<Identity>,
}

impl ParentChain {
    // Stop at the first truly missing directory. An existing symlink,
    // non-directory, or inaccessible entry is an error, not an absent path.
    fn open(path: &Path) -> Result<Self, LayoutError> {
        let fd = filesystem_root()?;
        let mut chain = Self {
            path: PathBuf::from("/"),
            identities: vec![descriptor_id(&fd)?],
            fd,
        };
        for part in path.components() {
            match part {
                Component::RootDir => {}
                Component::Normal(name) => {
                    let next = chain.path.join(name);
                    let Some(child) = directory_at(&chain.fd, name, &next)? else {
                        break;
                    };
                    chain.identities.push(descriptor_id(&child)?);
                    chain.path = next;
                    chain.fd = child;
                }
                _ => return Err(LayoutError::InvalidTarget),
            }
        }
        Ok(chain)
    }

    fn recheck(&self) -> Result<OwnedFd, LayoutError> {
        let bound = Self::open(&self.path)?;
        if bound.identities != self.identities {
            return Err(LayoutError::Moved);
        }
        Ok(bound.fd)
    }

    // A failed fsync can leave the newest ancestor visible. It must be
    // the deepest existing directory: we sync each name before descending.
    fn sync_existing_name(&self) -> Result<(), LayoutError> {
        let Some(containing_path) = self.path.parent() else {
            return Ok(());
        };
        let containing = Self::open(containing_path)?;
        let (identity, prefix) = self.identities.split_last().expect("includes root");
        if containing.identities != prefix {
            return Err(LayoutError::Moved);
        }
        let name = self.path.file_name().expect("nonroot path");
        let child = directory_at(&containing.fd, name, &self.path)?.ok_or(LayoutError::Moved)?;
        if descriptor_id(&child)? != *identity {
            return Err(LayoutError::Moved);
        }
        if owned_parent(&containing.fd)? {
            sync_directory(&containing.fd, "sync existing installation ancestor")?;
            self.recheck()?;
        }
        Ok(())
    }

    fn create_missing(&mut self, path: &Path) -> Result<(), LayoutError> {
        let missing = path.strip_prefix(&self.path).expect("walked prefix");
        for name in missing {
            let next = self.path.join(name);
            let child = self.create_target_directory(name, &next)?;
            self.identities.push(descriptor_id(&child)?);
            self.path = next;
            self.fd = child;
        }
        Ok(())
    }

    fn create_target_directory(&self, name: &OsStr, path: &Path) -> Result<OwnedFd, LayoutError> {
        let parent = self.recheck()?;
        require_owned_parent(&parent)?;
        create_dir(&parent, name, TARGET_DIR)?;
        let child = directory_at(&parent, name, path)?.ok_or(LayoutError::Moved)?;
        require_owned_parent(&child)?;
        let id = descriptor_id(&child)?;
        // A concurrent mkdir winner may not yet have synced the new name.
        // Flush it here as well, before using the child as a parent.
        self.recheck()?;
        sync_directory(&parent, "sync newly named installation directory")?;
        let bound_parent = self.recheck()?;
        let bound = directory_at(&bound_parent, name, path)?.ok_or(LayoutError::Moved)?;
        if descriptor_id(&bound)? != id {
            return Err(LayoutError::Moved);
        }
        Ok(child)
    }
}

#[derive(Debug, Clone)]
pub struct InstallationLayout {
    legacy_recovery: bool,
    target_path: PathBuf,
    metadata_path: PathBuf,
    legacy_path: PathBuf,
}

impl InstallationLayout {
    /// Resolve a target without modifying the filesystem. A missing parent
    /// means the layout is absent; an unsafe existing path is rejected.
    pub fn open(path: impl AsRef<Path>) -> Result<Self, LayoutError> {
        Self::resolve(path.as_ref(), false)
    }

    /// Only explicit status and session-end may unblock a pending migration.
    pub(crate) fn for_explicit_recovery(path: impl AsRef<Path>) -> Result<Self, LayoutError> {
        Self::resolve(path.as_ref(), true)
    }

    fn resolve(path: &Path, allow_legacy: bool) -> Result<Self, LayoutError> {
        if path.as_os_str().is_empty() {
            return Err(LayoutError::InvalidTarget);
        }
        let raw = if path.is_absolute() {
            path.to_owned()
        } else {
            std::env::current_dir()
                .map_err(|e| LayoutError::Io("read current directory", e))?
                .join(path)
        };
        let mut normalized = PathBuf::from("/");
        for part in raw.components() {
            match part {
                Component::RootDir => {}
                Component::Normal(leaf) => {
                    let bytes = leaf.as_bytes();
                    if bytes == b".skillstore" || bytes.starts_with(b".skillstore-") {
                        return Err(LayoutError::InvalidTarget);
                    }
                    normalized.push(leaf);
                }
                _ => return Err(LayoutError::InvalidTarget),
            }
        }
        let target_name = normalized.file_name().ok_or(LayoutError::InvalidTarget)?;
        let mut metadata_name = OsString::from(".skillstore-");
        metadata_name.push(target_name);
        let mut layout = Self {
            legacy_recovery: false,
            metadata_path: normalized.with_file_name(metadata_name),
            legacy_path: normalized.join(".skillstore"),
            target_path: normalized,
        };
        let parent = ParentChain::open(layout.parent_path())?;
        if parent.path == layout.parent_path() {
            match layout.scan(&parent.fd) {
                Err(LayoutError::LegacyState) if allow_legacy => {
                    layout.legacy_recovery = true;
                    layout.scan(&parent.fd)?;
                }
                result => {
                    result?;
                }
            }
        }
        Ok(layout)
    }

    pub fn target_path(&self) -> &Path {
        &self.target_path
    }
    pub fn metadata_path(&self) -> &Path {
        &self.metadata_path
    }
    pub fn legacy_path(&self) -> &Path {
        &self.legacy_path
    }

    fn parent_path(&self) -> &Path {
        self.target_path.parent().expect("validated nonroot path")
    }

    fn target_name(&self) -> &OsStr {
        self.target_path.file_name().expect("validated target")
    }
    fn meta_name(&self) -> &OsStr {
        self.metadata_path
            .file_name()
            .expect("validated metadata name")
    }

    fn scan(&self, parent: &OwnedFd) -> Result<(Option<OwnedFd>, Option<OwnedFd>), LayoutError> {
        let target = directory_at(parent, self.target_name(), &self.target_path)?;
        let legacy = match target.as_ref() {
            Some(root) => directory_at(root, OsStr::new(".skillstore"), &self.legacy_path)?,
            None => None,
        };
        let external = directory_at(parent, self.meta_name(), &self.metadata_path)?;
        if legacy.is_some() && external.is_some() {
            return Err(LayoutError::BothStates);
        }
        if let Some(state) = legacy.as_ref().or(external.as_ref()) {
            let stat = fs::fstat(state).map_err(io_step("inspect installation state"))?;
            if stat.st_uid != geteuid().as_raw() || stat.st_mode & 0o7777 != 0o700 {
                return Err(LayoutError::PrivateStateRequired);
            }
        }
        // Keep the path bound through every lock recheck, even if migration
        // renames the same state and lock inodes into the external location.
        let metadata = if self.legacy_recovery {
            if legacy.is_none() {
                return Err(LayoutError::Moved);
            }
            require_owned_parent(parent)?;
            require_owned_parent(target.as_ref().ok_or(LayoutError::Moved)?)?;
            legacy
        } else if legacy.is_some() {
            return Err(LayoutError::LegacyState);
        } else {
            external
        };
        if let (Some(target), Some(state)) = (&target, &metadata) {
            if descriptor_id(target)?.dev != descriptor_id(state)?.dev {
                return Err(LayoutError::CrossFilesystem);
            }
        }
        Ok((target, metadata))
    }

    /// Open the private sibling and retain an exclusive nonblocking lock.
    /// With `create`, may create missing ancestors, the empty target, its
    /// sibling and the lock file. Never replays pending transactions.
    pub fn lock(&self, create: bool) -> Result<Option<LockedLayout>, LayoutError> {
        self.lock_impl(create, false)
    }

    /// Acquire the same lock for the recovery engine without inspecting or
    /// replaying transaction.json. Caller owns all recovery validation.
    pub fn lock_for_recovery(&self, create: bool) -> Result<Option<LockedLayout>, LayoutError> {
        self.lock_impl(create, true)
    }

    fn lock_impl(
        &self,
        create: bool,
        allow_pending: bool,
    ) -> Result<Option<LockedLayout>, LayoutError> {
        let mut parent = ParentChain::open(self.parent_path())?;
        let (mut target, mut metadata) = if parent.path == self.parent_path() {
            self.scan(&parent.fd)?
        } else {
            (None, None)
        };
        if metadata.is_none() {
            if !create {
                return Ok(None);
            }
            require_owned_parent(&parent.fd)?;
            parent.sync_existing_name()?;
            if parent.path != self.parent_path() {
                parent.create_missing(self.parent_path())?;
                (target, metadata) = self.scan(&parent.fd)?;
            }
        }
        if metadata.is_none() {
            if target.is_none() {
                parent.create_target_directory(self.target_name(), &self.target_path)?;
            }
            let bound = parent.recheck()?;
            require_owned_parent(&bound)?;
            let made = create_dir(&bound, self.meta_name(), PRIVATE_DIR)?;
            if made {
                let state = directory_at(&bound, self.meta_name(), &self.metadata_path)?
                    .ok_or(LayoutError::Moved)?;
                require_owned_parent(&state)?;
                fs::fchmod(&state, PRIVATE_DIR)
                    .map_err(io_step("set external state directory permissions"))?;
            }
            (target, metadata) = self.scan(&parent.recheck()?)?;
        }
        let target = target.ok_or(LayoutError::MissingTarget)?;
        let metadata = metadata.ok_or(LayoutError::Moved)?;
        if !allow_pending {
            reject_pending(&metadata)?;
        }
        if create {
            // A failed first-use sync can leave the target and its metadata
            // sibling visible. Establish durability on write retries too.
            sync_directory(&metadata, "sync external state directory")?;
            sync_directory(&parent.recheck()?, "sync installation parent")?;
        }
        let lock = open_lock(&metadata, create)?;
        let lock = match crate::platform::FlockGuard::acquire(
            lock,
            FlockOperation::NonBlockingLockExclusive,
        ) {
            Ok(guard) => guard,
            Err(Errno::AGAIN) => return Err(LayoutError::Busy),
            Err(error) => return Err(io_step("take exclusive Skillstore lock")(error)),
        };
        let guard = LockedLayout {
            layout: self.clone(),
            parent,
            target,
            metadata,
            lock,
        };
        guard.recheck()?;
        if !allow_pending {
            reject_pending(&guard.metadata)?;
        }

        Ok(Some(guard))
    }
}

fn require_owned_parent(parent: &OwnedFd) -> Result<(), LayoutError> {
    if !owned_parent(parent)? {
        return Err(LayoutError::UnsafeParent);
    }
    Ok(())
}

fn owned_parent(parent: &OwnedFd) -> Result<bool, LayoutError> {
    let stat = fs::fstat(parent).map_err(io_step("inspect installation parent"))?;
    Ok(stat.st_uid == geteuid().as_raw() && stat.st_mode & 0o022 == 0)
}

fn sync_directory(fd: &OwnedFd, step: &'static str) -> Result<(), LayoutError> {
    loop {
        match fs::fsync(fd) {
            Err(Errno::INTR) => continue,
            result => return result.map_err(io_step(step)),
        }
    }
}

fn create_dir(parent: &OwnedFd, name: &OsStr, mode: Mode) -> Result<bool, LayoutError> {
    match fs::mkdirat(parent, name, mode) {
        Ok(()) => Ok(true),
        Err(Errno::EXIST) => Ok(false),
        Err(error) => Err(io_step("create installation directory")(error)),
    }
}

fn reject_pending(meta: &OwnedFd) -> Result<(), LayoutError> {
    match fs::statat(meta, "transaction.json", AtFlags::SYMLINK_NOFOLLOW) {
        Ok(_) => Err(LayoutError::PendingTransaction),
        Err(Errno::NOENT) => Ok(()),
        Err(error) => Err(io_step("check pending installation transaction")(error)),
    }
}

fn check_lock(stat: &Stat) -> Result<(), LayoutError> {
    if FileType::from_raw_mode(stat.st_mode) != FileType::RegularFile
        || stat.st_nlink != 1
        || stat.st_uid != geteuid().as_raw()
        || stat.st_mode & 0o077 != 0
    {
        return Err(LayoutError::InvalidLock);
    }
    Ok(())
}

fn open_lock(meta: &OwnedFd, create: bool) -> Result<OwnedFd, LayoutError> {
    let flags = OFlags::RDONLY | OFlags::NOFOLLOW | OFlags::NONBLOCK | OFlags::CLOEXEC;
    let lock = match fs::openat(meta, "lock", flags, Mode::empty()) {
        Ok(fd) => fd,
        Err(Errno::NOENT) if create => {
            match fs::openat(
                meta,
                "lock",
                flags | OFlags::CREATE | OFlags::EXCL,
                PRIVATE_FILE,
            ) {
                Ok(fd) => {
                    fs::fchmod(&fd, PRIVATE_FILE)
                        .map_err(io_step("set installation lock permissions"))?;
                    fs::fsync(&fd).map_err(io_step("sync installation lock"))?;
                    fs::fsync(meta).map_err(io_step("sync lock directory"))?;
                    fd
                }
                Err(Errno::EXIST) => fs::openat(meta, "lock", flags, Mode::empty())
                    .map_err(io_step("open concurrently created installation lock"))?,
                Err(error) => return Err(io_step("exclusively create installation lock")(error)),
            }
        }
        Err(Errno::NOENT | Errno::LOOP) => return Err(LayoutError::InvalidLock),
        Err(error) => return Err(io_step("open installation lock")(error)),
    };
    check_lock(&fs::fstat(&lock).map_err(io_step("inspect installation lock"))?)?;
    Ok(lock)
}

/// Owns the descriptors and the lock until dropped. The caller should recheck
/// before publishing metadata or replacing a package.
#[derive(Debug)]
pub struct LockedLayout {
    layout: InstallationLayout,
    parent: ParentChain,
    target: OwnedFd,
    metadata: OwnedFd,
    lock: crate::platform::FlockGuard<OwnedFd>,
}

impl LockedLayout {
    pub fn parent(&self) -> &OwnedFd {
        &self.parent.fd
    }
    pub fn target(&self) -> &OwnedFd {
        &self.target
    }
    pub fn metadata(&self) -> &OwnedFd {
        &self.metadata
    }

    pub fn recheck(&self) -> Result<(), LayoutError> {
        let parent = self.parent.recheck()?;
        let (target, metadata) = self.layout.scan(&parent)?;
        let target = target.ok_or(LayoutError::Moved)?;
        let metadata = metadata.ok_or(LayoutError::Moved)?;
        if descriptor_id(&target)? != descriptor_id(&self.target)?
            || descriptor_id(&metadata)? != descriptor_id(&self.metadata)?
        {
            return Err(LayoutError::Moved);
        }
        let bound = fs::statat(&metadata, "lock", AtFlags::SYMLINK_NOFOLLOW).map_err(|error| {
            if error == Errno::NOENT {
                LayoutError::Moved
            } else {
                io_step("reinspect installation lock path")(error)
            }
        })?;
        check_lock(&bound)?;
        if Identity::from(&bound) != descriptor_id(&self.lock)? {
            return Err(LayoutError::Moved);
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::{
        fs,
        os::unix::fs::{symlink, PermissionsExt},
    };

    #[test]
    fn creates_private_sibling_and_holds_lock_until_drop() {
        let parent = tempfile::tempdir().unwrap();
        let target = parent.path().join("skills");
        let layout = InstallationLayout::open(&target).unwrap();
        assert_eq!(
            layout.metadata_path(),
            parent.path().join(".skillstore-skills")
        );
        assert_eq!(layout.legacy_path(), target.join(".skillstore"));
        assert!(layout.lock(false).unwrap().is_none());
        let guard = layout.lock(true).unwrap().unwrap();
        assert_eq!(
            fs::metadata(layout.metadata_path())
                .unwrap()
                .permissions()
                .mode()
                & 0o777,
            0o700
        );
        guard.recheck().unwrap();
        assert!(matches!(layout.lock(false), Err(LayoutError::Busy)));
        assert_eq!(fs::read_dir(&target).unwrap().count(), 0);
        drop(guard);
        let guard = layout.lock(false).unwrap().unwrap();
        fs::rename(
            layout.metadata_path().join("lock"),
            layout.metadata_path().join("old-lock"),
        )
        .unwrap();
        assert!(matches!(guard.recheck(), Err(LayoutError::Moved)));
    }

    #[test]
    fn refuses_ancestor_and_sibling_symlinks_without_creating_a_target() {
        let parent = tempfile::tempdir().unwrap();
        let alias = parent.path().join("alias");
        symlink(parent.path(), &alias).unwrap();
        assert!(matches!(
            InstallationLayout::open(alias.join("skills")),
            Err(LayoutError::InvalidPath(_))
        ));
        symlink(parent.path(), parent.path().join(".skillstore-skills")).unwrap();
        let target = parent.path().join("skills");
        assert!(matches!(
            InstallationLayout::open(&target),
            Err(LayoutError::InvalidPath(_))
        ));
        assert!(!target.exists());
    }

    #[test]
    fn explicit_recovery_rejects_split_and_moved_legacy_state() {
        let parent = tempfile::tempdir().unwrap();
        let target = parent.path().join("skills");
        fs::create_dir(&target).unwrap();
        fs::set_permissions(&target, fs::Permissions::from_mode(0o700)).unwrap();
        let legacy = target.join(".skillstore");
        fs::create_dir(&legacy).unwrap();
        fs::set_permissions(&legacy, fs::Permissions::from_mode(0o700)).unwrap();
        let lock = legacy.join("lock");
        fs::write(&lock, "").unwrap();
        fs::set_permissions(&lock, fs::Permissions::from_mode(0o600)).unwrap();
        let layout = InstallationLayout::for_explicit_recovery(&target).unwrap();
        let guard = layout.lock_for_recovery(false).unwrap().unwrap();
        assert!(matches!(layout.lock(false), Err(LayoutError::Busy)));
        fs::create_dir(layout.metadata_path()).unwrap();
        assert!(matches!(guard.recheck(), Err(LayoutError::BothStates)));
        fs::remove_dir(layout.metadata_path()).unwrap();
        fs::rename(&legacy, layout.metadata_path()).unwrap();
        assert!(matches!(guard.recheck(), Err(LayoutError::Moved)));
    }

    #[test]
    fn identifies_legacy_and_never_replays_pending_state() {
        let parent = tempfile::tempdir().unwrap();
        let target = parent.path().join("skills");
        fs::create_dir(&target).unwrap();
        let legacy = target.join(".skillstore");
        fs::create_dir(&legacy).unwrap();
        fs::set_permissions(&legacy, fs::Permissions::from_mode(0o700)).unwrap();
        assert!(matches!(
            InstallationLayout::open(&target),
            Err(LayoutError::LegacyState)
        ));
        fs::remove_dir(legacy).unwrap();
        let layout = InstallationLayout::open(&target).unwrap();
        drop(layout.lock(true).unwrap());
        let transaction = layout.metadata_path().join("transaction.json");
        fs::write(&transaction, "intentionally unreplayed").unwrap();
        assert!(matches!(
            layout.lock(false),
            Err(LayoutError::PendingTransaction)
        ));
        assert!(layout.lock_for_recovery(false).unwrap().is_some());
        assert_eq!(
            fs::read_to_string(transaction).unwrap(),
            "intentionally unreplayed"
        );
    }
}
