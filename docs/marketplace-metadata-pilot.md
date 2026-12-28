# Skillstore marketplace metadata pilot

**Status: test-only SQLite domain fixture, not a marketplace service.**
This stacked experiment builds on [tenant authority #118](https://github.com/soulsteads/soulsteads-agent-skillstore/pull/118)
and the [multiuser design #117](https://github.com/soulsteads/soulsteads-agent-skillstore/pull/117).
Standalone and private team registries remain unchanged. No package content,
filesystem registry, provider, payment, install, execution, or public API is
used by the fixture.

## Run the fixture

From the Rust crate:

```bash
cargo test --locked --test marketplace_metadata --test tenant_authority_repository
```

The new integration target provisions its own private SQLite database with an
independent application ID (SKMP), exact schema version, and existing
test-only private-file checks. An SKTA authority-only database is not an
SKMP marketplace database; neither can open or migrate the other. Only the
new integration target compiles the marketplace module. The base authority
contract uses its unchanged schema and the original seven tests.

## What the repository proves

Host fixture setup admits synthetic tenants, workspaces, principals,
memberships and immutable publisher identities. A publisher is a distinct
identity bound to a tenant principal and explicitly assigned workspace
membership, not a label chosen by the submitter. The verified subject type
is an authentication boundary placeholder, not a login implementation.

| Record | Meaning in the pilot |
| --- | --- |
| Publisher / package | Immutable publisher identity and package name within the selected tenant/workspace. Another publisher cannot append to that package, even within the same tenant. |
| Revision | Typed revision identity, unique version, exact synthetic 32-byte digest, declared minimum harness version and explicit file-read/file-write/network/process permission manifest. Revision metadata is immutable through the repository. The fixture does not prove any real package bytes or actual compatibility. |
| Reviewer grant | A membership administrator may explicitly enable or revoke a review grant only for the selected scope. Each accepted change advances its generation. Membership management or catalogue read does not confer review authority. |
| Approval | A distinct reviewer approves one exact package/revision/digest. The decision records reviewer membership revision and reviewer grant generation. The publisher cannot approve their own revision, even if separately granted review authority. |
| Explicit publication | The current authorized publisher makes a separate team or public decision after the exact independent approval. The stored record binds the review, selected visibility, publisher identity and membership revision. Composite foreign keys also reject wrong-digest review and wrong-revision publication relationships. |

The fixture publishes **metadata only**. A submitted or merely approved
revision is not listed until its publisher makes an explicit publication
decision. Private/team listing always rechecks current tenant/workspace
membership and the catalogue-read grant in its read transaction. A separate
local public preview includes only revisions explicitly published with
public visibility and exposes no tenant membership, package path, bytes,
credentials or execution handle. Public preview never grants access to
a private catalogue. Two publishers may publish the same name and version
in different tenant scopes without conflating their identities.

Publication rechecks current publisher membership, current reviewer
membership revision and exact reviewer-grant generation within one write
transaction. Revocation and regrant never revive an earlier approval for
a fresh publication decision. A previously committed, valid publication
remains historical evidence; retraction, current abuse policy and public
listing lifecycle require a separately reviewed design. A private
publication is not consent to make it public.

All metadata is synthetic and bounded, and the declared permission flags
confer **no runtime permissions**. No artifact verifier, package file
reader or installer is connected to this database. The first public
preview is not an anonymous or internet-accessible API.

## Qualification and future implementation

The tests cover separate explicit team/public visibility, exact immutable
revision identity across versions, same-tenant publisher takeover refusal,
distinct reviewer/publisher authority, stale approval after reviewer grant
and membership revocation/regrant, tenant isolation, wrong relationship
foreign-key refusal, restart and private schema separation. The only
persistent files are disposable SQLite fixtures.

Later implementation must still qualify authenticated principals and
invitations; publisher enrollment and ownership transfer; immutable package
bytes, canonical digest/provenance and actual compatibility; independent
human review; intentionally opted-in public identity, listing uniqueness,
search and retraction; scoped audit/recovery and abuse controls; optional
PostgreSQL equivalence; and separately explicit local adoption with safe
rollback. A public item must not become an installed or executable skill
by discovery, review or catalogue selection. The reviewed-only MCP and
standalone local install contracts remain separate.
