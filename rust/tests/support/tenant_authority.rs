//! Internal SQLite authority contract prototype. Compiled only by the dedicated
//! integration test; there is no production auth, registry, API or file adapter.
use rusqlite::{params, Connection, OpenFlags, OptionalExtension, TransactionBehavior};
use std::{
    fs::{self, OpenOptions},
    os::unix::fs::{MetadataExt, OpenOptionsExt},
    path::Path,
    time::Duration,
};

macro_rules! id {
    ($name:ident) => {
        #[derive(Clone, Copy, Debug, Eq, PartialEq)]
        pub(super) struct $name(pub(super) [u8; 16]);
        impl $name {
            fn bytes(&self) -> &[u8] {
                &self.0
            }
        }
    };
}
id!(TenantId);
id!(WorkspaceId);
id!(PrincipalId);
id!(MembershipId);
id!(CatalogId);

#[derive(Clone, Copy, Debug)]
pub(super) struct Scope {
    pub tenant: TenantId,
    pub workspace: WorkspaceId,
}

/// In the fixture only, this represents the result of trusted authentication.
/// A future service must construct it from verified credentials, never input.
#[derive(Clone, Copy)]
pub(super) struct VerifiedSubject(pub(super) PrincipalId);

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(super) struct Grants {
    pub read_catalog: bool,
    pub manage_members: bool,
    pub active: bool,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(super) struct Membership {
    pub id: MembershipId,
    pub revision: i64,
    pub grants: Grants,
}

#[derive(Debug, Eq, PartialEq)]
pub(super) struct CatalogItem {
    pub id: CatalogId,
    pub name: String,
    pub version: String,
    pub digest: String,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(super) enum Error {
    Refused,
    Conflict,
    InvalidStore,
    Storage,
}

impl From<rusqlite::Error> for Error {
    fn from(_: rusqlite::Error) -> Self {
        Self::Storage
    }
}
pub(super) type Result<T> = std::result::Result<T, Error>;

const APP_ID: i64 = 0x534b5441; // SKTA, separate from SKAL tracked libraries.
const VERSION: i64 = 1;
const MAX_CATALOG_ITEMS: i64 = 50;
const SCHEMA: &str = "
CREATE TABLE tenants (
    id BLOB PRIMARY KEY NOT NULL CHECK(length(id)=16)
) STRICT;
CREATE TABLE workspaces (
    tenant_id BLOB NOT NULL REFERENCES tenants(id),
    id BLOB NOT NULL CHECK(length(id)=16),
    PRIMARY KEY(tenant_id,id)
) STRICT;
CREATE TABLE principals (
    tenant_id BLOB NOT NULL REFERENCES tenants(id),
    id BLOB NOT NULL CHECK(length(id)=16),
    PRIMARY KEY(tenant_id,id)
) STRICT;
CREATE TABLE memberships (
    id BLOB NOT NULL CHECK(length(id)=16),
    tenant_id BLOB NOT NULL,
    workspace_id BLOB NOT NULL,
    principal_id BLOB NOT NULL,
    revision INTEGER NOT NULL CHECK(revision>=1),
    active INTEGER NOT NULL CHECK(active IN (0,1)),
    read_catalog INTEGER NOT NULL CHECK(read_catalog IN (0,1)),
    manage_members INTEGER NOT NULL CHECK(manage_members IN (0,1)),
    PRIMARY KEY(tenant_id,workspace_id,id),
    UNIQUE(tenant_id,workspace_id,principal_id),
    FOREIGN KEY(tenant_id,workspace_id) REFERENCES workspaces(tenant_id,id),
    FOREIGN KEY(tenant_id,principal_id) REFERENCES principals(tenant_id,id)
) STRICT;
CREATE TABLE catalog (
    tenant_id BLOB NOT NULL,
    workspace_id BLOB NOT NULL,
    id BLOB NOT NULL CHECK(length(id)=16),
    name TEXT NOT NULL CHECK(length(name) BETWEEN 1 AND 128),
    version TEXT NOT NULL CHECK(length(version) BETWEEN 1 AND 64),
    digest TEXT NOT NULL CHECK(length(digest)=64 AND digest NOT GLOB '*[^0-9a-f]*'),
    reviewed INTEGER NOT NULL CHECK(reviewed IN (0,1)),
    PRIMARY KEY(tenant_id,workspace_id,id),
    UNIQUE(tenant_id,workspace_id,name,version),
    FOREIGN KEY(tenant_id,workspace_id) REFERENCES workspaces(tenant_id,id)
) STRICT;
";

pub(super) struct Repository {
    // No generic query, path mapping or credentials API. Visible to this
    // test's parent module solely to seed independent fixture rows.
    pub(super) db: Connection,
}

fn private_parent(path: &Path) -> Result<()> {
    let uid = rustix::process::geteuid().as_raw();
    let parent = path.parent().ok_or(Error::InvalidStore)?;
    let info = fs::symlink_metadata(parent).map_err(|_| Error::InvalidStore)?;
    if !path.is_absolute()
        || path.file_name().is_none()
        || fs::canonicalize(parent).map_err(|_| Error::InvalidStore)? != parent
        || !info.is_dir()
        || info.uid() != uid
        || info.mode() & 0o077 != 0
    {
        return Err(Error::InvalidStore);
    }
    for ancestor in parent.ancestors().skip(1) {
        let info = fs::symlink_metadata(ancestor).map_err(|_| Error::InvalidStore)?;
        let sticky = info.uid() == 0 && info.mode() & 0o1000 != 0;
        if !info.is_dir()
            || (info.uid() != 0 && info.uid() != uid)
            || (info.mode() & 0o022 != 0 && !sticky)
        {
            return Err(Error::InvalidStore);
        }
    }
    Ok(())
}

fn private_file(path: &Path) -> Result<()> {
    private_parent(path)?;
    let meta = fs::symlink_metadata(path).map_err(|_| Error::InvalidStore)?;
    if !meta.is_file()
        || meta.uid() != rustix::process::geteuid().as_raw()
        || meta.nlink() != 1
        || meta.mode() & 0o077 != 0
        || fs::canonicalize(path).map_err(|_| Error::InvalidStore)? != path
    {
        return Err(Error::InvalidStore);
    }
    clean_sidecars(path)
}

fn clean_sidecars(path: &Path) -> Result<()> {
    // This isolated prototype accepts clean rollback-journal stores only.
    // Production crash recovery and sidecar admission need their own design.
    for suffix in ["-journal", "-wal", "-shm"] {
        let mut name = path.as_os_str().to_owned();
        name.push(suffix);
        match fs::symlink_metadata(Path::new(&name)) {
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
            _ => return Err(Error::InvalidStore),
        }
    }
    Ok(())
}

fn connect(path: &Path) -> Result<Connection> {
    private_file(path)?;
    let db = Connection::open_with_flags(path, OpenFlags::SQLITE_OPEN_READ_WRITE)?;
    db.busy_timeout(Duration::from_secs(5))?;
    db.pragma_update(None, "foreign_keys", true)?;
    db.pragma_update(None, "synchronous", "FULL")?;
    Ok(db)
}

fn schema_objects(db: &Connection) -> Result<Vec<(String, String, String)>> {
    let mut query = db.prepare(
        "SELECT type,name,sql FROM sqlite_schema
         WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name",
    )?;
    let rows = query.query_map([], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?)))?;
    Ok(rows.collect::<rusqlite::Result<_>>()?)
}

fn validate(db: &Connection, app_id: i64, extension: &str) -> Result<()> {
    let app: i64 = db.pragma_query_value(None, "application_id", |r| r.get(0))?;
    let version: i64 = db.pragma_query_value(None, "user_version", |r| r.get(0))?;
    let mode: String = db.pragma_query_value(None, "journal_mode", |r| r.get(0))?;
    if app != app_id || version != VERSION || mode != "delete" {
        return Err(Error::InvalidStore);
    }
    let expected = Connection::open_in_memory()?;
    expected.execute_batch(SCHEMA)?;
    expected.execute_batch(extension)?;
    if schema_objects(db)? != schema_objects(&expected)? {
        return Err(Error::InvalidStore);
    }
    let check: String = db.query_row("PRAGMA quick_check(1)", [], |r| r.get(0))?;
    let broken_fk = db
        .query_row("PRAGMA foreign_key_check", [], |_| Ok(()))
        .optional()?
        .is_some();
    if check != "ok" || broken_fk {
        return Err(Error::InvalidStore);
    }
    Ok(())
}

impl Repository {
    /// Fixture-only, explicit host-provisioned path. Never overwrites.
    pub(super) fn provision(path: &Path) -> Result<Self> {
        Self::provision_variant(path, APP_ID, "")
    }

    // Test-target-only schema variants have separate application identities.
    // Neither variant imports, migrates or opens the other's database.
    pub(super) fn provision_variant(path: &Path, app_id: i64, extension: &str) -> Result<Self> {
        private_parent(path)?;
        clean_sidecars(path)?;
        OpenOptions::new()
            .write(true)
            .create_new(true)
            .mode(0o600)
            .open(path)
            .map_err(|_| Error::InvalidStore)?;
        let mut db = connect(path)?;
        let tx = db.transaction_with_behavior(TransactionBehavior::Immediate)?;
        tx.execute_batch(SCHEMA)?;
        tx.execute_batch(extension)?;
        tx.pragma_update(None, "application_id", app_id)?;
        tx.pragma_update(None, "user_version", VERSION)?;
        tx.commit()?;
        validate(&db, app_id, extension)?;
        Ok(Self { db })
    }

    /// Existing clean store only. No implicit initialization or migration.
    pub(super) fn open(path: &Path) -> Result<Self> {
        Self::open_variant(path, APP_ID, "")
    }

    pub(super) fn open_variant(path: &Path, app_id: i64, extension: &str) -> Result<Self> {
        let db = connect(path).map_err(|_| Error::InvalidStore)?;
        validate(&db, app_id, extension).map_err(|_| Error::InvalidStore)?;
        Ok(Self { db })
    }

    pub(super) fn member(
        db: &Connection,
        subject: VerifiedSubject,
        scope: Scope,
    ) -> Result<Membership> {
        db.query_row(
            "SELECT id,revision,read_catalog,manage_members,active FROM memberships
             WHERE tenant_id=?1 AND workspace_id=?2 AND principal_id=?3 AND active=1",
            params![
                scope.tenant.bytes(),
                scope.workspace.bytes(),
                subject.0.bytes()
            ],
            |r| {
                Ok(Membership {
                    id: MembershipId(read_id(r, 0)?),
                    revision: r.get(1)?,
                    grants: Grants {
                        read_catalog: r.get(2)?,
                        manage_members: r.get(3)?,
                        active: r.get(4)?,
                    },
                })
            },
        )
        .optional()?
        .ok_or(Error::Refused)
    }

    // Read authorization and query share a transaction snapshot. No scope
    // token survives the transaction; the next operation re-reads authority.
    pub(super) fn membership(
        &mut self,
        subject: VerifiedSubject,
        scope: Scope,
    ) -> Result<Membership> {
        let tx = self.db.transaction()?;
        let member = Self::member(&tx, subject, scope)?;
        tx.commit()?;
        Ok(member)
    }

    pub(super) fn list(
        &mut self,
        subject: VerifiedSubject,
        scope: Scope,
    ) -> Result<Vec<CatalogItem>> {
        let tx = self.db.transaction()?;
        if !Self::member(&tx, subject, scope)?.grants.read_catalog {
            return Err(Error::Refused);
        }
        let items = {
            let mut stmt = tx.prepare(
                "SELECT id,name,version,digest FROM catalog
                 WHERE tenant_id=?1 AND workspace_id=?2 AND reviewed=1
                 ORDER BY name,version,id LIMIT ?3",
            )?;
            let rows = stmt.query_map(
                params![
                    scope.tenant.bytes(),
                    scope.workspace.bytes(),
                    MAX_CATALOG_ITEMS + 1
                ],
                catalog_item,
            )?;
            rows.collect::<rusqlite::Result<Vec<_>>>()?
        };
        // No silently incomplete inventory; pagination is a future contract.
        if items.len() as i64 > MAX_CATALOG_ITEMS {
            return Err(Error::Refused);
        }
        tx.commit()?;
        Ok(items)
    }

    pub(super) fn item(
        &mut self,
        subject: VerifiedSubject,
        scope: Scope,
        id: CatalogId,
    ) -> Result<Option<CatalogItem>> {
        let tx = self.db.transaction()?;
        if !Self::member(&tx, subject, scope)?.grants.read_catalog {
            return Err(Error::Refused);
        }
        let entry = tx
            .query_row(
                "SELECT id,name,version,digest FROM catalog
                 WHERE tenant_id=?1 AND workspace_id=?2 AND id=?3 AND reviewed=1",
                params![scope.tenant.bytes(), scope.workspace.bytes(), id.bytes()],
                catalog_item,
            )
            .optional()?;
        tx.commit()?;
        Ok(entry)
    }

    pub(super) fn add_member(
        &mut self,
        owner: VerifiedSubject,
        scope: Scope,
        id: MembershipId,
        principal: PrincipalId,
        grants: Grants,
    ) -> Result<()> {
        let tx = self
            .db
            .transaction_with_behavior(TransactionBehavior::Immediate)?;
        if !Self::member(&tx, owner, scope)?.grants.manage_members {
            return Err(Error::Refused);
        }
        if !grants.active {
            return Err(Error::Refused);
        }
        // Membership creation is not identity enrollment. Only a principal
        // already admitted to this tenant by the host fixture may be granted
        // workspace membership; a foreign and an unknown ID are equivalent.
        let admitted: bool = tx.query_row(
            "SELECT EXISTS(SELECT 1 FROM principals WHERE tenant_id=?1 AND id=?2)",
            params![scope.tenant.bytes(), principal.bytes()],
            |r| r.get(0),
        )?;
        if !admitted {
            return Err(Error::Refused);
        }
        let changed = tx.execute(
            "INSERT INTO memberships
             (id,tenant_id,workspace_id,principal_id,revision,active,read_catalog,manage_members)
             VALUES(?1,?2,?3,?4,1,?5,?6,?7)
             ON CONFLICT DO NOTHING",
            params![
                id.bytes(),
                scope.tenant.bytes(),
                scope.workspace.bytes(),
                principal.bytes(),
                grants.active,
                grants.read_catalog,
                grants.manage_members,
            ],
        )?;
        if changed != 1 {
            return Err(Error::Conflict);
        }
        tx.commit()?;
        Ok(())
    }

    pub(super) fn change_member(
        &mut self,
        owner: VerifiedSubject,
        scope: Scope,
        id: MembershipId,
        expected_revision: i64,
        grants: Grants,
    ) -> Result<i64> {
        let tx = self
            .db
            .transaction_with_behavior(TransactionBehavior::Immediate)?;
        if !Self::member(&tx, owner, scope)?.grants.manage_members {
            return Err(Error::Refused);
        }
        let proposed = expected_revision.checked_add(1).ok_or(Error::Conflict)?;
        let old = tx
            .query_row(
                "SELECT revision,active,manage_members FROM memberships
                 WHERE tenant_id=?1 AND workspace_id=?2 AND id=?3",
                params![scope.tenant.bytes(), scope.workspace.bytes(), id.bytes()],
                |r| {
                    Ok((
                        r.get::<_, i64>(0)?,
                        r.get::<_, bool>(1)?,
                        r.get::<_, bool>(2)?,
                    ))
                },
            )
            .optional()?
            .ok_or(Error::Refused)?;
        if old.0 != expected_revision {
            return Err(Error::Conflict);
        }
        if old.1 && old.2 && !(grants.active && grants.manage_members) {
            let owners: i64 = tx.query_row(
                "SELECT COUNT(*) FROM memberships
                 WHERE tenant_id=?1 AND workspace_id=?2 AND active=1 AND manage_members=1",
                params![scope.tenant.bytes(), scope.workspace.bytes()],
                |r| r.get(0),
            )?;
            if owners <= 1 {
                return Err(Error::Refused);
            }
        }
        let changed = tx.execute(
            "UPDATE memberships SET revision=?1,active=?2,read_catalog=?3,manage_members=?4
             WHERE tenant_id=?5 AND workspace_id=?6 AND id=?7 AND revision=?8",
            params![
                proposed,
                grants.active,
                grants.read_catalog,
                grants.manage_members,
                scope.tenant.bytes(),
                scope.workspace.bytes(),
                id.bytes(),
                expected_revision,
            ],
        )?;
        if changed != 1 {
            return Err(Error::Conflict);
        }
        tx.commit()?;
        Ok(proposed)
    }
}

fn read_id(row: &rusqlite::Row<'_>, index: usize) -> rusqlite::Result<[u8; 16]> {
    row.get::<_, Vec<u8>>(index)?
        .try_into()
        .map_err(|_| rusqlite::Error::InvalidQuery)
}

fn catalog_item(row: &rusqlite::Row<'_>) -> rusqlite::Result<CatalogItem> {
    Ok(CatalogItem {
        id: CatalogId(read_id(row, 0)?),
        name: row.get(1)?,
        version: row.get(2)?,
        digest: row.get(3)?,
    })
}
