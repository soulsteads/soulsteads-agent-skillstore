# Skillstore tenant authority SQLite pilot

**Status: internal integration-test prototype, not a product feature.** This
test-only repository is a prerequisite for the SQLite-first multiuser design
in [proposal #117](https://github.com/soulsteads/soulsteads-agent-skillstore/pull/117).
It is not reachable from Skillstore CLI, HTTP, MCP, UI, package registry or
installer. The existing standalone Python/Rust registry and local adoption
behavior remain unchanged.

## Run the pilot

From the repository's Rust crate:

```bash
cargo test --locked --test tenant_authority_repository
```

The tests compile an isolated authority repository under
`rust/tests/support/tenant_authority.rs` against the already locked bundled
rusqlite dependency. Each fixture explicitly provisions its own private
SQLite database in a disposable directory. It contains only synthetic IDs,
grants and catalogue metadata (same skill/version names across workspaces).
There are no live registry roots, package trees, credentials, provider
traffic, review/publish actions or local target receipts.

## Contract represented by the fixture

- Tenant/workspace scope is part of every membership/catalogue lookup and
  foreign key. Principal and membership IDs are typed; a subject represents
  verified identity supplied by the fixture, not a string asserted by a
  request. A future service must independently authenticate and bind the
  subject to current membership.
- Prior tenant-principal admission is explicitly seeded by host fixture
  setup; an owner can only grant workspace membership to an already admitted
  principal of that tenant. Membership administration is a grant, not an
  implicit catalogue-read or review permission. Removing or disabling the
  last active membership administrator of a workspace is refused.
- A read resolves current active membership and catalogue grant in the
  same transaction snapshot as the reviewed metadata query. No reusable
  authorization proof is minted. Subsequent reads recheck membership;
  revocation cannot be bypassed by reusing the same verified subject.
- Changes use an immediate transaction and expected membership revision,
  including current administrator permission and last-admin protection.
  A stale expected revision returns a conflict. Duplicate membership IDs
  are tenant/workspace qualified, so a global foreign ID collision is not
  an authority or discovery mechanism.
- Only reviewed metadata (bounded name, version and logical digest) is
  returned. A foreign or unknown item in an authorized scope returns no
  item. Unreviewed entries are omitted. A list exceeding its fixed bound is
  refused rather than silently truncated; pagination is future work.
- Explicit fixture provisioning uses create-new and private file checks;
  open-existing never initializes or migrates. A separate application ID,
  schema version, actual schema and integrity checks refuse unrelated or
  altered stores. The filesystem checks cover trusted Unix ownership and
  mode bits, physical ancestry and no hardlink/symlink aliases. The host
  must maintain exclusive control and safe filesystem/ACL configuration.
  This prototype accepts a clean SQLite rollback-journal store only;
  production crash/sidecar recovery and backups need separate qualification.

## What's next for private teams and the marketplace

A standalone, single-user self-hosted registry should remain available
without requiring membership administration or PostgreSQL. A future team
service can explicitly provision and bind separate registries, then expose
reviewed catalogue reads with verified login and a tenant-bound scope.
Do not attach an existing directory registry, import local receipts or
fall through to unscoped legacy endpoints in the internal pilot.
PostgreSQL is a later opt-in repository implementation requiring the same
contract tests and operator-qualified backup/recovery, not a default switch.

A full skill marketplace is an additional layer, not a relaxation of private
team access. Keep (1) immutable publisher/author principal, (2) owning tenant
and catalogue ID, and (3) immutable artefact/revision/version identity
distinct. A display name, version label or imported package does not prove
publisher identity. Separate public/community discovery from private
team catalogues; explicitly review and authorize publication to a public
catalogue rather than exposing private metadata through a shared search.
Preserve independent reviewer/publisher roles and reviewer independence,
immutable artifact digest/provenance, manifests, version and compatibility
information, and explicit local adoption with a reversible upgrade/rollback.
A reviewed marketplace item must never install or execute merely because
a user discovers it. No public endpoints, cross-tenant sharing, package
publication, commerce/payment, provider integration or execution authority
are implemented by this pilot.
