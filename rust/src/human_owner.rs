//! Native-only, inert first-owner credential storage. No CLI or HTTP route
//! invokes this module yet. The future caller must separately authorize a
//! local first-owner ceremony, bind the setup grant to this registry and
//! rate-limit password verification. This module never grants reviewer roles.

use super::*;
use argon2::{
    password_hash::SaltString, Algorithm, Argon2, Params, PasswordHash, PasswordHasher,
    PasswordVerifier, Version,
};
use std::{ffi::OsStr, fs, os::unix::fs::MetadataExt};
use subtle::ConstantTimeEq;
use zeroize::Zeroizing;

const OWNER_FILE: &str = "human-owner.json";
const MAX_OWNER_BYTES: u64 = 8192;
const MEMORY_KIB: u32 = 19_456;
const ITERATIONS: u32 = 2;
const PARALLELISM: u32 = 1;
const HASH_BYTES: usize = 32;

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Account {
    format: u8,
    store_id: String,
    registration_id: String,
    username: String,
    actor: String,
    token_digest: String,
    password_hash: String,
}

// This opaque result is only constructed after a valid password and a live
// plain-reviewer binding. Never serialize it or accept it on a wire.
pub(crate) struct VerifiedHumanOwner {
    store_id: String,
    registration_id: String,
    actor: String,
    token_digest: String,
    verifier_digest: String,
    username: String,
}

fn username_valid(name: &str) -> bool {
    (1..=48).contains(&name.len())
        && name.as_bytes()[0].is_ascii_alphanumeric()
        && name
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"._-".contains(&b))
}

fn password_valid(password: &str) -> bool {
    (15..=512).contains(&password.len()) && password.chars().count() >= 15
}

fn lowercase_hex(value: &str, len: usize) -> bool {
    value.len() == len
        && value
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}

fn private_dir(path: &Path) -> io::Result<File> {
    if rustix::process::geteuid().as_raw() == 0
        || !path.is_absolute()
        || path.canonicalize()? != path
    {
        return Err(denied(
            "use a private absolute registry directory as the local owner",
        ));
    }
    let uid = rustix::process::geteuid().as_raw();
    // Reject untrusted or symlinked ancestors; root/user-owned sticky
    // directories are allowed because unrelated users cannot replace entries.
    for ancestor in path.ancestors() {
        let meta = fs::symlink_metadata(ancestor)?;
        if !meta.is_dir()
            || (meta.uid() != uid && meta.uid() != 0)
            || (meta.mode() & 0o022 != 0 && meta.mode() & 0o1000 == 0)
        {
            return Err(denied("unsafe private directory ancestry"));
        }
    }
    let dir = open_root(path)?;
    if dir.metadata()?.mode() & 0o7777 != 0o700 {
        return Err(denied("human owner storage must be mode 0700"));
    }
    Ok(dir)
}

fn access_dir(root: &File) -> io::Result<File> {
    let access = open_access(root)?.ok_or_else(|| denied("reviewer access is not provisioned"))?;
    if access.metadata()?.mode() & 0o7777 != 0o700 {
        return Err(denied("human owner access directory must be mode 0700"));
    }
    Ok(access)
}

fn private_bytes(dir: &File, name: &OsStr, limit: u64) -> io::Result<Zeroizing<Vec<u8>>> {
    let file = File::from(openat(
        dir,
        name,
        OFlags::RDONLY | OFlags::NOFOLLOW | OFlags::CLOEXEC | OFlags::NONBLOCK,
        Mode::empty(),
    )?);
    check(&file, false)?;
    let meta = file.metadata()?;
    if meta.mode() & 0o7777 != 0o600 || meta.len() > limit {
        return Err(denied("unsafe private human owner file"));
    }
    let mut bytes = Zeroizing::new(Vec::new());
    file.take(limit + 1).read_to_end(&mut bytes)?;
    if bytes.len() as u64 != meta.len() {
        return Err(invalid("private human owner file changed"));
    }
    Ok(bytes)
}

fn local_token_digest(path: &Path) -> io::Result<String> {
    let parent = path
        .parent()
        .ok_or_else(|| denied("select a private reviewer token file"))?;
    let dir = private_dir(parent)?;
    let name = path
        .file_name()
        .ok_or_else(|| denied("select a private reviewer token file"))?;
    let bytes = private_bytes(&dir, name, 64)?;
    let token = std::str::from_utf8(&bytes).map_err(|_| denied("invalid reviewer token file"))?;
    let token = token.strip_suffix('\n').unwrap_or(token);
    if !token.strip_prefix("sks_").is_some_and(|value| {
        value.len() == 32
            && value
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b == b'_' || b == b'-')
    }) {
        return Err(denied("invalid reviewer token file"));
    }
    Ok(digest(token))
}

fn registry_policy(root: &File) -> io::Result<(String, Vec<String>)> {
    let bytes = private_bytes(root, OsStr::new("store.json"), MAX_BYTES)?;
    let value: serde_json::Value = serde_json::from_slice(&bytes)
        .map_err(|_| invalid("invalid reviewer registry metadata"))?;
    let store_id = value["store_id"]
        .as_str()
        .filter(|id| {
            id.strip_prefix("store-")
                .is_some_and(|id| lowercase_hex(id, 12))
        })
        .ok_or_else(|| invalid("invalid reviewer registry identity"))?;
    if value["format"].as_u64() != Some(1) {
        return Err(invalid("invalid reviewer registry format"));
    }
    let reviewers = value["policy"]["reviewers"]
        .as_array()
        .ok_or_else(|| invalid("invalid reviewer policy"))?;
    let reviewers = reviewers
        .iter()
        .map(|v| {
            v.as_str()
                .map(str::to_owned)
                .ok_or_else(|| invalid("invalid reviewer policy"))
        })
        .collect::<io::Result<Vec<_>>>()?;
    Ok((store_id.to_owned(), reviewers))
}

fn qualified_actor(
    root: &File,
    access: &File,
    store: &str,
    token_digest: &str,
    expected_actor: Option<&str>,
) -> io::Result<Actor> {
    let (store_id, reviewers) = registry_policy(root)?;
    let table = private_bytes(access, OsStr::new("tokens.json"), MAX_BYTES)?;
    let tokens: Tokens =
        serde_json::from_slice(&table).map_err(|_| invalid("invalid reviewer access table"))?;
    let entry = tokens
        .get(token_digest)
        .filter(|entry| {
            store_id == store
                && entry.kind == "human"
                && !entry.tracked_operator
                && !entry.actor.is_empty()
                && entry.actor.len() <= 128
                && reviewers.contains(&entry.actor)
                && expected_actor.is_none_or(|actor| actor == entry.actor)
        })
        .ok_or_else(|| denied("plain human reviewer authority is unavailable"))?;
    Ok(Actor {
        actor: entry.actor.clone(),
        kind: entry.kind.clone(),
        authenticated: true,
        tracked_operator: false,
    })
}

fn kdf() -> io::Result<Argon2<'static>> {
    let params = Params::new(MEMORY_KIB, ITERATIONS, PARALLELISM, Some(HASH_BYTES))
        .map_err(|_| invalid("invalid password verifier parameters"))?;
    Ok(Argon2::new(Algorithm::Argon2id, Version::V0x13, params))
}

fn bounded_hash(encoded: &str) -> io::Result<PasswordHash<'_>> {
    let hash = PasswordHash::new(encoded).map_err(|_| invalid("invalid owner verifier"))?;
    if hash.algorithm.as_str() != "argon2id"
        || hash.version != Some(19)
        || hash.params.iter().count() != 3
        || hash.params.get_decimal("m") != Some(MEMORY_KIB)
        || hash.params.get_decimal("t") != Some(ITERATIONS)
        || hash.params.get_decimal("p") != Some(PARALLELISM)
        || !hash
            .hash
            .as_ref()
            .is_some_and(|value| value.len() == HASH_BYTES)
        || !hash
            .salt
            .as_ref()
            .is_some_and(|value| value.as_str().len() == 22)
    {
        return Err(invalid("unsupported owner verifier parameters"));
    }
    Ok(hash)
}

fn read_account(access: &File) -> io::Result<Account> {
    let bytes = private_bytes(access, OsStr::new(OWNER_FILE), MAX_OWNER_BYTES)?;
    let account: Account =
        serde_json::from_slice(&bytes).map_err(|_| invalid("invalid human owner record"))?;
    if account.format != 1
        || !username_valid(&account.username)
        || !lowercase_hex(&account.registration_id, 48)
        || !lowercase_hex(&account.token_digest, 64)
        || account.actor.is_empty()
        || account.actor.len() > 128
    {
        return Err(invalid("invalid human owner record"));
    }
    bounded_hash(&account.password_hash)?;
    Ok(account)
}

/// Create exactly one account, solely from a caller-selected private token file
/// for an already provisioned plain human reviewer. No role or token is minted
/// or modified. Caller must first authenticate an OS-owner local setup action.
pub(crate) fn register(
    root: &Path,
    reviewer_token_file: &Path,
    username: &str,
    password: &str,
) -> io::Result<()> {
    if !username_valid(username) || !password_valid(password) {
        return Err(invalid("invalid human owner username or password"));
    }
    let token_digest = local_token_digest(reviewer_token_file)?;
    let root = private_dir(root)?;
    let _lock = lock(&root)?;
    let access = access_dir(&root)?;
    match statat(&access, OWNER_FILE, AtFlags::SYMLINK_NOFOLLOW) {
        Ok(_) => {
            return Err(io::Error::new(
                io::ErrorKind::AlreadyExists,
                "human owner already exists",
            ));
        }
        Err(rustix::io::Errno::NOENT) => {}
        Err(err) => return Err(err.into()),
    }
    let (store_id, _) = registry_policy(&root)?;
    let actor = qualified_actor(&root, &access, &store_id, &token_digest, None)?;
    let mut salt_bytes = [0_u8; 16];
    getrandom::fill(&mut salt_bytes)
        .map_err(|_| io::Error::other("secure random source unavailable"))?;
    let salt = SaltString::encode_b64(&salt_bytes)
        .map_err(|_| invalid("could not generate verifier salt"))?;
    let password_hash = kdf()?
        .hash_password(password.as_bytes(), &salt)
        .map_err(|_| invalid("could not generate password verifier"))?
        .to_string();
    let account = Account {
        format: 1,
        store_id,
        registration_id: random_hex()?,
        username: username.to_owned(),
        actor: actor.actor,
        token_digest,
        password_hash,
    };
    let name = format!(".human-owner-{}", random_hex()?);
    let mut file = private_file(&access, &name)?;
    let result = (|| -> io::Result<()> {
        fchmod(&file, Mode::RUSR | Mode::WUSR)?;
        serde_json::to_writer(&mut file, &account)
            .map_err(|_| invalid("could not write owner record"))?;
        file.write_all(b"\n")?;
        file.sync_all()?;
        crate::platform::rename_noreplace(&access, name.as_str(), &access, OWNER_FILE)?;
        Ok(())
    })();
    if result.is_err() {
        let _ = unlinkat(&access, name.as_str(), AtFlags::empty());
    }
    result?;
    access.sync_all().map_err(|_| {
        io::Error::other(
            "human owner was published but could not be synced; inspect before retrying",
        )
    })
}

/// Verify password outside the registry lock, then rebind the exact record and
/// current authority before returning an opaque result. A future HTTP caller
/// must enforce bounded attempts and no session until revalidation succeeds.
pub(crate) fn verify(
    root: &Path,
    username: &str,
    password: &str,
) -> io::Result<Option<VerifiedHumanOwner>> {
    if username.len() > 48 || password.len() > 512 {
        return Ok(None);
    }
    let account = {
        let root = private_dir(root)?;
        let _lock = read_lock(&root)?;
        let access = access_dir(&root)?;
        read_account(&access)?
    };
    let hash = bounded_hash(&account.password_hash)?;
    let verified = kdf()?.verify_password(password.as_bytes(), &hash).is_ok();
    if !verified || !bool::from(username.as_bytes().ct_eq(account.username.as_bytes())) {
        return Ok(None);
    }
    let owner = VerifiedHumanOwner {
        store_id: account.store_id,
        registration_id: account.registration_id,
        actor: account.actor,
        token_digest: account.token_digest,
        verifier_digest: digest(&account.password_hash),
        username: account.username,
    };
    owner.current_actor(root)?;
    Ok(Some(owner))
}

impl VerifiedHumanOwner {
    /// On each future password-authorized RPC, check current owner record,
    /// registry identity, digest, role, and reviewer-list membership again.
    /// The ordinary bearer API and existing browser token sessions are untouched.
    pub(crate) fn current_actor(&self, root: &Path) -> io::Result<Actor> {
        let root = private_dir(root)?;
        let _lock = read_lock(&root)?;
        let access = access_dir(&root)?;
        let account = read_account(&access)?;
        if self.store_id != account.store_id
            || self.registration_id != account.registration_id
            || self.actor != account.actor
            || self.token_digest != account.token_digest
            || self.username != account.username
            || self.verifier_digest != digest(&account.password_hash)
        {
            return Err(denied("human owner registration changed"));
        }
        qualified_actor(
            &root,
            &access,
            &self.store_id,
            &self.token_digest,
            Some(&self.actor),
        )
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::{symlink, PermissionsExt};
    const PASSWORD: &str = "synthetic private owner passphrase";
    struct Fixture {
        _tmp: tempfile::TempDir,
        root: std::path::PathBuf,
        parent: std::path::PathBuf,
    }
    impl Fixture {
        fn new() -> Self {
            let tmp = tempfile::tempdir().unwrap();
            let parent = tmp.path().canonicalize().unwrap();
            fs::set_permissions(&parent, fs::Permissions::from_mode(0o700)).unwrap();
            let root = parent.join("registry");
            crate::init_cli::init(&root, &["reviewer".into()], "local", "human").unwrap();
            Self {
                _tmp: tmp,
                root,
                parent,
            }
        }
        fn token(&self, actor: &str, kind: &str, tracked: bool, name: &str) -> std::path::PathBuf {
            let path = self.parent.join(name);
            mint_to_file(
                &self.root,
                actor,
                kind,
                tracked,
                "2026-12-29T00:00:00Z",
                &path,
            )
            .unwrap();
            path
        }
        fn owner_file(&self) -> std::path::PathBuf {
            self.root.join("access").join(OWNER_FILE)
        }
    }

    #[test]
    fn owner_uses_existing_reviewer_only_and_rechecks_revocation() {
        let fixture = Fixture::new();
        let token = fixture.token("reviewer", "human", false, "reviewer.token");
        let table = fs::read(fixture.root.join("access/tokens.json")).unwrap();
        register(&fixture.root, &token, "Owner", PASSWORD).unwrap();
        assert_eq!(
            fs::read(fixture.root.join("access/tokens.json")).unwrap(),
            table
        );
        let record = fs::read_to_string(fixture.owner_file()).unwrap();
        assert!(!record.contains(PASSWORD));
        assert!(!record.contains(fs::read_to_string(&token).unwrap().trim()));
        assert!(record.contains("$argon2id$v=19$m=19456,t=2,p=1$"));
        assert_eq!(
            fs::metadata(fixture.owner_file()).unwrap().mode() & 0o7777,
            0o600
        );
        assert!(register(&fixture.root, &token, "Different", PASSWORD).is_err());
        assert!(verify(&fixture.root, "owner", PASSWORD).unwrap().is_none());
        assert!(verify(&fixture.root, "Owner", "wrong").unwrap().is_none());
        let owner = verify(&fixture.root, "Owner", PASSWORD).unwrap().unwrap();
        let actor = owner.current_actor(&fixture.root).unwrap();
        assert_eq!(actor.actor, "reviewer");
        assert_eq!(actor.kind, "human");
        assert!(actor.authenticated && !actor.tracked_operator);
        let token_table = fixture.root.join("access/tokens.json");
        let mut changed: serde_json::Value = serde_json::from_slice(&table).unwrap();
        let key = digest(fs::read_to_string(&token).unwrap().trim());
        changed[&key]["tracked_operator"] = serde_json::json!(true);
        fs::write(&token_table, serde_json::to_vec(&changed).unwrap()).unwrap();
        assert!(owner.current_actor(&fixture.root).is_err());
        fs::write(&token_table, &table).unwrap();
        assert!(owner.current_actor(&fixture.root).is_ok());
        assert_eq!(revoke(&fixture.root, "reviewer").unwrap(), 1);
        assert!(owner.current_actor(&fixture.root).is_err());
        assert!(verify(&fixture.root, "Owner", PASSWORD).is_err());
        let _new_token = fixture.token("reviewer", "human", false, "replacement.token");
        assert!(owner.current_actor(&fixture.root).is_err());
    }

    #[test]
    fn rejects_agents_operators_nonreviewers_and_unsafe_local_files() {
        let fixture = Fixture::new();
        for (actor, kind, tracked, name) in [
            ("reviewer", "agent", false, "agent"),
            ("reviewer", "human", true, "operator"),
            ("reader", "human", false, "reader"),
            ("reviewer", "service", false, "service"),
        ] {
            let token = fixture.token(actor, kind, tracked, name);
            assert!(register(&fixture.root, &token, "Owner", PASSWORD).is_err());
        }
        let token = fixture.token("reviewer", "human", false, "reviewer");
        assert!(register(&fixture.root, &token, " bad", PASSWORD).is_err());
        assert!(register(&fixture.root, &token, "Owner", "short").is_err());
        let symlink_path = fixture.parent.join("link");
        symlink(&token, &symlink_path).unwrap();
        assert!(register(&fixture.root, &symlink_path, "Owner", PASSWORD).is_err());
        let hard = fixture.parent.join("hard-link");
        fs::hard_link(&token, &hard).unwrap();
        assert!(register(&fixture.root, &token, "Owner", PASSWORD).is_err());
        fs::remove_file(hard).unwrap();
        fs::set_permissions(&token, fs::Permissions::from_mode(0o644)).unwrap();
        assert!(register(&fixture.root, &token, "Owner", PASSWORD).is_err());
        assert!(!fixture.owner_file().exists());
    }

    #[test]
    fn copied_record_grant_change_and_unsafe_or_unbounded_record_are_denied() {
        let fixture = Fixture::new();
        let other = Fixture::new();
        let token = fixture.token("reviewer", "human", false, "reviewer");
        register(&fixture.root, &token, "Owner", PASSWORD).unwrap();
        let owner = verify(&fixture.root, "Owner", PASSWORD).unwrap().unwrap();
        other.token("reviewer", "human", false, "reviewer");
        fs::copy(
            fixture.root.join("access/tokens.json"),
            other.root.join("access/tokens.json"),
        )
        .unwrap();
        fs::copy(fixture.owner_file(), other.owner_file()).unwrap();
        assert!(owner.current_actor(&other.root).is_err());
        let config_path = fixture.root.join("store.json");
        let mut config: serde_json::Value =
            serde_json::from_slice(&fs::read(&config_path).unwrap()).unwrap();
        config["policy"]["reviewers"] = serde_json::json!([]);
        fs::write(&config_path, serde_json::to_vec(&config).unwrap()).unwrap();
        assert!(owner.current_actor(&fixture.root).is_err());
        let original = fs::read_to_string(fixture.owner_file()).unwrap();
        fs::write(
            fixture.owner_file(),
            original.replace("m=19456", "m=4294967295"),
        )
        .unwrap();
        assert!(verify(&fixture.root, "Owner", PASSWORD).is_err());
        fs::write(fixture.owner_file(), original).unwrap();
        fs::set_permissions(fixture.owner_file(), fs::Permissions::from_mode(0o644)).unwrap();
        assert!(verify(&fixture.root, "Owner", PASSWORD).is_err());
    }

    #[test]
    fn unsafe_existing_owner_and_pending_registry_transaction_never_publish() {
        let fixture = Fixture::new();
        let token = fixture.token("reviewer", "human", false, "reviewer");
        let sentinel = fixture.parent.join("sentinel");
        fs::write(&sentinel, b"preserve").unwrap();
        symlink(&sentinel, fixture.owner_file()).unwrap();
        assert!(register(&fixture.root, &token, "Owner", PASSWORD).is_err());
        assert!(verify(&fixture.root, "Owner", PASSWORD).is_err());
        assert_eq!(fs::read(&sentinel).unwrap(), b"preserve");
        assert_eq!(fs::read_link(fixture.owner_file()).unwrap(), sentinel);
        fs::remove_file(fixture.owner_file()).unwrap();
        fs::set_permissions(&fixture.root, fs::Permissions::from_mode(0o755)).unwrap();
        assert!(register(&fixture.root, &token, "Owner", PASSWORD).is_err());
        fs::set_permissions(&fixture.root, fs::Permissions::from_mode(0o700)).unwrap();
        fs::write(fixture.root.join(".transaction.json"), b"fixture pending").unwrap();
        assert!(register(&fixture.root, &token, "Owner", PASSWORD).is_err());
        assert!(!fixture.owner_file().exists());
    }

    #[test]
    fn owner_verification_and_revalidation_share_the_catalog_reader_lock() {
        let fixture = Fixture::new();
        let token = fixture.token("reviewer", "human", false, "reviewer");
        register(&fixture.root, &token, "Owner", PASSWORD).unwrap();
        let registry = crate::registry::Registry::open(&fixture.root).unwrap();
        let reader = fs::File::open(fixture.root.join(".lock")).unwrap();
        let _reader =
            crate::platform::FlockGuard::acquire(reader, FlockOperation::NonBlockingLockShared)
                .unwrap();
        assert!(registry.list_skills(None, false).unwrap().is_empty());
        let owner = verify(&fixture.root, "Owner", PASSWORD).unwrap().unwrap();
        assert_eq!(
            owner.current_actor(&fixture.root).unwrap().actor,
            "reviewer"
        );
        // Token revocation still takes the exclusive writer lock.
        assert_eq!(
            revoke(&fixture.root, "reviewer").unwrap_err().kind(),
            io::ErrorKind::WouldBlock
        );
        assert!(registry.list_skills(None, false).unwrap().is_empty());
    }

    #[test]
    fn owner_verification_and_revalidation_refuse_writer_and_pending_transaction() {
        let fixture = Fixture::new();
        let token = fixture.token("reviewer", "human", false, "reviewer");
        register(&fixture.root, &token, "Owner", PASSWORD).unwrap();
        let owner = verify(&fixture.root, "Owner", PASSWORD).unwrap().unwrap();
        {
            let root = private_dir(&fixture.root).unwrap();
            let _writer = lock(&root).unwrap();
            assert_eq!(
                verify(&fixture.root, "Owner", PASSWORD)
                    .err()
                    .unwrap()
                    .kind(),
                io::ErrorKind::WouldBlock
            );
            assert_eq!(
                owner.current_actor(&fixture.root).err().unwrap().kind(),
                io::ErrorKind::WouldBlock
            );
        }
        let journal = fixture.root.join(".transaction.json");
        fs::write(&journal, b"fixture pending").unwrap();
        assert!(verify(&fixture.root, "Owner", PASSWORD).is_err());
        assert!(owner.current_actor(&fixture.root).is_err());
        assert_eq!(fs::read(&journal).unwrap(), b"fixture pending");
        fs::remove_file(journal).unwrap();
        assert!(verify(&fixture.root, "Owner", PASSWORD).unwrap().is_some());
        assert_eq!(
            owner.current_actor(&fixture.root).unwrap().actor,
            "reviewer"
        );
    }

    #[test]
    fn concurrent_enrollment_has_one_winner() {
        let fixture = Fixture::new();
        let token = fixture.token("reviewer", "human", false, "reviewer");
        let barrier = std::sync::Barrier::new(2);
        std::thread::scope(|s| {
            let first = s.spawn(|| {
                barrier.wait();
                register(&fixture.root, &token, "First", PASSWORD)
            });
            let second = s.spawn(|| {
                barrier.wait();
                register(&fixture.root, &token, "Second", PASSWORD)
            });
            let outcomes = [first.join().unwrap(), second.join().unwrap()];
            assert_eq!(outcomes.iter().filter(|value| value.is_ok()).count(), 1);
        });
        assert!(fixture.owner_file().exists());
    }
}
