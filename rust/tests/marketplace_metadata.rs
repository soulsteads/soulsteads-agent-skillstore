//! Actual SQLite domain contract fixture; no public service or package
//! access. All subjects and publisher bindings are host-provisioned fixtures.
#![cfg(any(target_os = "linux", target_os = "macos"))]
#![forbid(unsafe_code)]

#[allow(dead_code)]
#[path = "support/tenant_authority.rs"]
mod authority;
#[allow(dead_code)]
#[path = "support/marketplace.rs"]
mod marketplace;

#[path = "support/marketplace_fixture.rs"]
mod fixtures;

use authority::{Error, MembershipId, Repository};
use fixtures::*;
use marketplace::*;
use rusqlite::params;
use std::fs;

fn assert_metadata(item: &Metadata, artifact: Artifact, publisher: PublisherId, version: &str) {
    assert_eq!(item.publisher, publisher);
    assert_eq!(item.package, artifact.package);
    assert_eq!(item.revision, artifact.revision);
    assert_eq!(item.digest, artifact.digest);
    assert_eq!(item.name, "same-skill");
    assert_eq!(item.version, version);
    assert_eq!(item.min_harness, "0.3.0");
    assert_eq!(item.permissions, DECLARED);
}

#[test]
fn independent_review_and_explicit_team_or_public_publication_are_separate() {
    let mut fixture = Fixture::new();
    fixture.submit_both();
    fixture.grant_both();
    let market = &mut fixture.market;
    assert!(market.team_catalog(A_READER, A).unwrap().is_empty());
    assert!(market.public_preview().unwrap().is_empty());
    assert_eq!(
        market.publish(A_PUBLISHER, A, ART_A, REVIEW_A, Visibility::Public),
        Err(Error::Refused)
    );
    market.approve(A_REVIEWER, A, ART_A, REVIEW_A).unwrap();
    market.approve(B_REVIEWER, B, ART_B, REVIEW_B).unwrap();
    assert!(market.team_catalog(A_READER, A).unwrap().is_empty());
    assert!(market.public_preview().unwrap().is_empty());
    market
        .publish(A_PUBLISHER, A, ART_A, REVIEW_A, Visibility::Team)
        .unwrap();
    market
        .publish(B_PUBLISHER, B, ART_B, REVIEW_B, Visibility::Team)
        .unwrap();
    let a = market.team_catalog(A_READER, A).unwrap();
    let b = market.team_catalog(B_READER, B).unwrap();
    assert_eq!(a.len(), 1);
    assert_eq!(b.len(), 1);
    assert_metadata(&a[0], ART_A, AP, "1.0.0");
    assert_metadata(&b[0], ART_B, BP, "1.0.0");
    assert_eq!(market.team_catalog(A_READER, B), Err(Error::Refused));
    assert_eq!(market.team_catalog(B_READER, A), Err(Error::Refused));
    assert_eq!(market.team_catalog(A_ADMIN, A), Err(Error::Refused));
    assert_eq!(market.team_catalog(A_PUBLISHER, A), Err(Error::Refused));
    assert!(market.public_preview().unwrap().is_empty());
    market
        .publish(A_PUBLISHER, A, ART_A, REVIEW_A, Visibility::Public)
        .unwrap();
    let public = market.public_preview().unwrap();
    assert_eq!(public.len(), 1);
    assert_metadata(&public[0], ART_A, AP, "1.0.0");
    assert_eq!(market.team_catalog(A_READER, A).unwrap().len(), 1);
    assert_eq!(
        market.publish(A_PUBLISHER, A, ART_A, REVIEW_A, Visibility::Public),
        Err(Error::Conflict)
    );
    // Independent public metadata projection is not a catalogue grant.
    assert_eq!(market.team_catalog(B_READER, A), Err(Error::Refused));
}

#[test]
fn exact_immutable_revision_and_distinct_reviewer_gate_publication() {
    let mut fixture = Fixture::new();
    fixture.submit_both();
    fixture.grant_both();
    let market = &mut fixture.market;
    let changed = Artifact {
        digest: [99; 32],
        ..ART_A
    };
    assert_eq!(
        market.submit(A_PUBLISHER, A, sample(changed, AP, Version(1, 0, 0))),
        Err(Error::Conflict)
    );
    let renamed = Submission {
        name: "different",
        ..sample(ART_A2, AP, Version(2, 0, 0))
    };
    assert_eq!(market.submit(A_PUBLISHER, A, renamed), Err(Error::Refused));
    market
        .submit(A_PUBLISHER, A, sample(ART_A2, AP, Version(2, 0, 0)))
        .unwrap();
    assert_eq!(
        market.approve(A_ADMIN, A, ART_A, REVIEW_A),
        Err(Error::Refused)
    );
    assert_eq!(
        market.reviewer_grant(A_ADMIN, A, A_PUBLISHER_MEM, 0, true),
        Ok(1)
    );
    assert_eq!(
        market.approve(A_PUBLISHER, A, ART_A, REVIEW_A),
        Err(Error::Refused)
    );
    assert_eq!(
        market.approve(A_REVIEWER, A, changed, REVIEW_A),
        Err(Error::Refused)
    );
    market.approve(A_REVIEWER, A, ART_A, REVIEW_A).unwrap();
    assert_eq!(
        market.approve(A_REVIEWER, A, ART_A, REVIEW_A),
        Err(Error::Conflict)
    );
    // A distinct, genuinely admitted same-tenant publisher cannot take
    // over the immutable identity of the original package.
    assert_eq!(
        market.submit(A_REVIEWER, A, sample(ART_A2, AP_SECOND, Version(2, 0, 0))),
        Err(Error::Refused)
    );
    // The database itself refuses a wrong digest review and mismatched
    // approved-revision publication, not just the typed application path.
    assert!(market
        .authority
        .db
        .execute(
            "INSERT INTO marketplace_reviews VALUES(?1,?2,?3,?4,?5,?6,?7,1,1)",
            params![
                A.tenant.0,
                A.workspace.0,
                [96u8; 16],
                ART_A.package.0,
                ART_A.revision.0,
                changed.digest,
                A_REVIEWER_MEM.0
            ],
        )
        .is_err());
    assert!(market
        .authority
        .db
        .execute(
            "INSERT INTO marketplace_publications VALUES(?1,?2,?3,?4,'public',?5,?6,?7,1)",
            params![
                A.tenant.0,
                A.workspace.0,
                ART_A2.package.0,
                ART_A2.revision.0,
                REVIEW_A.0,
                AP.0,
                A_PUBLISHER_MEM.0
            ],
        )
        .is_err());
    assert!(market.public_preview().unwrap().is_empty());
    assert_eq!(
        market.publish(A_REVIEWER, A, ART_A, REVIEW_A, Visibility::Public),
        Err(Error::Refused)
    );
    assert_eq!(
        market.publish(A_PUBLISHER, A, changed, REVIEW_A, Visibility::Public),
        Err(Error::Refused)
    );
    assert_eq!(
        market.publish(A_PUBLISHER, A, ART_A2, REVIEW_A, Visibility::Public),
        Err(Error::Refused)
    );
    market
        .publish(A_PUBLISHER, A, ART_A, REVIEW_A, Visibility::Public)
        .unwrap();
    let public = market.public_preview().unwrap();
    assert_eq!(public.len(), 1);
    assert_metadata(&public[0], ART_A, AP, "1.0.0");
    market.approve(A_REVIEWER, A, ART_A2, REVIEW_NEXT).unwrap();
    market
        .publish(A_PUBLISHER, A, ART_A2, REVIEW_NEXT, Visibility::Public)
        .unwrap();
    let public = market.public_preview().unwrap();
    assert_eq!(public.len(), 2);
    assert_metadata(&public[0], ART_A, AP, "1.0.0");
    assert_metadata(&public[1], ART_A2, AP, "2.0.0");
}

#[test]
fn reviewer_grant_and_membership_generations_fence_stale_decisions() {
    let mut fixture = Fixture::new();
    fixture.submit_both();
    fixture.grant_both();
    let market = &mut fixture.market;
    market.approve(A_REVIEWER, A, ART_A, REVIEW_A).unwrap();
    market
        .publish(A_PUBLISHER, A, ART_A, REVIEW_A, Visibility::Team)
        .unwrap();
    assert_eq!(
        market.reviewer_grant(A_ADMIN, A, A_REVIEWER_MEM, 1, false),
        Ok(2)
    );
    assert_eq!(
        market.approve(A_REVIEWER, A, ART_A, REVIEW_NEXT),
        Err(Error::Refused)
    );
    assert_eq!(
        market.publish(A_PUBLISHER, A, ART_A, REVIEW_A, Visibility::Public),
        Err(Error::Refused)
    );
    assert_eq!(
        market.reviewer_grant(A_ADMIN, A, A_REVIEWER_MEM, 1, true),
        Err(Error::Conflict)
    );
    assert_eq!(
        market.reviewer_grant(A_ADMIN, A, A_REVIEWER_MEM, 2, true),
        Ok(3)
    );
    assert_eq!(
        market.publish(A_PUBLISHER, A, ART_A, REVIEW_A, Visibility::Public),
        Err(Error::Refused)
    );
    market.approve(A_REVIEWER, A, ART_A, REVIEW_FRESH).unwrap();
    assert_eq!(
        market
            .authority
            .change_member(A_ADMIN, A, A_REVIEWER_MEM, 1, REVOKED),
        Ok(2)
    );
    assert_eq!(
        market.publish(A_PUBLISHER, A, ART_A, REVIEW_FRESH, Visibility::Public),
        Err(Error::Refused)
    );
    assert_eq!(
        market
            .authority
            .change_member(A_ADMIN, A, A_REVIEWER_MEM, 2, NO_CATALOG),
        Ok(3)
    );
    assert_eq!(
        market.publish(A_PUBLISHER, A, ART_A, REVIEW_FRESH, Visibility::Public),
        Err(Error::Refused)
    );
    assert!(market.public_preview().unwrap().is_empty());
    // Previously valid private publication is historical evidence, not a
    // permission to use the same stale review for a fresh public decision.
    assert_eq!(market.team_catalog(A_READER, A).unwrap().len(), 1);
    market.approve(A_REVIEWER, A, ART_A, REVIEW_NEXT).unwrap();
    market
        .publish(A_PUBLISHER, A, ART_A, REVIEW_NEXT, Visibility::Public)
        .unwrap();
    assert_eq!(market.public_preview().unwrap().len(), 1);
}

#[test]
fn tenant_admin_publisher_and_reviewer_authority_cannot_cross_scopes() {
    let mut fixture = Fixture::new();
    fixture.submit_both();
    fixture.grant_both();
    let market = &mut fixture.market;
    assert_eq!(
        market.reviewer_grant(A_ADMIN, B, B_REVIEWER_MEM, 1, false),
        Err(Error::Refused)
    );
    assert_eq!(
        market.reviewer_grant(A_ADMIN, A, B_REVIEWER_MEM, 0, true),
        Err(Error::Refused)
    );
    assert_eq!(
        market.reviewer_grant(A_ADMIN, A, MembershipId([99; 16]), 0, true),
        Err(Error::Refused)
    );
    assert_eq!(
        market.reviewer_grant(A_READER, A, A_READER_MEM, 0, true),
        Err(Error::Refused)
    );
    assert_eq!(
        market.submit(A_PUBLISHER, B, sample(ART_B, BP, Version(1, 0, 0))),
        Err(Error::Refused)
    );
    assert_eq!(
        market.submit(A_PUBLISHER, A, sample(ART_A, BP, Version(1, 0, 0))),
        Err(Error::Refused)
    );
    assert_eq!(
        market.approve(A_REVIEWER, B, ART_B, REVIEW_B),
        Err(Error::Refused)
    );
    assert_eq!(
        market.approve(A_REVIEWER, A, ART_B, REVIEW_B),
        Err(Error::Refused)
    );
    assert_eq!(
        market.approve(B_REVIEWER, A, ART_A, REVIEW_A),
        Err(Error::Refused)
    );
    market.approve(B_REVIEWER, B, ART_B, REVIEW_B).unwrap();
    assert_eq!(
        market.publish(A_PUBLISHER, A, ART_A, REVIEW_B, Visibility::Public),
        Err(Error::Refused)
    );
    assert_eq!(
        market.publish(A_PUBLISHER, B, ART_B, REVIEW_B, Visibility::Public),
        Err(Error::Refused)
    );
    market
        .publish(B_PUBLISHER, B, ART_B, REVIEW_B, Visibility::Team)
        .unwrap();
    assert!(market.team_catalog(A_READER, A).unwrap().is_empty());
    assert_metadata(
        &market.team_catalog(B_READER, B).unwrap()[0],
        ART_B,
        BP,
        "1.0.0",
    );
    assert!(market.public_preview().unwrap().is_empty());
}

#[test]
fn separate_schema_reopen_retains_only_qualified_metadata_and_current_read_grants() {
    let mut fixture = Fixture::new();
    fixture.submit_both();
    fixture.grant_both();
    fixture
        .market
        .approve(A_REVIEWER, A, ART_A, REVIEW_A)
        .unwrap();
    fixture
        .market
        .publish(A_PUBLISHER, A, ART_A, REVIEW_A, Visibility::Public)
        .unwrap();
    fixture
        .market
        .approve(B_REVIEWER, B, ART_B, REVIEW_B)
        .unwrap();
    fixture
        .market
        .publish(B_PUBLISHER, B, ART_B, REVIEW_B, Visibility::Team)
        .unwrap();
    drop(fixture.market);
    let mut market = Marketplace::open(&fixture.path).unwrap();
    assert_metadata(&market.public_preview().unwrap()[0], ART_A, AP, "1.0.0");
    assert_eq!(market.public_preview().unwrap().len(), 1);
    assert_metadata(
        &market.team_catalog(B_READER, B).unwrap()[0],
        ART_B,
        BP,
        "1.0.0",
    );
    assert_eq!(
        market
            .authority
            .change_member(B_ADMIN, B, B_READER_MEM, 1, REVOKED),
        Ok(2)
    );
    assert_eq!(market.team_catalog(B_READER, B), Err(Error::Refused));
    drop(market);
    let parent = fixture.path.parent().unwrap();
    let original = fs::read(&fixture.path).unwrap();
    assert!(matches!(
        Repository::open(&fixture.path),
        Err(Error::InvalidStore)
    ));
    assert_eq!(fs::read(&fixture.path).unwrap(), original);
    let old = parent.join("authority.sqlite3");
    drop(Repository::provision(&old).unwrap());
    let before = fs::read(&old).unwrap();
    assert!(matches!(Marketplace::open(&old), Err(Error::InvalidStore)));
    assert_eq!(fs::read(&old).unwrap(), before);
    let missing = parent.join("missing.sqlite3");
    assert!(matches!(
        Marketplace::open(&missing),
        Err(Error::InvalidStore)
    ));
    assert!(!missing.exists());
    let mut files = fs::read_dir(parent)
        .unwrap()
        .map(|e| e.unwrap().file_name())
        .collect::<Vec<_>>();
    files.sort();
    assert_eq!(
        files,
        ["authority.sqlite3", "marketplace.sqlite3"]
            .into_iter()
            .map(std::ffi::OsString::from)
            .collect::<Vec<_>>()
    );
}
