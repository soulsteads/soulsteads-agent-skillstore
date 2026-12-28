//! Synthetic SQLite repository qualification only. No runtime entrypoint,
//! network authentication, real registry, package, credential or install effect.
#![cfg(any(target_os = "linux", target_os = "macos"))]

#[path = "support/tenant_authority.rs"]
mod authority;

use authority::*;
use rusqlite::params;
use std::{
    fs,
    os::unix::fs::{symlink, PermissionsExt},
    path::PathBuf,
    sync::{Arc, Barrier},
    thread,
};

const A: Scope = Scope {
    tenant: TenantId([1; 16]),
    workspace: WorkspaceId([11; 16]),
};
const A_OTHER: Scope = Scope {
    tenant: TenantId([1; 16]),
    workspace: WorkspaceId([12; 16]),
};
const B: Scope = Scope {
    tenant: TenantId([2; 16]),
    workspace: WorkspaceId([21; 16]),
};
const A_OWNER: VerifiedSubject = VerifiedSubject(PrincipalId([31; 16]));
const A_READER: VerifiedSubject = VerifiedSubject(PrincipalId([32; 16]));
const B_OWNER: VerifiedSubject = VerifiedSubject(PrincipalId([33; 16]));
const B_READER: VerifiedSubject = VerifiedSubject(PrincipalId([34; 16]));
const NEW: VerifiedSubject = VerifiedSubject(PrincipalId([35; 16]));
const A_OWNER_MEM: MembershipId = MembershipId([41; 16]);
const A_READER_MEM: MembershipId = MembershipId([42; 16]);
const B_OWNER_MEM: MembershipId = MembershipId([43; 16]);
const B_READER_MEM: MembershipId = MembershipId([44; 16]);
const A_OTHER_OWNER_MEM: MembershipId = MembershipId([45; 16]);
const NEW_MEM: MembershipId = MembershipId([46; 16]);
const A_ITEM: CatalogId = CatalogId([51; 16]);
const B_ITEM: CatalogId = CatalogId([52; 16]);
const A_DRAFT: CatalogId = CatalogId([53; 16]);
const A_OTHER_ITEM: CatalogId = CatalogId([54; 16]);
const UNKNOWN: CatalogId = CatalogId([99; 16]);
const ADMIN: Grants = Grants {
    read_catalog: true,
    manage_members: true,
    active: true,
};
const READER: Grants = Grants {
    read_catalog: true,
    manage_members: false,
    active: true,
};
const BLIND: Grants = Grants {
    read_catalog: false,
    manage_members: false,
    active: true,
};
const REVOKED: Grants = Grants {
    active: false,
    ..READER
};

struct Fixture {
    _temp: tempfile::TempDir,
    path: PathBuf,
    repo: Repository,
}

impl Fixture {
    fn new() -> Self {
        let temp = tempfile::tempdir().unwrap();
        fs::set_permissions(temp.path(), fs::Permissions::from_mode(0o700)).unwrap();
        let path = temp
            .path()
            .canonicalize()
            .unwrap()
            .join("authority.sqlite3");
        let mut repo = Repository::provision(&path).unwrap();
        // Host-provisioned, deliberately synthetic identities and index rows.
        // No file paths, package bytes, authentication secrets or registry API.
        let tx = repo.db.transaction().unwrap();
        for tenant in [A.tenant, B.tenant] {
            tx.execute("INSERT INTO tenants VALUES(?1)", [tenant.0])
                .unwrap();
        }
        for scope in [A, A_OTHER, B] {
            tx.execute(
                "INSERT INTO workspaces VALUES(?1,?2)",
                params![scope.tenant.0, scope.workspace.0],
            )
            .unwrap();
        }
        for (tenant, subject) in [
            (A.tenant, A_OWNER),
            (A.tenant, A_READER),
            (A.tenant, NEW),
            (B.tenant, B_OWNER),
            (B.tenant, B_READER),
        ] {
            tx.execute(
                "INSERT INTO principals VALUES(?1,?2)",
                params![tenant.0, subject.0 .0],
            )
            .unwrap();
        }
        for (scope, member, subject, grant) in [
            (A, A_OWNER_MEM, A_OWNER, ADMIN),
            (A, A_READER_MEM, A_READER, READER),
            (A_OTHER, A_OTHER_OWNER_MEM, A_OWNER, ADMIN),
            (B, B_OWNER_MEM, B_OWNER, ADMIN),
            (B, B_READER_MEM, B_READER, READER),
        ] {
            tx.execute(
                "INSERT INTO memberships VALUES(?1,?2,?3,?4,1,?5,?6,?7)",
                params![
                    member.0,
                    scope.tenant.0,
                    scope.workspace.0,
                    subject.0 .0,
                    grant.active,
                    grant.read_catalog,
                    grant.manage_members,
                ],
            )
            .unwrap();
        }
        for (scope, id, name, digest, reviewed) in [
            (A, A_ITEM, "same-skill", "a".repeat(64), true),
            (B, B_ITEM, "same-skill", "b".repeat(64), true),
            (A_OTHER, A_OTHER_ITEM, "same-skill", "c".repeat(64), true),
            (A, A_DRAFT, "unreviewed", "d".repeat(64), false),
        ] {
            tx.execute(
                "INSERT INTO catalog VALUES(?1,?2,?3,?4,'1.0.0',?5,?6)",
                params![
                    scope.tenant.0,
                    scope.workspace.0,
                    id.0,
                    name,
                    digest,
                    reviewed
                ],
            )
            .unwrap();
        }
        tx.commit().unwrap();
        Self {
            _temp: temp,
            path,
            repo,
        }
    }
}

#[test]
fn same_named_reviewed_metadata_is_scoped_and_survives_reopen() {
    let fixture = Fixture::new();
    let path = fixture.path.clone();
    drop(fixture.repo);
    let mut repo = Repository::open(&path).unwrap();
    let a = repo.list(A_READER, A).unwrap();
    let b = repo.list(B_READER, B).unwrap();
    let another = repo.list(A_OWNER, A_OTHER).unwrap();
    assert_eq!(a.len(), 1);
    assert_eq!(b.len(), 1);
    assert_eq!(another.len(), 1);
    assert_eq!(a[0].name, b[0].name);
    assert_eq!(a[0].version, b[0].version);
    assert_eq!(a[0].id, A_ITEM);
    assert_eq!(b[0].id, B_ITEM);
    assert_eq!(another[0].id, A_OTHER_ITEM);
    assert_eq!(a[0].digest, "a".repeat(64));
    assert_eq!(b[0].digest, "b".repeat(64));
    assert_eq!(
        repo.item(A_READER, A, A_ITEM).unwrap(),
        Some(CatalogItem {
            id: A_ITEM,
            name: "same-skill".into(),
            version: "1.0.0".into(),
            digest: "a".repeat(64),
        })
    );
    for id in [B_ITEM, A_OTHER_ITEM, A_DRAFT, UNKNOWN] {
        assert_eq!(repo.item(A_READER, A, id).unwrap(), None);
    }
    for scope in [
        B,
        A_OTHER,
        Scope {
            tenant: A.tenant,
            workspace: B.workspace,
        },
    ] {
        assert_eq!(repo.list(A_READER, scope), Err(Error::Refused));
        assert_eq!(repo.item(A_READER, scope, B_ITEM), Err(Error::Refused));
        assert_eq!(repo.item(A_READER, scope, UNKNOWN), Err(Error::Refused));
    }
    assert_eq!(repo.list(NEW, A), Err(Error::Refused));
    assert_eq!(repo.membership(A_READER, A).unwrap().revision, 1);
}

#[test]
fn scoped_grant_changes_require_current_owner_revision_and_preserve_other_workspace() {
    let mut fixture = Fixture::new();
    let repo = &mut fixture.repo;
    assert_eq!(
        repo.add_member(A_READER, A, NEW_MEM, NEW.0, ADMIN),
        Err(Error::Refused)
    );
    assert_eq!(
        repo.add_member(A_OWNER, B, NEW_MEM, NEW.0, READER),
        Err(Error::Refused)
    );
    for foreign in [B_READER.0, PrincipalId([99; 16])] {
        assert_eq!(
            repo.add_member(A_OWNER, A, NEW_MEM, foreign, READER),
            Err(Error::Refused)
        );
    }
    assert_eq!(
        repo.change_member(A_OWNER, A, B_READER_MEM, 1, REVOKED),
        Err(Error::Refused)
    );
    assert_eq!(
        repo.change_member(A_READER, A, A_READER_MEM, 1, ADMIN),
        Err(Error::Refused)
    );
    assert_eq!(
        repo.change_member(A_OWNER, A, A_OWNER_MEM, 1, REVOKED),
        Err(Error::Refused)
    );
    assert_eq!(
        repo.change_member(A_OWNER, A, A_OWNER_MEM, 1, READER),
        Err(Error::Refused)
    );

    repo.add_member(A_OWNER, A, NEW_MEM, NEW.0, BLIND).unwrap();
    assert_eq!(repo.membership(NEW, A).unwrap().grants, BLIND);
    assert_eq!(repo.list(NEW, A), Err(Error::Refused));
    assert_eq!(
        repo.add_member(A_OWNER, A, NEW_MEM, NEW.0, ADMIN),
        Err(Error::Conflict)
    );
    assert_eq!(repo.change_member(A_OWNER, A, NEW_MEM, 1, READER), Ok(2));
    assert_eq!(
        repo.change_member(A_OWNER, A, NEW_MEM, 1, ADMIN),
        Err(Error::Conflict)
    );
    assert_eq!(repo.list(NEW, A).unwrap()[0].id, A_ITEM);
    assert_eq!(repo.list(NEW, B), Err(Error::Refused));
    assert_eq!(repo.list(NEW, A_OTHER), Err(Error::Refused));
    assert_eq!(repo.membership(B_READER, B).unwrap().revision, 1);
    assert_eq!(repo.list(B_READER, B).unwrap()[0].id, B_ITEM);
    assert_eq!(repo.membership(A_OWNER, A_OTHER).unwrap().revision, 1);
}

#[test]
fn second_administrator_can_take_over_without_an_implicit_catalog_grant() {
    let mut fixture = Fixture::new();
    let repo = &mut fixture.repo;
    let admin_only = Grants {
        read_catalog: false,
        ..ADMIN
    };
    // A reused foreign membership ID is not a global collision oracle:
    // the local fixture hosts separate tenant/workspace identifiers.
    repo.add_member(A_OWNER, A, B_READER_MEM, NEW.0, admin_only)
        .unwrap();
    assert_eq!(repo.membership(NEW, A).unwrap().grants, admin_only);
    assert_eq!(repo.list(NEW, A), Err(Error::Refused));
    assert_eq!(
        repo.change_member(A_OWNER, A, A_OWNER_MEM, 1, REVOKED),
        Ok(2)
    );
    assert_eq!(
        repo.change_member(A_OWNER, A, A_READER_MEM, 1, REVOKED),
        Err(Error::Refused)
    );
    assert_eq!(
        repo.change_member(NEW, A, B_READER_MEM, 1, READER),
        Err(Error::Refused)
    );
    assert_eq!(repo.change_member(NEW, A, A_READER_MEM, 1, BLIND), Ok(2));
    assert_eq!(repo.list(A_READER, A), Err(Error::Refused));
    assert_eq!(repo.membership(B_READER, B).unwrap().grants, READER);
    assert_eq!(repo.list(B_READER, B).unwrap()[0].id, B_ITEM);
    assert_eq!(
        repo.change_member(NEW, B, B_READER_MEM, 1, REVOKED),
        Err(Error::Refused)
    );
}

#[test]
fn revocation_is_rechecked_across_connections_and_survives_restart() {
    let mut fixture = Fixture::new();
    let mut reader = Repository::open(&fixture.path).unwrap();
    let previously_verified = A_READER; // Same simulated authenticated subject.
    assert_eq!(reader.list(previously_verified, A).unwrap()[0].id, A_ITEM);
    assert_eq!(
        reader.membership(previously_verified, A).unwrap().revision,
        1
    );
    assert_eq!(
        fixture
            .repo
            .change_member(A_OWNER, A, A_READER_MEM, 1, REVOKED),
        Ok(2)
    );
    assert_eq!(
        reader.membership(previously_verified, A),
        Err(Error::Refused)
    );
    assert_eq!(reader.list(previously_verified, A), Err(Error::Refused));
    assert_eq!(
        reader.item(previously_verified, A, A_ITEM),
        Err(Error::Refused)
    );
    assert_eq!(reader.list(B_READER, B).unwrap()[0].id, B_ITEM);
    drop(reader);
    drop(fixture.repo);
    let mut reopened = Repository::open(&fixture.path).unwrap();
    assert_eq!(reopened.list(previously_verified, A), Err(Error::Refused));
    assert_eq!(
        reopened.change_member(A_OWNER, A, A_READER_MEM, 1, READER),
        Err(Error::Conflict)
    );
    assert_eq!(
        reopened.change_member(A_OWNER, A, A_READER_MEM, 2, READER),
        Ok(3)
    );
    assert_eq!(
        reopened
            .membership(previously_verified, A)
            .unwrap()
            .revision,
        3
    );
    assert_eq!(reopened.list(previously_verified, A).unwrap()[0].id, A_ITEM);
}

#[test]
fn competing_membership_updates_cannot_both_commit() {
    let fixture = Fixture::new();
    let mut first = Repository::open(&fixture.path).unwrap();
    let mut second = Repository::open(&fixture.path).unwrap();
    let ready = Arc::new(Barrier::new(2));
    let other_ready = ready.clone();
    let a = thread::spawn(move || {
        ready.wait();
        first.change_member(A_OWNER, A, A_READER_MEM, 1, BLIND)
    });
    let b = thread::spawn(move || {
        other_ready.wait();
        second.change_member(A_OWNER, A, A_READER_MEM, 1, REVOKED)
    });
    let results = [a.join().unwrap(), b.join().unwrap()];
    assert_eq!(results.iter().filter(|r| **r == Ok(2)).count(), 1);
    assert_eq!(
        results
            .iter()
            .filter(|r| **r == Err(Error::Conflict))
            .count(),
        1
    );
    let mut reopened = Repository::open(&fixture.path).unwrap();
    assert_eq!(reopened.list(A_READER, A), Err(Error::Refused));
    assert_eq!(
        reopened.change_member(A_OWNER, A, A_READER_MEM, 1, READER),
        Err(Error::Conflict)
    );
    assert_eq!(
        reopened.change_member(A_OWNER, A, A_READER_MEM, 2, READER),
        Ok(3)
    );
    assert_eq!(reopened.list(A_READER, A).unwrap()[0].id, A_ITEM);
    assert_eq!(reopened.list(B_READER, B).unwrap()[0].id, B_ITEM);
}

#[test]
fn database_constraints_and_bound_reads_refuse_invalid_scope_and_overflow() {
    let mut fixture = Fixture::new();
    let repo = &mut fixture.repo;
    assert!(repo
        .db
        .execute(
            "INSERT INTO catalog VALUES(?1,?2,?3,'not allowed','1',?4,1)",
            params![A.tenant.0, B.workspace.0, [77u8; 16], "e".repeat(64)],
        )
        .is_err());
    assert!(repo
        .db
        .execute(
            "INSERT INTO catalog VALUES(?1,?2,?3,'same-skill','1.0.0',?4,1)",
            params![A.tenant.0, A.workspace.0, [78u8; 16], "f".repeat(64)],
        )
        .is_err());
    for id in 100u8..150 {
        repo.db
            .execute(
                "INSERT INTO catalog VALUES(?1,?2,?3,?4,'1',?5,1)",
                params![
                    A.tenant.0,
                    A.workspace.0,
                    [id; 16],
                    format!("fixture-{id}"),
                    "e".repeat(64)
                ],
            )
            .unwrap();
    }
    assert_eq!(repo.list(A_READER, A), Err(Error::Refused));
    assert_eq!(repo.item(A_READER, A, A_ITEM).unwrap().unwrap().id, A_ITEM);
    assert_eq!(repo.list(B_READER, B).unwrap()[0].id, B_ITEM);
}

#[test]
fn explicit_provision_is_private_and_missing_aliased_or_wrong_schema_store_is_refused() {
    let fixture = Fixture::new();
    let path = fixture.path.clone();
    drop(fixture.repo);
    let parent = path.parent().unwrap();
    let initial = fs::read(&path).unwrap();
    assert_eq!(
        fs::metadata(&path).unwrap().permissions().mode() & 0o777,
        0o600
    );
    let missing = parent.join("missing.sqlite3");
    assert!(matches!(
        Repository::open(&missing),
        Err(Error::InvalidStore)
    ));
    assert!(!missing.exists());
    let stale_sidecar = parent.join("missing.sqlite3-journal");
    fs::write(&stale_sidecar, b"disposable fixture").unwrap();
    assert!(matches!(
        Repository::provision(&missing),
        Err(Error::InvalidStore)
    ));
    assert!(!missing.exists());
    fs::remove_file(stale_sidecar).unwrap();
    assert!(matches!(
        Repository::provision(&path),
        Err(Error::InvalidStore)
    ));
    assert_eq!(fs::read(&path).unwrap(), initial);
    let alias = parent.join("alias");
    symlink(&path, &alias).unwrap();
    assert!(matches!(Repository::open(&alias), Err(Error::InvalidStore)));
    fs::remove_file(alias).unwrap();
    let hardlink = parent.join("hardlink");
    fs::hard_link(&path, &hardlink).unwrap();
    assert!(matches!(Repository::open(&path), Err(Error::InvalidStore)));
    fs::remove_file(hardlink).unwrap();
    fs::set_permissions(&path, fs::Permissions::from_mode(0o644)).unwrap();
    assert!(matches!(Repository::open(&path), Err(Error::InvalidStore)));
    fs::set_permissions(&path, fs::Permissions::from_mode(0o600)).unwrap();
    let unrelated = parent.join("unrelated.sqlite3");
    let db = rusqlite::Connection::open(&unrelated).unwrap();
    db.execute_batch("CREATE TABLE unrelated(id INTEGER)")
        .unwrap();
    drop(db);
    fs::set_permissions(&unrelated, fs::Permissions::from_mode(0o600)).unwrap();
    let unrelated_before = fs::read(&unrelated).unwrap();
    assert!(matches!(
        Repository::open(&unrelated),
        Err(Error::InvalidStore)
    ));
    assert_eq!(fs::read(&unrelated).unwrap(), unrelated_before);

    let db = rusqlite::Connection::open(&path).unwrap();
    db.execute_batch("CREATE TABLE unexpected(id INTEGER)")
        .unwrap();
    drop(db);
    assert!(matches!(Repository::open(&path), Err(Error::InvalidStore)));
}
