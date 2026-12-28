//! Shared synthetic SQLite identities for the marketplace test targets.
use super::authority::{
    Grants, MembershipId, PrincipalId, Scope, TenantId, VerifiedSubject, WorkspaceId,
};
use super::marketplace::*;
use rusqlite::params;
use std::{fs, os::unix::fs::PermissionsExt, path::PathBuf};

pub(super) const A: Scope = Scope {
    tenant: TenantId([1; 16]),
    workspace: WorkspaceId([11; 16]),
};
pub(super) const B: Scope = Scope {
    tenant: TenantId([2; 16]),
    workspace: WorkspaceId([21; 16]),
};
pub(super) const A_ADMIN: VerifiedSubject = VerifiedSubject(PrincipalId([31; 16]));
pub(super) const A_PUBLISHER: VerifiedSubject = VerifiedSubject(PrincipalId([32; 16]));
pub(super) const A_REVIEWER: VerifiedSubject = VerifiedSubject(PrincipalId([33; 16]));
pub(super) const A_READER: VerifiedSubject = VerifiedSubject(PrincipalId([34; 16]));
pub(super) const B_ADMIN: VerifiedSubject = VerifiedSubject(PrincipalId([35; 16]));
pub(super) const B_PUBLISHER: VerifiedSubject = VerifiedSubject(PrincipalId([36; 16]));
pub(super) const B_REVIEWER: VerifiedSubject = VerifiedSubject(PrincipalId([37; 16]));
pub(super) const B_READER: VerifiedSubject = VerifiedSubject(PrincipalId([38; 16]));
pub(super) const A_ADMIN_MEM: MembershipId = MembershipId([41; 16]);
pub(super) const A_PUBLISHER_MEM: MembershipId = MembershipId([42; 16]);
pub(super) const A_REVIEWER_MEM: MembershipId = MembershipId([43; 16]);
pub(super) const A_READER_MEM: MembershipId = MembershipId([44; 16]);
pub(super) const B_ADMIN_MEM: MembershipId = MembershipId([45; 16]);
pub(super) const B_PUBLISHER_MEM: MembershipId = MembershipId([46; 16]);
pub(super) const B_REVIEWER_MEM: MembershipId = MembershipId([47; 16]);
pub(super) const B_READER_MEM: MembershipId = MembershipId([48; 16]);
pub(super) const AP: PublisherId = PublisherId([51; 16]);
pub(super) const BP: PublisherId = PublisherId([52; 16]);
pub(super) const AP_SECOND: PublisherId = PublisherId([53; 16]);
pub(super) const ART_A: Artifact = Artifact {
    package: PackageId([61; 16]),
    revision: RevisionId([71; 16]),
    digest: [81; 32],
};
pub(super) const ART_B: Artifact = Artifact {
    package: PackageId([62; 16]),
    revision: RevisionId([72; 16]),
    digest: [82; 32],
};
pub(super) const ART_A2: Artifact = Artifact {
    revision: RevisionId([73; 16]),
    digest: [83; 32],
    ..ART_A
};
pub(super) const REVIEW_A: ReviewId = ReviewId([91; 16]);
pub(super) const REVIEW_B: ReviewId = ReviewId([92; 16]);
pub(super) const REVIEW_FRESH: ReviewId = ReviewId([93; 16]);
pub(super) const REVIEW_NEXT: ReviewId = ReviewId([94; 16]);

pub(super) const ADMIN: Grants = Grants {
    read_catalog: false,
    manage_members: true,
    active: true,
};
pub(super) const NO_CATALOG: Grants = Grants {
    read_catalog: false,
    manage_members: false,
    active: true,
};
pub(super) const READ: Grants = Grants {
    read_catalog: true,
    ..NO_CATALOG
};
pub(super) const REVOKED: Grants = Grants {
    active: false,
    ..NO_CATALOG
};

pub(super) const DECLARED: PermissionManifest = PermissionManifest {
    file_read: true,
    file_write: false,
    network: true,
    process: false,
};

pub(super) struct Fixture {
    _temp: tempfile::TempDir,
    pub(super) path: PathBuf,
    pub(super) market: Marketplace,
}

pub(super) fn sample(
    artifact: Artifact,
    publisher: PublisherId,
    version: Version,
) -> Submission<'static> {
    Submission {
        artifact,
        publisher,
        name: "same-skill",
        version,
        min_harness: Version(0, 3, 0),
        permissions: DECLARED,
    }
}

impl Fixture {
    pub(super) fn new() -> Self {
        let temp = tempfile::tempdir().unwrap();
        fs::set_permissions(temp.path(), fs::Permissions::from_mode(0o700)).unwrap();
        let path = temp
            .path()
            .canonicalize()
            .unwrap()
            .join("marketplace.sqlite3");
        let mut market = Marketplace::provision(&path).unwrap();
        // These records represent host-verified fixture identities, not user
        // self-registration or agent-authored publisher metadata.
        let tx = market.authority.db.transaction().unwrap();
        for scope in [A, B] {
            tx.execute("INSERT INTO tenants VALUES(?1)", [scope.tenant.0])
                .unwrap();
            tx.execute(
                "INSERT INTO workspaces VALUES(?1,?2)",
                params![scope.tenant.0, scope.workspace.0],
            )
            .unwrap();
        }
        for (scope, subject, member, grants) in [
            (A, A_ADMIN, A_ADMIN_MEM, ADMIN),
            (A, A_PUBLISHER, A_PUBLISHER_MEM, NO_CATALOG),
            (A, A_REVIEWER, A_REVIEWER_MEM, NO_CATALOG),
            (A, A_READER, A_READER_MEM, READ),
            (B, B_ADMIN, B_ADMIN_MEM, ADMIN),
            (B, B_PUBLISHER, B_PUBLISHER_MEM, NO_CATALOG),
            (B, B_REVIEWER, B_REVIEWER_MEM, NO_CATALOG),
            (B, B_READER, B_READER_MEM, READ),
        ] {
            tx.execute(
                "INSERT INTO principals VALUES(?1,?2)",
                params![scope.tenant.0, subject.0 .0],
            )
            .unwrap();
            tx.execute(
                "INSERT INTO memberships VALUES(?1,?2,?3,?4,1,?5,?6,?7)",
                params![
                    member.0,
                    scope.tenant.0,
                    scope.workspace.0,
                    subject.0 .0,
                    grants.active,
                    grants.read_catalog,
                    grants.manage_members
                ],
            )
            .unwrap();
        }
        for (scope, publisher, subject, member) in [
            (A, AP, A_PUBLISHER, A_PUBLISHER_MEM),
            (A, AP_SECOND, A_REVIEWER, A_REVIEWER_MEM),
            (B, BP, B_PUBLISHER, B_PUBLISHER_MEM),
        ] {
            tx.execute(
                "INSERT INTO publishers VALUES(?1,?2,?3)",
                params![publisher.0, scope.tenant.0, subject.0 .0],
            )
            .unwrap();
            tx.execute(
                "INSERT INTO publisher_bindings VALUES(?1,?2,?3,?4)",
                params![scope.tenant.0, scope.workspace.0, publisher.0, member.0],
            )
            .unwrap();
        }
        tx.commit().unwrap();
        Self {
            _temp: temp,
            path,
            market,
        }
    }

    pub(super) fn submit_both(&mut self) {
        self.market
            .submit(A_PUBLISHER, A, sample(ART_A, AP, Version(1, 0, 0)))
            .unwrap();
        self.market
            .submit(B_PUBLISHER, B, sample(ART_B, BP, Version(1, 0, 0)))
            .unwrap();
    }

    pub(super) fn grant_both(&mut self) {
        assert_eq!(
            self.market
                .reviewer_grant(A_ADMIN, A, A_REVIEWER_MEM, 0, true),
            Ok(1)
        );
        assert_eq!(
            self.market
                .reviewer_grant(B_ADMIN, B, B_REVIEWER_MEM, 0, true),
            Ok(1)
        );
    }
}
