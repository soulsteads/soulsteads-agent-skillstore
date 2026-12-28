# Marketplace HTTP user-flow fixture

**Status: test-only transport integration, not a shipped marketplace or UI.**
This stacks on the [SQLite marketplace metadata pilot #119](https://github.com/soulsteads/soulsteads-agent-skillstore/pull/119)
and [tenant authority pilot #118](https://github.com/soulsteads/soulsteads-agent-skillstore/pull/118).
The existing standalone Skillstore service, private registry, reviewed-only
MCP, local installation and release products remain unchanged.

## Run it

From the Rust crate:

```bash
cargo test --locked --test marketplace_http_flow --test marketplace_metadata --test tenant_authority_repository
```

This test target uses the existing Hyper HTTP/1 and reqwest libraries.
A test-only server listens on an operating-system-assigned port at literal
IPv4 loopback, and a direct, no-proxy, no-redirect client exercises it over
actual HTTP. The service dispatches to the actual bundled-SQLite marketplace
repository, with the same synthetic fixture as its existing domain tests.
There is no product listener registration, external gateway, browser,
provider, real registry, package file, payment or install/execute API.

The test host issues synthetic, random, process-local bearer sessions for
previously admitted Cedar and Maple team subjects. Only token digests and
server-selected subject/scope, named display identity and current
membership/review-grant stamps are held in memory. Session issuance is a
fixture operation, not a login endpoint or authentication claim. A caller
cannot choose their team or authority through the request. Every protected
request rechecks its session stamp and the repository independently checks
current scope and grants. Changed grant generation or membership revision
invalidates the old session, even after a grant is restored.

## What a user flow demonstrates

| Interaction | Actual fixture result |
| --- | --- |
| Two named team/publisher sessions | Cedar and Maple identify their respective named sessions. No session means no private catalogue. A publisher or reviewer without the separate read grant cannot browse the private catalogue merely because of their role. |
| Independent review | A reader, publisher reviewing their own item, or foreign-team reviewer is refused. An explicitly granted, distinct reviewer can approve one exact artifact revision and digest. Review alone does not make it visible. |
| Explicit team/private publication | The correct publisher publishes the approved revision to their team. Both teams have the same skill name and version but different publishers and digests; each catalogue returns its own metadata. |
| Version and provenance detail | The scoped detail is read from persisted package/revision/publication/review rows. It returns the version, synthetic digest, declared minimum harness version, declared permission flags, publisher, visibility, and matching independently reviewed digest. Foreign and unknown IDs give the same not-found response. |
| Separate public preview | A team-only published item is absent from public metadata and detail. The publisher must make a separate public decision; only the explicitly public item then appears, including its public provenance. Public preview does not grant private catalogue or package access. |
| Review grant revoke/regrant | The previous reviewer session is refused. A stale approval cannot support a new publication, even after the grant is re-enabled; a fresh host-issued reviewer session and new independent review are required. |
| Membership revoke/regrant | Changing the reviewer membership also invalidates the old session and approval. A removed reader loses private reads; a previously committed valid public publication remains public historical evidence. |

The fixture deliberately uses fixed local paths and bounded JSON request
bodies. Errors are status-only generic refusals with no credential, tenant
or package details; responses are marked no-store. All writes, including
the host-only fixture grant changes, are serialized with the same
in-process mutex; the repository verifies its authorization within
transactions. This establishes the single-process test contract, not a
distributed session/cache or concurrent external database writer contract.

The public projection does not return reviewer membership, grant generation,
tenant/workspace IDs, private publication evidence, credentials or package
bytes. The declared compatibility/permissions are metadata only, not proof
of a real package or permission to execute. Public identity uniqueness
across future publisher workspaces, actual login/invitation/logout/session
expiry and session storage, artifact verification, review/publisher
enrollment, search/pagination, retraction, UI/accessibility, PostgreSQL and
production backup/recovery all require separate qualification. No browser
or real marketplace deployment is represented by these HTTP tests.
