# Skillstore tenancy and metadata storage proposal

**Status: design only; no feature or release claim.** The supported Python
directory registry remains unchanged. The native Rust port is still a
source-preview/cutover candidate. This design describes a prospective
shared Skillstore service whose default metadata database is SQLite and
whose optional second backend is PostgreSQL.

## Evidence and scope

Initially reviewed main `d7f83c5` and [#110](https://github.com/soulsteads/soulsteads-agent-skillstore/pull/110).
Current source audit: main [`4827cb5`](https://github.com/soulsteads/soulsteads-agent-skillstore/commit/4827cb5ecff99a38be15424e6bbd378375c37875),
which includes native parity fixes (#110, #111), the single-registry system
listener manifest (#113), one shared web asset tree (#123), and explicit
Python named Git sources (#97). The supported release remains Python; the
native preview is still opt-in. None of these changes establish tenant
authority or change the published installer pins.

- `src/skillstore/store.py` (`LocalStore`): one caller-controlled
  registry root, `store.json` identity and reviewer policy, immutable
  `skills/<name>/versions/<version>/package/` trees and release records,
  separate proposals, hash-chained `audit.jsonl`, filesystem lock and durable
  journal. Directory-mode `make_actor` is declared provenance, not
  authentication. One root is one existing registry authority, not a tenant
  directory for arbitrary requests.
- `src/skillstore/server.py` and `rust/src/access_tokens.rs`: hash-only
  per-registry bearer table. The authenticated identity is read from the
  token, not the request. It currently contains a string actor, kind and
  optional tracked-operator grant, not a stable user ID, tenant membership or
  agent ownership relationship. Native private access storage checks must
  remain effective. Anonymous reads are configurable for the existing
  single-registry path; the multiuser path must deny them.
- `AgentLibrary` in `src/skillstore/agent_library.py` already uses private
  SQLite `agent-library/library.sqlite3`, application ID SKAL, schema version 1.
  `revisions` has primary key `(owner,name,revision)` and validated bundle
  bytes; `submissions` refers to that exact revision and has an immutable
  ticket and unique owner/name/revision/version tuple. Agents access only
  their own actor-named library; a designated human tracked operator must
  choose an agent; designated human reviewers can see submitted revisions.
  This is useful scoped ownership **within one registry**, not independent
  tenant policy or a multiuser account directory.
- `rust/src/tracked_schema.rs`, `tracked_write.rs`,
  `tracked_decision.rs`, `tracked_publication.rs`: native-compatible
  SQLite reads/writes, bounded rows/bundles, checked exact schema and safe
  private ownership. Read facade refuses dirty/sidecar recovery cases.
  Tracked decisions lock private SQL first, then the global registry; exact
  ticket origin and deterministic approval audit ID reconcile a failed SQL
  commit after a global publication. This ordering and idempotency are
  essential, not incidental.
- Current `rust/src/native_service.rs` rechecks the bearer grant at browser
  RPC dispatch, retains digests rather than plaintext bearers, and separates
  browser-session authority from API/MCP credentials. That is not evidence
  of transaction-bound readmission for every protected operation.
  [#98](https://github.com/soulsteads/soulsteads-agent-skillstore/pull/98),
  [#104](https://github.com/soulsteads/soulsteads-agent-skillstore/pull/104)
  and [#105](https://github.com/soulsteads/soulsteads-agent-skillstore/pull/105)
  remain separate, unmerged stable-Python Manager launch, named owner and
  named operator work; #103 requests matching Rust enrollment. Manager main
  [`d09fe99`](https://github.com/soulsteads/soulsteads-agent-manager/commit/d09fe99ba51d64fea2121c71e73148a13ff57a36)
  still has a Router-specific Vault launch binding, not a Skillstore adapter.
  A real native Manager handoff requires separately reviewed paired product
  binding, verified enrollment and current-grant admission. Do not reuse
  Router authority for Skillstore or imply that this design enables either.
- `docs/ARCHITECTURE.md` and the local installation implementation
  (`src/skillstore/install.py`, `rust/src/managed_install.rs`) distinguish
  registry review, local target adoption and tracking-only backups.
  A reviewed release does not install or execute a skill. Local receipts,
  retained trees, active-session locks, transactions and recovery directories
  belong to the selected OS-owned target, not to the remote registry.
  Merged #113's source-level system listener manifest chooses one explicitly
  provisioned registry under a non-root service identity. Do not make the
  existing listener manifest multi-tenant by accident.

### Paired Manager sign-in prerequisite

Manager remains optional. A future Skillstore adapter must bind a selected
Skillstore instance and its existing eligible principal, not inherit a Router
key or the Manager owner role. Skillstore remains the authority for the
browser session and its current grant. The paired acceptance fixture must
prove the intended one-use, short-lived launch receipt, exact tab/instance
binding, named sign-in and confirmed logout, expiry, and denial of stale
admission after grant revocation. A separate positive control must preserve
ordinary manual bearer sign-in and reviewed-only API/MCP usage. A held-writer
case must exercise the actual protected operation's admission at its
transaction boundary; testing an admission helper after an artificial wait
alone does not establish that behavior.

Until both products provide the reviewed contract, do not add a Skillstore
button to Manager that falls back to Router login or treats a credential as
a universal downstream owner grant. The existing independent installations
and manual sign-in continue to work without Manager.

## Proposed model

One Skillstore deployment may serve multiple human users and teams. A team
(or personal workspace) is a tenant with its own registry catalogue and
review policy; the same skill name/version may legitimately exist in two
tenants. Default to separate tenant authorities rather than a global shared
catalogue. Explicit sharing/import between tenants is a later feature with
its own reviewed provenance. Do not broaden existing global-release reads
into anonymous or cross-tenant reads.

Use immutable generated identifiers: tenant ID, principal user/agent/service
ID, membership ID and registry ID. Display labels/usernames are not
authorization keys. Stable agent IDs belong to one tenant and are granted an
explicit owner or steward; a caller cannot supply an actor string to select
someone else's agent. The host administrator is a distinct deployment
authority, not an automatic tenant reviewer. Enforce these scopes:

| Principal/capability | Scope |
| --- | --- |
| Tenant member | Read eligible reviewed catalogue in that tenant only. |
| Contributor / agent | Submit in the granted tenant; agents access only their assigned private library. |
| Tracked operator (human) | Manage named private agent libraries only where explicitly granted in the tenant. |
| Reviewer (human default) | Review eligible submitted content in that tenant; enforce independent submitter and author checks. |
| Tenant owner | Manage that tenant's memberships, policies and scoped grants; review only with a separate reviewer grant and subject to independence. |
| Deployment operator | Create, suspend and recover tenant services; no automatic permission to read private packages or approve skills. |

An owner cannot grant a tenant membership or role outside their own tenant.
Anonymous service reads are off, including list, search, package, diff,
proposal, audit and verify. A read is never a proxy to another tenant's data.
The reviewed-only MCP surface remains separate and reviewed-only;
browser cookies and API/MCP bearer credentials remain distinct.

### Metadata backend boundary

Introduce a narrow storage interface for the **new** multiuser authority
catalogue, not a replacement for existing registry bytes:

- Schema identity/version; tenants and their immutable registry IDs,
  principals, memberships/role grants, assigned agents and revocation or
  membership revision; unique keys and foreign keys enforce same-tenant
  relations. Tenant IDs are resolved in the service from a verified session
  or credential grant and looked up in current membership records. All
  queries and pagination use tenant-qualified keys. An explicit tenant
  selector only narrows access; it never establishes authority.
- Secure provisioning uses an explicit host-local control path and stores
  a trusted server-generated registry mapping. Service-owned paths are
  created only through controlled provisioning; remote requests must not
  supply paths or choose a filesystem root. As a first data-plane step,
  reuse one existing validated directory registry per tenant; never join
  tenant directories or mix catalogue/audit histories. Avoid cross-tenant
  content-address deduplication or existence hints until independently
  designed and qualified.
- SQLite is bundled/default for new installations and needs no separately
  installed database. Proposed service-owned metadata location:
  `$HOME/.soulsteads/skillstore/metadata.sqlite3` for a user service; for a
  system service database state lives under
  `/var/lib/soulsteads/skillstore/`, with config under
  `/etc/soulsteads/skillstore/`. This path is proposed, not current behavior.
  Validate ownership/private access, schema identity, file/sidecar safety
  and transactions; avoid reusing the existing SKAL tracked-library DB.
  No initialization from a read, no implicit legacy import, no overwrites.
- PostgreSQL is **explicitly optional**. The same repository contract and
  typed business transitions must yield the same outcomes. Add a separately
  configured driver only after the SQLite path is qualified. Dedicated
  database/configuration credentials, least-privilege application identity,
  schema checks, qualified TLS configuration, bounded queries and
  transactions, and tenant-qualified keys are required. No silent backend
  fallback if configured PostgreSQL is unavailable. PostgreSQL adoption
  does not mean the existing private tracked SQLite bundle storage or
  filesystem publication journal is already migrated.
- Later, abstract tracked-library metadata and bundle retrieval, then
  registry release/proposal/audit metadata if justified, preserving exact
  bytes, manifest, logical digest, idempotency and state transition rules.
  Do not maintain divergent authoritative JSON and SQL records for the same
  operation. No distributed transaction claim: when two durable stores are
  involved, use a single durable intent and an exact idempotent receipt,
  with unambiguous recovery semantics. Never retry an uncertain publication
  against a different registry or version.

## Smallest implementation slices

1. **Authority repository only:** isolated Rust module with typed tenant/principal
   IDs, role grants, SQLite schema and atomic membership/revocation writes.
   Internal transaction-bound lookup returns a verified tenant context and
   deny-by-default errors. No new network API, UI, existing auth changes,
   automatic installer behavior, DB migration, or legacy file writes.
   Use fresh disposable fixture DBs. The draft
   [#118](https://github.com/soulsteads/soulsteads-agent-skillstore/pull/118)
   is a test-only reference for this prerequisite; it is not shipped
   multiuser functionality and requires current-base qualification.
2. **Opt-in tenant-aware service read pilot:** host-provision two disposable
   registries, create two humans plus an agent each via the explicit
   provisioning path, use a verified enrollment/session context, enforce
   tenant membership for every catalogue read and package lookup. Restrict
   to read-only reviewed catalogue in this mode initially. Keep existing
   single-registry listener path and published CLI contract unchanged. Do
   not expose a partial mode where unconverted methods fall through to
   unscoped legacy dispatch. Align with the existing merged native parity
   and separately qualify the unmerged #98/#104/#105/#103 authority work.
3. **Scoped writes and UI:** complete private library, submission, review,
   proposal, audit and ownership actions; tenant administration and
   named-user onboarding/sign-in/logout with service-owned session
   revalidation. Update native CLI/remote client and reviewed-only MCP
   integration only after exact compatible boundaries are qualified.
   Preserve independent review, explicit adoption and current local
   target ownership. Draft [#119](https://github.com/soulsteads/soulsteads-agent-skillstore/pull/119)
   and [#120](https://github.com/soulsteads/soulsteads-agent-skillstore/pull/120)
   are stacked marketplace metadata and isolated loopback HTTP **fixtures**,
   not actual product login, publishing, package access, adoption or a
   marketplace service. A future public catalogue requires an explicit
   independently reviewed publication boundary, never anonymous access to
   private tenant data.
4. **PostgreSQL parity:** same authority repository contract, test with
   disposable PostgreSQL and SQLite including transaction collisions,
   restart, revocation, audit/receipt readback, backup and restore.
   Add optional tracked-library backend only as a separately qualified
   change. Do not cut over or migrate a running customer installation.

## Acceptance gates

All fixtures use generated names, tokens and disposable roots; neither
real provider credentials nor existing registry/skills directories are
required. Tests must invoke the actual candidate entrypoint once that
slice exposes one, not rely only on a mocked policy helper.

| Gate | Pass criteria |
| --- | --- |
| Default SQLite | Fresh explicit provision creates one private, correctly versioned metadata DB without PostgreSQL installed; restart preserves tenants, memberships and IDs. Read-only missing DB refusal leaves no artifacts. Unknown/corrupt schema or unsafe filesystem paths fail closed. |
| Tenant identity | Same display names and skill/version in A/B do not alias. A's human, agent and reviewer never retrieve B records by guessed IDs, owner strings, pagination cursors, search/diff/export or package fetch. Missing and unauthorized selectors reveal no B existence. |
| Membership lifecycle | Tenant A owner may add/revoke authorized A grants, cannot administer B; concurrent changes serialize or return conflict. Revocation blocks next browser/API/MCP operation, including a request held before performing the protected action. No stale session or role elevation on retry. |
| Reviewer separation | Author/submitter cannot approve their own tracked submission; agent without eligible explicit grant cannot review; correct human reviewer of A cannot review B. Approve only the validated exact immutable bytes/digest, once, with same scoped audit/receipt. |
| Idempotency/indeterminate result | Inject failure after global publication but before tracked decision commit in A; retry exact decision reconciles one release and one audit event. Different note, reviewer, digest, version or tenant is rejected; B state remains unchanged. |
| Local adoption | Reviewed catalogue fetch does not write the user's target. Explicit authorized local adoption verifies the digest and produces a local receipt; active-session/local-byte refusal, staged rollback and recovery match existing semantics. |
| Browser/CLI/MCP separation | Two isolated browser sessions sign in independently, choose only granted tenant and show distinct data; logout/revocation denies next RPC. API/MCP tokens cannot be replaced by browser credentials; reviewed-only MCP cannot call private library or approval methods. Test same-name A/B with positive controls and explicit negative results. |
| SQLite/PostgreSQL contract | Fresh optional PG deployment produces same typed outcomes, ordering, bounds, membership/revocation, and concurrent-update behavior as SQLite, with no fallback. Restore synthetic backups into separate disposable homes and verify exact IDs/digests/audit/receipt and deny checks. |

Do not present documentation, unit storage tests, or a passing SQLite
fixture as proof of full multiuser, PostgreSQL, browser or release parity.
Each later slice requires real native/Linux/macOS service qualification
within its supported environment, additional installed service/CLI/browser
proof for functionality it exposes, and an independent review of the
exact candidate. Merged native parity and single-registry listener changes
remain separate from the proposed tenant model. The unmerged identity and
marketplace reference stacks require their own exact-current reviews and
qualification; none is evidence of production multiuser readiness.
