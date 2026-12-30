# Native Skillstore

The [default source build](../docs/quickstart.md#install-from-source) and container run Rust. Existing [release channels](../docs/release-channels.md) stay pinned to their published artifacts. Use the stable Python installer to reproduce a legacy installation. For upgrades, rehearse migration on a private backup first.

## Try it locally

From the repository root, build the candidate and use a disposable registry:

```bash
cargo build --locked --manifest-path rust/Cargo.toml --bins
rust/target/debug/skillstore-rust --help
```

The candidate supports local and remote catalog reads, Git and directory
submissions, reviews and proposals, managed installs and offline rollback,
private revision history and release tickets, and Hermes/tracking backups. It
can serve the existing web client, including sign-in across page reloads.
Browser sessions are process-local: a restart requires a new sign-in, and
revoking the underlying token also ends its sessions. Browser session
credentials are limited to the dedicated browser endpoints; regular bearer
RPC and MCP do not accept that cookie. MCP stdio and Streamable HTTP both use the
official Rust SDK, with Skillstore handling its own permission checks.
`service install` writes the user service definition. `service start` starts
the listener.

## Human account storage prerequisite (development only)

The native implementation has an inert first-owner credential record that binds
a username and Argon2id password verifier to an already provisioned plain human
reviewer. No role or token is created or changed. It is not called by the CLI,
installer, web UI, browser session handlers or MCP. Current users still connect
using existing access tokens; the stable Python engine is unchanged.

A future local setup launcher must authorize first enrollment as the OS owner,
exchange a private short-lived grant without a typed enrollment key, and bind
one create-only account to the exact registry and selected private reviewer
token file. It must rate-limit password login, implement logout and revalidate
the current reviewer binding at every browser RPC. Those integration and
negative-path tests are required before enabling any username/password form.

## Run the Linux user service and desktop app

Build from this checkout as above and install the `skillstore-rust` executable:

```sh
install -d "$HOME/.local/bin"
install -m 755 rust/target/debug/skillstore-rust "$HOME/.local/bin/skillstore-rust"
skillstore_cli="$HOME/.local/bin/skillstore-rust"
```

Choose the Rust candidate for a separate private registry. Skillstore's Python
and Rust CLIs use the same user service unit name. Run these commands in a user
session where that unit name is available:

```sh
state="$HOME/.soulsteads/skillstore-rust"
(
  umask 077
  mkdir -p "$state"
  "$skillstore_cli" init "$state/registry" --reviewer local-reviewer
  "$skillstore_cli" --store "$state/registry" --kind human token local-reviewer \
    --token-file "$state/reviewer.token"
  "$skillstore_cli" --store "$state/registry" service install --user
)
"$skillstore_cli" service start
"$skillstore_cli" service status
```

[Install the Linux desktop app from the Platform checkout](../docs/usage.md#open-the-linux-desktop-app),
then run `"$skillstore_cli" app`. Enter the token from `$state/reviewer.token`.
You can give `service install` an alternate loopback port through the
[versioned web settings file](../docs/usage.md#open-the-linux-desktop-app).
The `app` command follows that listener unless you set a desktop preference or
pass an explicit port.

## Qualification

```bash
cargo test --locked --manifest-path rust/Cargo.toml
python3 -B rust/tests/parity.py
```

CI runs the Python comparison suite and qualifies the optimized native
archives on Linux and macOS. Real MCP clients verify both transports against a
fresh native registry. Python is a separate test oracle; the native executable
does not invoke it. Qualification depends on the results of each specific
platform job, not merely its inclusion in the CI matrix.

### Refresh the shared dashboard palette

Both backends use the single canonical browser asset directory
`src/skillstore/web_assets/`, including the verified local Platform theme.
The fixed `rust/web_assets` link is flattened by Cargo when packaging;
package-level LICENSE and NOTICE are likewise included. No Git or Platform
installation is needed at runtime. The CLI also embeds the canonical
`src/skillstore/sync_sql` queries and the six host plugin files through
`rust/sync_sql` and `rust/host_plugins`. Change each asset at its source.
Rebuild the binary after edits. See the
[component guide](../docs/platform-components.md) for the source and package
verification commands. Run native/Python browser parity after changes.

### Rehearse a bounded registry cutover

CI also runs a disposable Python → Rust → Python rehearsal using the
checksum-pinned published Python `v0.3.0` wheel and the packaged Rust binary.
It checks the registry, private read-token continuity and revocation, managed
install history, offline rollback, and resumed publication. This is a
controlled compatibility check, not a production migration, universal
compatibility guarantee, or a switch of an installed service.

The isolated published-Python listener fixture normalizes only the literal
loopback address's local server name to exclude runner reverse-DNS latency
from this rehearsal. It does not change the installed wheel, listener binding,
authenticated RPCs or registry behavior, or certify startup under arbitrary
name-service delays.

### Build a separate candidate artifact

To assemble a local, unshipped Linux or macOS test archive from an already built
executable, pass its absolute path and an existing private output directory to
`rust/scripts/package-candidate.sh`. It does not install or publish files. The
archive includes optional Hermes and OpenClaw adapters alongside the native
CLI. On Linux, `rust/scripts/package-candidate-deb.sh` also builds an opt-in
Debian candidate under a separate path. CI checks the extracted package and
builds a local candidate container.

### Qualify real native adapters in disposable state

The existing Chromium management suite also runs against the native service.
To check the optional adapters on a trusted Hermes checkout, run
`python3 rust/tests/qualify_hermes.py --help`. It uses a disposable profile,
does not contact a model, and requires Hermes without Python Skillstore.
Use `--include-automatic` with a Hermes release that supports plugin idle tasks.
The check exercises real skill changes and supporting files, restart after an
unacknowledged backup, destination recovery, and discovery from a staged restore.

### Exercise private archive backup and recovery

For automatic private archives, configure the Hermes `skillstore-backup`
plugin with `auto_backup: true`, the native executable, and an owner-private
`backup_dir` outside the profile. The same operation is available on demand:

```bash
skillstore-rust backup-hermes --profile-root /path/to/hermes-profile \
  --if-changed-to /path/to/private-backups
```

The command retains verified `hermes-auto-<SHA256>.tar.gz` snapshots and
reports `created: false` when it reuses an archive. A snapshot
includes paths, ordinary permission modes, and exact file contents. Active
timestamps and hidden entries immediately under `skills/` are excluded.
Both implementations first look for an exact compressed match, then check
retained automatic archives for the same snapshot across tar and gzip
encodings. The receipt always gives the SHA-256 of the retained archive's
compressed bytes. Either implementation can use it to verify and stage a
restore.

The comparison starts with the most recently written archives and may read
each retained archive when the snapshot changes or reverts. It stops after
15 seconds from backup start to leave time for publication within the
Hermes hook's 30-second timeout. If comparison runs out of time or space for
temporary expansion, the command saves the newly staged archive. This can add
a second encoding of an older snapshot. Exact compressed matches still verify
without scanning the history.

### Exercise private sync and review receipts

Use **Agent skills → Set up an agent** in the dashboard for Hermes, OpenClaw
or Soulsteads Agent Harness. The installed CLI can export the matching host
plugin into a new directory, even when you copied just the binary.

```sh
skillstore-rust sync-plugin hermes /srv/atlas/plugins/skillstore-sync
skillstore-rust sync-plugin openclaw /srv/claw/plugins/skillstore-sync
skillstore-rust auto-sync --preview < request.json
```

The preview checks local backup candidates offline. Use
`skillstore-rust auto-sync < request.json` with a manual sync request to
run a real pass. Requests marked `"preview": true` always stay offline.

Choose `profile_sync` for eligible existing and new private backups, newer
reviewed catalog updates, filtered names and independently reviewed group
delivery. The adapter uses `executable` directly. Harness invokes that CLI
before new sessions when `[skills.sync]` is enabled. See the
[configuration and recovery guide](../docs/automatic-skill-sync.md).

For named enrollment the `skillstore-sync` adapters can save explicitly allowed skill directories to
an agent's private tracked registry. An explicitly configured review version
submits its exact saved revision as a pending review. Configure the adapter's
`reconcile_command` as `["/absolute/path/to/soulsteads-skillstore", "auto-sync"]`
to use the native reconciler. The archive includes the Hermes adapter under
`plugins/skillstore-sync` and the OpenClaw adapter under
`integrations/openclaw/skillstore-sync`. This command reads the adapter's
request from stdin and uses the profile's owner-private `skillstore-sync`
directory. The portable reconciler and `auto-sync` use the same journal in
that directory, including recorded revisions and pending review receipts.
The journal retains up to eight candidate saves at a revision when delivery is
uncertain and reconciles the exact accepted digest with the registry. Both
helpers recover using the review policy recorded with that digest.

To enroll newly authored skills, opt in to a selected directory under
`skills/`. The first scan records its existing names. A configured
`review_prefix` requests a distinct pending version per captured revision.
See the [automatic skill sync guide](../docs/automatic-skill-sync.md) for
directory preparation, review policy, and journal compatibility.

### Check both reconciler implementations

To test the multi-agent directory, profiles, plugin exports, and shared
dashboard, build the debug binary, install pytest, PyYAML, Playwright and
Chromium, then run from the repository root. Set `SKILLSTORE_TEST_SANDBOX_CHROMIUM`
to the path of a sandbox-enabled Chrome installation where needed.

```sh
export SKILLSTORE_SYNC_BINARY="$PWD/rust/target/debug/skillstore-rust"
for server in "" "$SKILLSTORE_SYNC_BINARY"; do
  SKILLSTORE_TEST_NATIVE="$server" PYTHONPATH=src:tests python3 -B -m pytest \
    tests/test_sync_groups.py tests/test_profile_sync.py tests/test_multi_agent_browser.py
done
```

Run `python3 -B rust/tests/qualify_auto_sync.py --skillstore /absolute/path/to/soulsteads-skillstore`
to verify both reconcilers against a fresh native registry. The check covers
Hermes profile and OpenClaw profile/workspace scope, readback of supporting
files, delayed delivery between helper versions, and authored discovery with
per-revision review receipts.

Package validation preserves the legacy YAML `!!binary` decoding rules on
both implementations, even across Python base64 decoder versions. The
compatibility decoder ignores non-alphabet ASCII, stops at the first complete
padded group, and rejects non-ASCII or incomplete groups. Use normally padded
base64 for portable `!!binary` fields rather than depending on legacy edge
cases.

## Intentional differences in the candidate

Run the optional `bash install.sh` commands from a checkout of this
repository. The standard installer needs no extra arguments.

- Off-loopback HTTP listeners require `--private-read`. To share a registry, use
  client tokens and protect transport with TLS; the MCP HTTP listener stays on
  loopback.
- The native registry client does not use environment proxy settings or forward
  requests through redirects. Use the registry URL directly. For a private CA,
  set `SSL_CERT_FILE` to the absolute path of its PEM trust bundle. With this
  setting, the client trusts the selected bundle and still verifies the server
  name. The native client does not load an OpenSSL `SSL_CERT_DIR` store.
- Registry paths are validated before opening entries, and entry symlinks are
  not followed. Reads do not replay pending journals. An authenticated HTTP
  submission can finish a known interrupted submit before publishing its own
  release; unknown journals remain untouched.
- MCP Skills emits large frontmatter integers as exact JSON numbers, within
  the existing digit and entry-size limits. Quoted numbers stay strings.
  Clients that decode all JSON numbers as floating point can still lose
  precision. Registry admission and request parameter validation are unchanged.
- MCP resource media types use a fixed table covering common text and media
  files, including captions, patches, HEIC and HEIF images, Ogg and AAC
  media, and common archive formats. Python's platform MIME database may
  assign different types to other extensions. Unrecognized extensions are
  served as bytes. A recognized compression suffix can retain the underlying
  media type, with the original compressed bytes left intact.
- The Rust candidate's help text is not a byte-for-byte copy of Python's. Error
  codes and JSON details remain the contract for scripts.

The optional Hermes Python and OpenClaw JavaScript plugins still run inside their host applications. The Rust service, CLI, revision history and backup reconciler run independently.

### Installing the GitHub preview

The `rust-v0.2.0-beta.1` prerelease provides native archives for Linux AMD64
and ARM64 and macOS ARM64 and Intel, plus Linux Debian packages.
Both Linux architectures require glibc 2.39 or later. Use
`bash install.sh --channel rust --prefix /absolute/path/to/new-prefix` for a
checksum-verified install. Its only public command is
`soulsteads-skillstore-rust`. Use a separate explicit `--store` for preview
testing. Normal Python installation remains on the stable release. The
release's Homebrew formula is named `soulsteads-agent-skillstore-rust`.
