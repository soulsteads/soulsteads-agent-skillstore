//! Synthetic marketplace metadata transitions. Test-only; never fetches,
//! stores, opens, executes or installs package bytes.
use super::authority::{
    Error, Membership, MembershipId, Repository, Result, Scope, VerifiedSubject,
};
use rusqlite::{params, Connection, OptionalExtension, TransactionBehavior};
use std::path::Path;

macro_rules! id {
    ($name:ident) => {
        #[derive(Clone, Copy, Debug, Eq, PartialEq)]
        pub(super) struct $name(pub(super) [u8; 16]);
    };
}
id!(PublisherId);
id!(PackageId);
id!(RevisionId);
id!(ReviewId);

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(super) struct Version(pub u16, pub u16, pub u16);
impl Version {
    fn text(self) -> String {
        format!("{}.{}.{}", self.0, self.1, self.2)
    }
}

/// Declared intent only; these fields confer no runtime permissions.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(super) struct PermissionManifest {
    pub file_read: bool,
    pub file_write: bool,
    pub network: bool,
    pub process: bool,
}
impl PermissionManifest {
    fn bits(self) -> u8 {
        u8::from(self.file_read)
            | (u8::from(self.file_write) << 1)
            | (u8::from(self.network) << 2)
            | (u8::from(self.process) << 3)
    }
    fn from_bits(bits: u8) -> rusqlite::Result<Self> {
        if bits > 15 {
            return Err(rusqlite::Error::InvalidQuery);
        }
        Ok(Self {
            file_read: bits & 1 != 0,
            file_write: bits & 2 != 0,
            network: bits & 4 != 0,
            process: bits & 8 != 0,
        })
    }
}

#[derive(Clone, Copy)]
pub(super) struct Artifact {
    pub package: PackageId,
    pub revision: RevisionId,
    pub digest: [u8; 32],
}

pub(super) struct Submission<'a> {
    pub artifact: Artifact,
    pub publisher: PublisherId,
    pub name: &'a str,
    pub version: Version,
    /// Synthetic declared minimum harness version, not runtime verification.
    pub min_harness: Version,
    pub permissions: PermissionManifest,
}
#[derive(Clone, Copy)]
pub(super) enum Visibility {
    Team,
    Public,
}
impl Visibility {
    fn key(self) -> &'static str {
        match self {
            Self::Team => "team",
            Self::Public => "public",
        }
    }
}

#[derive(Debug, Eq, PartialEq)]
pub(super) struct Metadata {
    pub publisher: PublisherId,
    pub package: PackageId,
    pub revision: RevisionId,
    pub name: String,
    pub version: String,
    pub digest: [u8; 32],
    pub min_harness: String,
    pub permissions: PermissionManifest,
}

const APP_ID: i64 = 0x534b4d50; // SKMP, not SKTA or SKAL.
const MAX_ITEMS: i64 = 50;
const SCHEMA: &str = "
CREATE TABLE publishers (
    id BLOB PRIMARY KEY NOT NULL CHECK(length(id)=16),
    tenant_id BLOB NOT NULL,
    principal_id BLOB NOT NULL,
    UNIQUE(tenant_id,id),
    UNIQUE(tenant_id,principal_id),
    FOREIGN KEY(tenant_id,principal_id) REFERENCES principals(tenant_id,id)
) STRICT;
CREATE TABLE publisher_bindings (
    tenant_id BLOB NOT NULL,
    workspace_id BLOB NOT NULL,
    publisher_id BLOB NOT NULL,
    membership_id BLOB NOT NULL,
    PRIMARY KEY(tenant_id,workspace_id,publisher_id),
    UNIQUE(tenant_id,workspace_id,publisher_id,membership_id),
    FOREIGN KEY(tenant_id,publisher_id) REFERENCES publishers(tenant_id,id),
    FOREIGN KEY(tenant_id,workspace_id,membership_id)
        REFERENCES memberships(tenant_id,workspace_id,id)
) STRICT;
CREATE TABLE marketplace_packages (
    tenant_id BLOB NOT NULL,
    workspace_id BLOB NOT NULL,
    id BLOB NOT NULL CHECK(length(id)=16),
    publisher_id BLOB NOT NULL,
    name TEXT NOT NULL CHECK(length(name) BETWEEN 1 AND 64),
    PRIMARY KEY(tenant_id,workspace_id,id),
    UNIQUE(tenant_id,workspace_id,publisher_id,name),
    UNIQUE(tenant_id,workspace_id,id,publisher_id),
    FOREIGN KEY(tenant_id,workspace_id,publisher_id)
        REFERENCES publisher_bindings(tenant_id,workspace_id,publisher_id)
) STRICT;
CREATE TABLE marketplace_revisions (
    tenant_id BLOB NOT NULL,
    workspace_id BLOB NOT NULL,
    package_id BLOB NOT NULL,
    id BLOB NOT NULL CHECK(length(id)=16),
    version TEXT NOT NULL CHECK(length(version) BETWEEN 1 AND 17),
    digest BLOB NOT NULL CHECK(length(digest)=32),
    min_harness TEXT NOT NULL CHECK(length(min_harness) BETWEEN 1 AND 17),
    permissions INTEGER NOT NULL CHECK(permissions BETWEEN 0 AND 15),
    PRIMARY KEY(tenant_id,workspace_id,package_id,id),
    UNIQUE(tenant_id,workspace_id,package_id,version),
    UNIQUE(tenant_id,workspace_id,package_id,id,digest),
    FOREIGN KEY(tenant_id,workspace_id,package_id)
        REFERENCES marketplace_packages(tenant_id,workspace_id,id)
) STRICT;
CREATE TABLE reviewer_grants (
    tenant_id BLOB NOT NULL,
    workspace_id BLOB NOT NULL,
    membership_id BLOB NOT NULL,
    generation INTEGER NOT NULL CHECK(generation>=1),
    enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
    PRIMARY KEY(tenant_id,workspace_id,membership_id),
    FOREIGN KEY(tenant_id,workspace_id,membership_id)
        REFERENCES memberships(tenant_id,workspace_id,id)
) STRICT;
CREATE TABLE marketplace_reviews (
    tenant_id BLOB NOT NULL,
    workspace_id BLOB NOT NULL,
    id BLOB NOT NULL CHECK(length(id)=16),
    package_id BLOB NOT NULL,
    revision_id BLOB NOT NULL,
    digest BLOB NOT NULL CHECK(length(digest)=32),
    reviewer_membership BLOB NOT NULL,
    membership_revision INTEGER NOT NULL CHECK(membership_revision>=1),
    grant_generation INTEGER NOT NULL CHECK(grant_generation>=1),
    PRIMARY KEY(tenant_id,workspace_id,id),
    UNIQUE(tenant_id,workspace_id,package_id,revision_id,id),
    FOREIGN KEY(tenant_id,workspace_id,package_id,revision_id,digest)
        REFERENCES marketplace_revisions(tenant_id,workspace_id,package_id,id,digest),
    FOREIGN KEY(tenant_id,workspace_id,reviewer_membership)
        REFERENCES reviewer_grants(tenant_id,workspace_id,membership_id)
) STRICT;
CREATE TABLE marketplace_publications (
    tenant_id BLOB NOT NULL,
    workspace_id BLOB NOT NULL,
    package_id BLOB NOT NULL,
    revision_id BLOB NOT NULL,
    visibility TEXT NOT NULL CHECK(visibility IN ('team','public')),
    review_id BLOB NOT NULL,
    publisher_id BLOB NOT NULL,
    publisher_membership BLOB NOT NULL,
    publisher_membership_revision INTEGER NOT NULL CHECK(publisher_membership_revision>=1),
    PRIMARY KEY(tenant_id,workspace_id,package_id,revision_id,visibility),
    FOREIGN KEY(tenant_id,workspace_id,package_id,revision_id,review_id)
        REFERENCES marketplace_reviews(tenant_id,workspace_id,package_id,revision_id,id),
    FOREIGN KEY(tenant_id,workspace_id,package_id,publisher_id)
        REFERENCES marketplace_packages(tenant_id,workspace_id,id,publisher_id),
    FOREIGN KEY(tenant_id,workspace_id,publisher_id,publisher_membership)
        REFERENCES publisher_bindings(tenant_id,workspace_id,publisher_id,membership_id)
) STRICT;
";

pub(super) struct Marketplace {
    // Host fixture setup seeds authority and publisher identity in this
    // isolated file only. No user-facing or package-data interface.
    pub(super) authority: Repository,
}

fn admitted_publisher(
    db: &Connection,
    subject: VerifiedSubject,
    scope: Scope,
    publisher: PublisherId,
) -> Result<Membership> {
    let member = Repository::member(db, subject, scope)?;
    let admitted: bool = db.query_row(
        "SELECT EXISTS(SELECT 1 FROM publisher_bindings AS b
          JOIN publishers AS p ON p.tenant_id=b.tenant_id AND p.id=b.publisher_id
          WHERE b.tenant_id=?1 AND b.workspace_id=?2 AND b.publisher_id=?3
          AND b.membership_id=?4 AND p.principal_id=?5)",
        params![
            scope.tenant.0,
            scope.workspace.0,
            publisher.0,
            member.id.0,
            subject.0 .0
        ],
        |r| r.get(0),
    )?;
    if admitted {
        Ok(member)
    } else {
        Err(Error::Refused)
    }
}

fn publisher_of(
    db: &Connection,
    scope: Scope,
    artifact: Artifact,
) -> Result<(PublisherId, [u8; 16])> {
    db.query_row(
        "SELECT p.id,p.principal_id FROM marketplace_revisions AS r
          JOIN marketplace_packages AS k ON k.tenant_id=r.tenant_id
          AND k.workspace_id=r.workspace_id AND k.id=r.package_id
          JOIN publishers AS p ON p.tenant_id=k.tenant_id AND p.id=k.publisher_id
          WHERE r.tenant_id=?1 AND r.workspace_id=?2 AND r.package_id=?3
          AND r.id=?4 AND r.digest=?5",
        params![
            scope.tenant.0,
            scope.workspace.0,
            artifact.package.0,
            artifact.revision.0,
            artifact.digest
        ],
        |r| Ok((PublisherId(fixed(r, 0)?), fixed(r, 1)?)),
    )
    .optional()?
    .ok_or(Error::Refused)
}

fn fixed<const N: usize>(row: &rusqlite::Row<'_>, column: usize) -> rusqlite::Result<[u8; N]> {
    row.get::<_, Vec<u8>>(column)?
        .try_into()
        .map_err(|_| rusqlite::Error::InvalidQuery)
}

fn metadata(row: &rusqlite::Row<'_>) -> rusqlite::Result<Metadata> {
    Ok(Metadata {
        publisher: PublisherId(fixed(row, 0)?),
        package: PackageId(fixed(row, 1)?),
        revision: RevisionId(fixed(row, 2)?),
        name: row.get(3)?,
        version: row.get(4)?,
        digest: fixed(row, 5)?,
        min_harness: row.get(6)?,
        permissions: PermissionManifest::from_bits(row.get(7)?)?,
    })
}

fn valid_name(name: &str) -> bool {
    (1..=64).contains(&name.len())
        && name.as_bytes()[0].is_ascii_alphanumeric()
        && name
            .bytes()
            .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || matches!(b, b'-' | b'_'))
}

impl Marketplace {
    pub(super) fn provision(path: &Path) -> Result<Self> {
        Ok(Self {
            authority: Repository::provision_variant(path, APP_ID, SCHEMA)?,
        })
    }
    pub(super) fn open(path: &Path) -> Result<Self> {
        Ok(Self {
            authority: Repository::open_variant(path, APP_ID, SCHEMA)?,
        })
    }

    pub(super) fn submit(
        &mut self,
        subject: VerifiedSubject,
        scope: Scope,
        submission: Submission<'_>,
    ) -> Result<()> {
        if !valid_name(submission.name) {
            return Err(Error::Refused);
        }
        let tx = self
            .authority
            .db
            .transaction_with_behavior(TransactionBehavior::Immediate)?;
        admitted_publisher(&tx, subject, scope, submission.publisher)?;
        let a = submission.artifact;
        tx.execute(
            "INSERT INTO marketplace_packages VALUES(?1,?2,?3,?4,?5) ON CONFLICT DO NOTHING",
            params![
                scope.tenant.0,
                scope.workspace.0,
                a.package.0,
                submission.publisher.0,
                submission.name
            ],
        )?;
        // An existing immutable package must belong to the same publisher
        // and exact name; appending a revision cannot reassign it.
        let matches: bool = tx.query_row(
            "SELECT EXISTS(SELECT 1 FROM marketplace_packages
             WHERE tenant_id=?1 AND workspace_id=?2 AND id=?3 AND publisher_id=?4 AND name=?5)",
            params![
                scope.tenant.0,
                scope.workspace.0,
                a.package.0,
                submission.publisher.0,
                submission.name
            ],
            |r| r.get(0),
        )?;
        if !matches {
            return Err(Error::Refused);
        }
        let inserted = tx.execute(
            "INSERT INTO marketplace_revisions VALUES(?1,?2,?3,?4,?5,?6,?7,?8)
             ON CONFLICT DO NOTHING",
            params![
                scope.tenant.0,
                scope.workspace.0,
                a.package.0,
                a.revision.0,
                submission.version.text(),
                a.digest,
                submission.min_harness.text(),
                submission.permissions.bits()
            ],
        )?;
        if inserted != 1 {
            return Err(Error::Conflict);
        }
        tx.commit()?;
        Ok(())
    }

    /// A distinct explicit review grant; membership administration does not
    /// itself confer review authority. Every change increments generation.
    pub(super) fn reviewer_grant(
        &mut self,
        admin: VerifiedSubject,
        scope: Scope,
        membership: MembershipId,
        expected: i64,
        enabled: bool,
    ) -> Result<i64> {
        let tx = self
            .authority
            .db
            .transaction_with_behavior(TransactionBehavior::Immediate)?;
        if !Repository::member(&tx, admin, scope)?.grants.manage_members {
            return Err(Error::Refused);
        }
        let active: Option<bool> = tx
            .query_row(
                "SELECT active FROM memberships
             WHERE tenant_id=?1 AND workspace_id=?2 AND id=?3",
                params![scope.tenant.0, scope.workspace.0, membership.0],
                |r| r.get(0),
            )
            .optional()?;
        // Disabling a grant is allowed for an inactive local membership;
        // enabling requires the membership to be currently active.
        if active.is_none() || (enabled && active != Some(true)) {
            return Err(Error::Refused);
        }
        let current: Option<i64> = tx
            .query_row(
                "SELECT generation FROM reviewer_grants
             WHERE tenant_id=?1 AND workspace_id=?2 AND membership_id=?3",
                params![scope.tenant.0, scope.workspace.0, membership.0],
                |r| r.get(0),
            )
            .optional()?;
        if current.unwrap_or(0) != expected {
            return Err(Error::Conflict);
        }
        let generation = expected.checked_add(1).ok_or(Error::Conflict)?;
        tx.execute(
            "INSERT INTO reviewer_grants VALUES(?1,?2,?3,?4,?5)
             ON CONFLICT(tenant_id,workspace_id,membership_id) DO UPDATE SET
             generation=excluded.generation,enabled=excluded.enabled",
            params![
                scope.tenant.0,
                scope.workspace.0,
                membership.0,
                generation,
                enabled
            ],
        )?;
        tx.commit()?;
        Ok(generation)
    }

    pub(super) fn approve(
        &mut self,
        reviewer: VerifiedSubject,
        scope: Scope,
        artifact: Artifact,
        approval: ReviewId,
    ) -> Result<()> {
        let tx = self
            .authority
            .db
            .transaction_with_behavior(TransactionBehavior::Immediate)?;
        let member = Repository::member(&tx, reviewer, scope)?;
        let (_, publisher_principal) = publisher_of(&tx, scope, artifact)?;
        if publisher_principal == reviewer.0 .0 {
            return Err(Error::Refused);
        }
        let generation: i64 = tx
            .query_row(
                "SELECT generation FROM reviewer_grants
             WHERE tenant_id=?1 AND workspace_id=?2 AND membership_id=?3 AND enabled=1",
                params![scope.tenant.0, scope.workspace.0, member.id.0],
                |r| r.get(0),
            )
            .optional()?
            .ok_or(Error::Refused)?;
        let inserted = tx.execute(
            "INSERT INTO marketplace_reviews VALUES(?1,?2,?3,?4,?5,?6,?7,?8,?9)
             ON CONFLICT DO NOTHING",
            params![
                scope.tenant.0,
                scope.workspace.0,
                approval.0,
                artifact.package.0,
                artifact.revision.0,
                artifact.digest,
                member.id.0,
                member.revision,
                generation
            ],
        )?;
        if inserted != 1 {
            return Err(Error::Conflict);
        }
        tx.commit()?;
        Ok(())
    }

    pub(super) fn publish(
        &mut self,
        subject: VerifiedSubject,
        scope: Scope,
        artifact: Artifact,
        approval: ReviewId,
        visibility: Visibility,
    ) -> Result<()> {
        let tx = self
            .authority
            .db
            .transaction_with_behavior(TransactionBehavior::Immediate)?;
        let (publisher, principal) = publisher_of(&tx, scope, artifact)?;
        let member = admitted_publisher(&tx, subject, scope, publisher)?;
        // Recheck the exact artifact decision, current reviewer membership
        // revision, and independently granted generation in this write tx.
        let review_valid: bool = tx.query_row(
            "SELECT EXISTS(SELECT 1 FROM marketplace_reviews AS r
              JOIN reviewer_grants AS g ON g.tenant_id=r.tenant_id
               AND g.workspace_id=r.workspace_id AND g.membership_id=r.reviewer_membership
              JOIN memberships AS m ON m.tenant_id=r.tenant_id
               AND m.workspace_id=r.workspace_id AND m.id=r.reviewer_membership
              WHERE r.tenant_id=?1 AND r.workspace_id=?2 AND r.package_id=?3
               AND r.revision_id=?4 AND r.digest=?5 AND r.id=?6
               AND g.enabled=1 AND g.generation=r.grant_generation
               AND m.active=1 AND m.revision=r.membership_revision AND m.principal_id<>?7)",
            params![
                scope.tenant.0,
                scope.workspace.0,
                artifact.package.0,
                artifact.revision.0,
                artifact.digest,
                approval.0,
                principal
            ],
            |r| r.get(0),
        )?;
        if !review_valid {
            return Err(Error::Refused);
        }
        let inserted = tx.execute(
            "INSERT INTO marketplace_publications VALUES(?1,?2,?3,?4,?5,?6,?7,?8,?9)
             ON CONFLICT DO NOTHING",
            params![
                scope.tenant.0,
                scope.workspace.0,
                artifact.package.0,
                artifact.revision.0,
                visibility.key(),
                approval.0,
                publisher.0,
                member.id.0,
                member.revision,
            ],
        )?;
        if inserted != 1 {
            return Err(Error::Conflict);
        }
        tx.commit()?;
        Ok(())
    }

    pub(super) fn team_catalog(
        &mut self,
        subject: VerifiedSubject,
        scope: Scope,
    ) -> Result<Vec<Metadata>> {
        let tx = self.authority.db.transaction()?;
        if !Repository::member(&tx, subject, scope)?.grants.read_catalog {
            return Err(Error::Refused);
        }
        let items = {
            let mut stmt = tx.prepare(
                "SELECT k.publisher_id,k.id,r.id,k.name,r.version,r.digest,r.min_harness,r.permissions
                 FROM marketplace_revisions AS r JOIN marketplace_packages AS k
                 ON k.tenant_id=r.tenant_id AND k.workspace_id=r.workspace_id AND k.id=r.package_id
                 WHERE r.tenant_id=?1 AND r.workspace_id=?2 AND EXISTS(
                   SELECT 1 FROM marketplace_publications AS p
                   WHERE p.tenant_id=r.tenant_id AND p.workspace_id=r.workspace_id
                     AND p.package_id=r.package_id AND p.revision_id=r.id)
                 ORDER BY k.publisher_id,k.name,r.version,k.id,r.id LIMIT ?3",
            )?;
            let rows = stmt.query_map(
                params![scope.tenant.0, scope.workspace.0, MAX_ITEMS + 1],
                metadata,
            )?;
            rows.collect::<rusqlite::Result<Vec<_>>>()?
        };
        if items.len() as i64 > MAX_ITEMS {
            return Err(Error::Refused);
        }
        tx.commit()?;
        Ok(items)
    }

    /// Deliberately separate local preview, not a network/public endpoint.
    /// Only metadata explicitly published as public is projected. There is
    /// no package, registry, install, execution or tenant-membership handle.
    pub(super) fn public_preview(&mut self) -> Result<Vec<Metadata>> {
        let tx = self.authority.db.transaction()?;
        let items = {
            let mut stmt = tx.prepare(
                "SELECT k.publisher_id,k.id,r.id,k.name,r.version,r.digest,r.min_harness,r.permissions
                 FROM marketplace_publications AS p JOIN marketplace_revisions AS r
                 ON r.tenant_id=p.tenant_id AND r.workspace_id=p.workspace_id
                    AND r.package_id=p.package_id AND r.id=p.revision_id
                 JOIN marketplace_packages AS k ON k.tenant_id=r.tenant_id
                   AND k.workspace_id=r.workspace_id AND k.id=r.package_id
                 WHERE p.visibility='public'
                 ORDER BY k.publisher_id,k.name,r.version,k.id,r.id LIMIT ?1",
            )?;
            let rows = stmt.query_map([MAX_ITEMS + 1], metadata)?;
            rows.collect::<rusqlite::Result<Vec<_>>>()?
        };
        if items.len() as i64 > MAX_ITEMS {
            return Err(Error::Refused);
        }
        tx.commit()?;
        Ok(items)
    }
}

/// A test-router session is bound to the current membership and review grant.
/// It is not a product credential, authorization token or durable session.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(super) struct SessionStamp {
    membership: MembershipId,
    revision: i64,
    review_grant: Option<(i64, bool)>,
}

#[derive(Debug, Eq, PartialEq)]
pub(super) struct PublicationEvidence {
    pub visibility: String,
    pub reviewed_digest: [u8; 32],
    pub publisher: PublisherId,
}

#[derive(Debug, Eq, PartialEq)]
pub(super) struct Detail {
    pub metadata: Metadata,
    pub publications: Vec<PublicationEvidence>,
}

// Exact joined publication and approval readback. Do not return private
// reviewer membership, grant generation, tenant or workspace identifiers.
const DETAIL_SELECT: &str = "
SELECT k.publisher_id,k.id,r.id,k.name,r.version,r.digest,r.min_harness,r.permissions,
       p.visibility,a.digest,p.publisher_id,m.principal_id<>u.principal_id
FROM marketplace_publications AS p
JOIN marketplace_revisions AS r ON r.tenant_id=p.tenant_id
 AND r.workspace_id=p.workspace_id AND r.package_id=p.package_id AND r.id=p.revision_id
JOIN marketplace_packages AS k ON k.tenant_id=r.tenant_id
 AND k.workspace_id=r.workspace_id AND k.id=r.package_id
JOIN marketplace_reviews AS a ON a.tenant_id=p.tenant_id
 AND a.workspace_id=p.workspace_id AND a.package_id=p.package_id
 AND a.revision_id=p.revision_id AND a.id=p.review_id
JOIN memberships AS m ON m.tenant_id=a.tenant_id
 AND m.workspace_id=a.workspace_id AND m.id=a.reviewer_membership
JOIN publishers AS u ON u.tenant_id=k.tenant_id AND u.id=k.publisher_id
";

fn detail_rows(
    db: &Connection,
    pred: &str,
    bindings: impl rusqlite::Params,
) -> Result<Option<Detail>> {
    // pred is one of two fixed internal query suffixes, never user input.
    let sql = format!("{DETAIL_SELECT}{pred} ORDER BY p.visibility LIMIT 3");
    let mut stmt = db.prepare(&sql)?;
    let rows = stmt.query_map(bindings, |row| {
        let meta = metadata(row)?;
        let evidence = PublicationEvidence {
            visibility: row.get(8)?,
            reviewed_digest: fixed(row, 9)?,
            publisher: PublisherId(fixed(row, 10)?),
        };
        let independent: bool = row.get(11)?;
        Ok((meta, evidence, independent))
    })?;
    let mut detail: Option<Detail> = None;
    for row in rows {
        let (meta, evidence, independent) = row?;
        if !independent
            || evidence.reviewed_digest != meta.digest
            || evidence.publisher != meta.publisher
            || !matches!(evidence.visibility.as_str(), "team" | "public")
        {
            return Err(Error::Storage);
        }
        match &mut detail {
            Some(existing) => {
                // A public selector may be ambiguous across workspaces.
                // Never collapse multiple matching public records.
                if existing.metadata != meta
                    || existing
                        .publications
                        .iter()
                        .any(|p| p.visibility == evidence.visibility)
                {
                    return Err(Error::Refused);
                }
                existing.publications.push(evidence);
            }
            None => {
                detail = Some(Detail {
                    metadata: meta,
                    publications: vec![evidence],
                });
            }
        }
    }
    Ok(detail)
}

impl Marketplace {
    pub(super) fn session_stamp(
        &mut self,
        subject: VerifiedSubject,
        scope: Scope,
    ) -> Result<SessionStamp> {
        let tx = self.authority.db.transaction()?;
        let member = Repository::member(&tx, subject, scope)?;
        let review_grant = tx
            .query_row(
                "SELECT generation,enabled FROM reviewer_grants
             WHERE tenant_id=?1 AND workspace_id=?2 AND membership_id=?3",
                params![scope.tenant.0, scope.workspace.0, member.id.0],
                |r| Ok((r.get(0)?, r.get(1)?)),
            )
            .optional()?;
        tx.commit()?;
        Ok(SessionStamp {
            membership: member.id,
            revision: member.revision,
            review_grant,
        })
    }

    pub(super) fn team_detail(
        &mut self,
        subject: VerifiedSubject,
        scope: Scope,
        package: PackageId,
        revision: RevisionId,
    ) -> Result<Option<Detail>> {
        let tx = self.authority.db.transaction()?;
        if !Repository::member(&tx, subject, scope)?.grants.read_catalog {
            return Err(Error::Refused);
        }
        let detail = detail_rows(
            &tx,
            "WHERE p.tenant_id=?1 AND p.workspace_id=?2 AND p.package_id=?3 AND p.revision_id=?4",
            params![scope.tenant.0, scope.workspace.0, package.0, revision.0],
        )?;
        tx.commit()?;
        Ok(detail)
    }

    pub(super) fn public_detail(
        &mut self,
        publisher: PublisherId,
        package: PackageId,
        revision: RevisionId,
    ) -> Result<Option<Detail>> {
        let tx = self.authority.db.transaction()?;
        let detail = detail_rows(
            &tx,
            "WHERE p.visibility='public' AND k.publisher_id=?1 AND p.package_id=?2 AND p.revision_id=?3",
            params![publisher.0, package.0, revision.0],
        )?;
        tx.commit()?;
        Ok(detail)
    }
}
