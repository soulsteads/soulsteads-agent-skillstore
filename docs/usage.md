# Operator guide

**[Agent Skillstore](../README.md)**  /  [All guides](guide.md)

Start with the [quickstart](quickstart.md) to install Skillstore and add your own skills. For tested versions, see [support](support.md).

## Choose the workflow before running a command

Skillstore has separate operator paths. Choose one based on
the authority you need; a backup is not a release, and a registry release is
not an automatic local update.

| Need | Use | Who decides / where recovery happens |
| --- | --- | --- |
| Share a package as an installable release | Registry submit, independent review, then exact-version preview/install | An authorized reviewer approves the exact digest; target recovery uses the local receipt, snapshots, and transaction record |
| Replace a locally managed skill target | `preview`, `install`, `rollback`, or `uninstall` against that target | The operator selects the exact reviewed version; a registered session or local edits block replacement |
| Keep private history of a skills tree | `tracking backup` and `tracking restore` | The tree owner controls snapshots; restore writes a new recovery directory and never publishes or merges into a live target |
| Back up and update multiple agents | [Automatic sync](automatic-skill-sync.md) for Hermes, OpenClaw and Agent Harness | Each agent chooses its local policy. An independent reviewer approves every group release for the named recipients. |
| Keep version history for an individual agent in the central registry | [Agent skills](#agent-skills-and-global-approval) | The owner or a designated operator saves private revisions; only an independent review can publish a submitted revision globally |

Use [tracked Agent Homes](#tracked-agent-homes) for a Home-owned import rather
than generic target management. The architecture explains these boundaries;
this guide carries the operator procedures, and [support](support.md) records
the tested versions and qualification limits.

## Find the next step

| Task | Section |
| --- | --- |
| Run and secure a registry | [Shared registries](#shared-registries), [background listener](#background-listener) |
| Connect native tools | [MCP](#mcp), [native targets](#native-targets), [tracked Agent Homes](#tracked-agent-homes) |
| Save private skill history | [Tracking-only mode](#tracking-only-mode), [agent skills](#agent-skills-and-global-approval), [automatic sync](#automatically-save-skill-changes) |
| Review and adopt changes | [Track from Git](#track-skills-from-git), [updates and proposals](#updates-proposals-and-sessions) |
| Restore or investigate a failure | [Recovery and backup](#recovery-and-backup) |

## Shared registries

### Create a private registry and separate access tokens

Directory access is a trusted local administration boundary: `--actor` is a
declared identity, not authentication. For clients that must not impersonate a
reviewer, keep the store directory inaccessible and use the HTTP server with
separate tokens. The server derives actor and kind from the token, not from
client-supplied identity fields. Unknown request fields are rejected. The
example is for a new standalone CLI install. It creates a real registry in
the current directory; if you used the Linux service installer, use the
existing registry and token paths it printed instead.

```sh
soulsteads-skillstore init ./registry --reviewer local-reviewer
soulsteads-skillstore --store ./registry --kind agent token agent --token-file ./agent.token
soulsteads-skillstore --store ./registry --kind human token local-reviewer --token-file ./reviewer.token
soulsteads-skillstore --store ./registry serve --host 127.0.0.1 --port 8765 --private-read
```

### Verify the agent connection

In a second terminal, from the same directory, pass the token file's contents
to this command only. Run this with shell tracing off (`set +x`):

```sh
SKILLSTORE_TOKEN="$(cat ./agent.token)" \
  soulsteads-skillstore --store http://127.0.0.1:8765 search
```

Tokens are written only to newly created mode-0600 files. Registry storage keeps
hashes. Stop the demo server with Ctrl-C, then run
`soulsteads-skillstore --store ./registry revoke agent` to revoke that actor's tokens.

### Connect from another machine

Run `soulsteads-skillstore serve --private-read` bound to loopback on the registry host,
behind an access-restricted TLS reverse proxy. Forward `POST /v1/rpc` and its
`Authorization` header to the server. The built-in server does not supply TLS;
do not expose its raw port to other hosts. Put only the agent's token in the
client's private `SKILLSTORE_TOKEN` environment. Then use:

```sh
soulsteads-skillstore --store https://skills.example.org search
```

Use the hostname on the proxy's TLS certificate. If it is signed by a private
CA, add that CA to the agent host's trust store or set `SSL_CERT_FILE` to an
absolute path to a trusted PEM bundle. Do not bypass certificate checks or
switch to plain HTTP to resolve trust errors.

Omitting `--private-read` permits anonymous inspection, including pending
candidates and proposals. Keep separate tokens for agents and reviewers.

## Open the Linux desktop app

From a [Platform source checkout with the Linux build prerequisites](https://github.com/soulsteads/soulsteads-platform/blob/89cc9b9/docs/desktop-apps.md),
build and install the desktop app:

```sh
python3 -B desktop/install_linux.py skillstore
```

The installer puts the desktop executable under `~/.soulsteads/bin`. Start the
local registry listener and open the console from the same graphical session.

```sh
soulsteads-skillstore app
```

Run `skillstore-rust app` when using the candidate Rust executable. Both commands
use the same separately installed desktop app. Sign in using your existing
registry token in the console.

The `app` command uses `--port PORT` first, then the saved port in
`~/.soulsteads/skillstore/desktop.port`, then the loopback port configured by
`service install --web-settings /absolute/path.json`. The default is `8765`.
The application-menu entry reads the saved desktop preference directly.

A Skillstore web settings file contains the version, product, and local TCP
port, for example `{"schema_version":1,"product":"skillstore","listen_port":18865}`.

## Background listener

### Prepare a service without provisioning a registry

`service install` writes one new service definition for the foreground registry
listener. It uses an explicit absolute existing `--store` directory, or the
operator-provisioned system listener manifest described below, and
runs `serve --host 127.0.0.1 --port 8765 --private-read` by default. It does **not**
initialize, open, or create a registry, put tokens or other secrets in the
unit, or start the service. Create and administer the registry
separately. The installer resolves the installed canonical executable (including
a uv symlink) and refuses an unavailable or unsafe launch target instead of
writing a unit that cannot start.

#### Optional listener port

With a current-source native executable, save a host-owned JSON file such as
`/absolute/path/to/web-settings.json` with an unused port between 1024 and 65535.

```json
{"schema_version":1,"product":"skillstore","listen_port":8767}
```

```sh
soulsteads-skillstore --store /absolute/path/to/registry \
  serve --web-settings /absolute/path/to/web-settings.json --private-read
soulsteads-skillstore --store /absolute/path/to/registry \
  service install --user --dry-run --web-settings /absolute/path/to/web-settings.json
```

The file selects the IPv4 loopback port. Use either `--web-settings` or explicit
`--host` and `--port` flags for foreground serving. A new service can pin the
settings path by installing the reviewed definition without `--dry-run`.
For an existing unit, review the new definition and update the unit or agent
configuration deliberately. Its service account needs read access to the
settings file. Later port edits take effect at restart. Update any proxy,
clients, or Manager health port enrollment to match.

### Control the user listener

From the same user session that installed the definition, use these commands
with either the Python CLI or its Rust counterpart.

```sh
soulsteads-skillstore service status --json
soulsteads-skillstore service start
soulsteads-skillstore service restart
soulsteads-skillstore service stop
soulsteads-skillstore service enable
soulsteads-skillstore service disable
soulsteads-skillstore service uninstall --yes
```

Enable or disable controls startup at login. Start, stop, and restart control
the current listener. Uninstall removes the user service definition and keeps
the registry, settings, and credentials. Status reports the service process
state and startup preference.

### macOS launchd

```sh
soulsteads-skillstore --store /absolute/path/to/registry service install --user
soulsteads-skillstore service start
soulsteads-skillstore service status
```

For a system listener, run the installer with `--system --run-as USER` as an
administrator and load `/Library/LaunchDaemons/org.soulsteads.skillstore.plist`
in the `system` domain. The existing non-root account needs access to the
registry and the installed launcher.

### Linux systemd

User units use `$XDG_CONFIG_HOME/systemd/user/` (or `~/.config/systemd/user/`)
and default to `--user`. Preview first; a real install creates the final unit
only when that name does not already exist and will not replace a file or
symlink:

```sh
soulsteads-skillstore --store /absolute/path/to/registry service install --user --dry-run
soulsteads-skillstore --store /absolute/path/to/registry service install --user
soulsteads-skillstore service enable
soulsteads-skillstore service start
```

#### Linux system service

For a system listener, use a dedicated pre-existing non-root account. The unit
is installed under the fixed root-protected `/etc/systemd/system/` directory;
the registry directory must already be accessible to the selected account.
As administrator, create `/var/lib/soulsteads/skillstore` with mode 0700
and ownership assigned to the service account. As that account, initialize
`/var/lib/soulsteads/skillstore/registry`. The Linux native CLI can traverse
a root-owned `/var/lib/soulsteads` with mode 0711. The service account needs
search access to each ancestor and read, write and search access to each
directory where initialization creates an entry. Use a filesystem that
supports directory sync. Other platforms still require readable ancestors.

As administrator, provision `/etc/soulsteads/skillstore/listener.json` as a root-owned regular file
(mode 0600 is sufficient; its parent directories must be root-owned and not
group/world writable). A shared system ancestor can use mode 0711. On Linux,
an ordinary-user dry-run can traverse that ancestor without listing it, provided
the selected root-owned manifest itself and its product directory grant that
user read/search access. macOS retains read-only directory admission; if an
ordinary-user preview cannot open a traverse-only ancestor or read the private
manifest, use the administrator dry-run below rather than broadening shared
directories or the manifest:

```json
{"version": 1, "registry": "/var/lib/soulsteads/skillstore/registry"}
```

This small manifest is the system service **installation** configuration. It has
no credentials, accepts only the two keys shown, and is read when rendering the
unit. Editing it does not alter an already-installed unit: review a fresh
`--dry-run` and deliberately replace the old unit before reinstalling. The
registry (including identity, policy, token metadata, skills and audit) remains
mutable state in the selected registry directory. To use an alternative manifest,
specify `--listener-config /absolute/path.json` after `service install --system`.
An explicit `--store` or `SKILLSTORE_STORE` bypasses the default manifest; either
conflicts with explicit `--listener-config`. The installer creates no manifest,
registry, account or service activation. The Debian package remains CLI-only.
The same manifest applies to launchd.

Preview the selected registry and install the unit:

```sh
sudo soulsteads-skillstore service install --system --run-as skillstore --dry-run
sudo soulsteads-skillstore service install --system --run-as skillstore
sudo systemctl daemon-reload
sudo systemctl enable --now soulsteads-agent-skillstore.service
```

To stop or disable either unit, use the matching manual command
(`systemctl --user disable --now ...` or `sudo systemctl disable --now ...`).
The generated unit is intentionally token-free; manage registry tokens through
the normal CLI and private files, not `Environment=` values in the unit.

### Browse the registry in a browser

#### Connect to the browser catalog

Open the registry's HTTPS root URL and enter a Skillstore access token.

In the current source builds, **Display settings** controls appearance,
spacing, startup section, layout, sort order and page size. Saving preferences
stores display choices in this browser. Bookmarks last for the current session.
Use **Compare any two releases** to inspect changes outside the latest pair.

- **Global catalog:** Search skills, inspect and compare releases, or download
  a version. Open **Read skill instructions** on a reviewed release for the
  reading view or **View SKILL.md source** for the exact source. Submit a
  `.tar.gz` candidate for review. From a skill with a
  reviewed release, select a base version and propose an improvement. Source
  metadata is recorded in the registry: do not enter credentials in a source URI.
- **Proposals:** Inspect the submitted change. An authorized reviewer can accept
  and publish it as a new version, or reject it. Reviewers can also approve or
  reject pending releases and withdraw reviewed releases from the catalog.
- **Agent skills:** Agent tokens use their own library. An explicitly designated
  operator can select an agent library. Save a package as a new private revision,
  inspect or download older revisions, restore an older revision as a new one,
  or submit a specific revision for review. Operators can filter registered
  agents by runtime, ID, group or sync status, including missing and old reports.
  **Set up an agent** generates host configuration, plugin commands,
  an [offline backup preview](automatic-skill-sync.md#preview-a-backup-offline)
  and a [manual sync request](automatic-skill-sync.md#connect-an-agent).
- **Sync groups** let an operator choose a publisher, recipients and approved
  skills. **Check setup and approvals** shows group membership, the latest
  submitted revision and the most recent approval. Expand the confirmation
  count to see which recipients reported the current approved revision
  installed and clean. Check the timestamps before acting on older reports.
- **Agent revision review:** An authorized human reviewer can read, download, and
  decide the submitted snapshot, including a first submission. The
  instruction view reads the exact pinned package. The agent's other
  private revisions stay outside this view.
- **Catalog release review:** Reviewers can work through pending catalog releases, open
  proposals, and submitted agent revisions in one queue. Use **Load more agent
  submissions** to continue through the queue. Search and counts cover only
  loaded agent submissions until the last page. Reviewers can also verify
  registry integrity and filter audit entries by subject (up to 100 per request).
- **Activity** and **Registry:** Inspect recent events and verify registry integrity.

The instruction reading view formats headings, lists, and code blocks. It
treats HTML and links as literal text. Supporting files are available from
the existing package download.

If a release or proposal submission loses its response, keep the page open and
select **Check submission status**. A confirmed receipt identifies the release
or proposal already in the registry. If the check cannot confirm it, ask a
registry operator to verify the earlier submission before retrying. Share the
skill, release or base version, and when you submitted the package. A missing
receipt can mean the write is still in progress. The browser keeps the retry
hold for this connection, so check with the registry before resubmitting after
a reload or reconnect. The browser can include a non-secret upload receipt in
that submission's source metadata to find the exact record during recovery.

The server enforces the same permissions as the CLI. Submission does not confer
review rights. Each review decision requires explicit confirmation, and the
server checks reviewer permission again when it receives the decision. Use the
trusted registry host for access tokens, reviewer policy, and backups. Manage
local installations with the CLI or MCP, not the registry browser. With the Python
service over HTTPS or on localhost, the dashboard reconnects after a refresh in
the same tab. It uses a separate HttpOnly cookie for up to eight hours, not a
saved access token. The isolated Linux desktop profile on `http://127.0.0.1`
with a port of at least 1024 also retains the nonsecret session selector across
closing and reopening the app. The selector still needs its separate HttpOnly
cookie and the running service's authorization; no access token is stored in
browser storage. Other browser tabs keep their selectors only for that tab.
Select **Disconnect** to end the browser session and clear
the displayed data. Restarting the service or revoking the access token also ends
the session. The published Rust preview `rust-v0.2.0-beta.1` keeps its bearer
connection in memory only. The current native candidate built from source adds
process-local browser sessions with the same reload, restart and revocation
boundaries; see the [Rust candidate guide](../rust/README.md).

If your HTTPS reverse proxy restricts requests by path, forward exact matches
for `/`, `/ui/app.js`, `/ui/agents.js`, `/ui/library.js`, `/ui/app.css`,
`/ui/sync-issues.json` and `/ui/favicon.svg` alongside the existing
RPC and health paths. For Python browser sessions or the current native
candidate built from source, also forward POST requests to
`/v1/browser/session`, `/v1/browser/rpc`, and `/v1/browser/logout` on the same
origin. Keep the existing network restrictions and authentication.

## MCP

Choose local stdio for operations on the agent's selected skills directory. Use a remote read-only MCP listener only for catalog discovery; it is separate from the registry RPC.

### Local stdio connection

For MCP, launch `soulsteads-skillstore --store PATH_OR_URL mcp --target SKILLS_DIRECTORY`
as a stdio server using your harness's supported native configuration. It offers
search, inspection, preview, install, rollback, uninstall, and status by default.
The bundled [operating skill](../skills/manage-skills/SKILL.md)
describes this workflow. Neither configuring MCP nor copying a skill changes
native execution permissions. Start fresh harness sessions after adoption. The
MCP server uses the same registry and target rules as the CLI. Set `command`
to the path of the installed `soulsteads-skillstore` executable and pass the arguments
`--store`, `PATH_OR_URL`, `mcp`, `--target`, `SKILLS_DIRECTORY` in that order
in its native configuration. Use absolute paths for local stores and targets,
and pass remote tokens through a private environment rather than arguments.

### Connect directly over Streamable HTTP

Run a dedicated, read-only MCP listener on the registry host. This is a native
MCP endpoint; the client does not need a local `soulsteads-skillstore` subprocess to
search and inspect reviewed releases.

```sh
soulsteads-skillstore --store ./registry --kind agent token catalog-agent --token-file ./catalog-agent.token
soulsteads-skillstore --store ./registry serve-mcp --port 8766
```

The listener binds to `127.0.0.1` and requires a valid registry bearer token
on every request, including tool discovery. It does not serve `/v1/rpc`.
For another machine, put it behind a trusted, access-restricted HTTPS reverse
proxy. Route `/mcp` to `http://127.0.0.1:8766/mcp`, set the upstream `Host`
header to `127.0.0.1:8766`, and preserve `Authorization`, `Origin` (if sent),
`Accept`, `MCP-Protocol-Version`, `Mcp-Method`, and `Mcp-Name` (for tool
calls and resource reads). Do not strip `Origin` to enable browser requests: this endpoint is for
native clients and rejects requests with an `Origin` header. Disable caching
and apply request limits at the proxy. Do not expose the raw HTTP port or proxy
the separate registry RPC as part of this setup. Use a distinct non-reviewer
token per client; registry tokens are shared credentials if you also run the
registry RPC server.

MCP `2026-07-28` clients use stateless `server/discover` rather than an
`initialize` handshake. Every request sends its protocol version and client
capabilities in `params._meta`, and the HTTP headers must match the request
body. Discovery and `tools/list` return private cache hints. The listener also
keeps the existing legacy Streamable HTTP handshake for clients that negotiate
an earlier supported protocol revision; it never creates MCP sessions.

#### Optional: serve reviewed skill files over MCP

To serve reviewed skill files to clients that support the
[Skills over MCP beta extension](https://modelcontextprotocol.io/extensions/skills/overview),
opt in on the same listener:

```sh
soulsteads-skillstore --store ./registry serve-mcp --port 8766 --skills
```

The catalog lists the latest reviewed release of each eligible skill. Its
`skill://versions/<version>/<name>/SKILL.md` URI and supporting-file URIs stay
bound to that version; a still-reviewed older version can be read by its URI.
The paginated `resources/list` includes every file of each eligible reviewed
version, while `skills/list` shows the latest reviewed release of each skill.
Both Python and Rust report AAC audio as `audio/aac` and SRT captions as
`text/plain` in resource listings and reads. Compressed files retain their
stored bytes.
Clients receive a complete per-file SHA-256 manifest and fetch only the files
they need. Pending and withdrawn packages are not served. Access is checked on
every request. Only enable this on a registry where clients may read every
reviewed package: the flag exposes files as well as metadata. It does not
permit uploads, approvals, installs or server-side script execution.

The extension requires a `2026-07-28` connection. Packages that exceed the
extension's size limit or cannot be represented as a bounded JSON manifest are
not exposed through it. Without `--skills`, clients continue to see just the
two read-only catalog tools.

#### Verify the native client connection

In Hermes, put the token in the profile's private `.env` as
`SKILLSTORE_MCP_TOKEN` and add this entry to `config.yaml`:

```yaml
mcp_servers:
  skillstore_catalog:
    url: https://skills.example.org/mcp
    headers:
      Authorization: "Bearer ${SKILLSTORE_MCP_TOKEN}"
```

Use `hermes mcp test skillstore_catalog` to check discovery, then call
`skillstore_search` and `skillstore_inspect` through the connection. Other
harnesses need native Streamable HTTP and support for bearer headers. This
endpoint returns JSON responses without SSE streams, browser CORS, or OAuth
discovery. Use a trusted certificate on the proxy. Revoke the client with
`soulsteads-skillstore --store ./registry revoke catalog-agent`; new requests using
that actor's token will be denied without restarting the listener.

The network endpoint does not expose drafts, submissions, approvals,
installs, local targets, or private tracking snapshots. Use stdio on the
agent's host for installation, contributions, and local backups. With
network MCP, omitting `version` from `skillstore_inspect` returns the latest
reviewed release; it does not list draft or withdrawn versions.

### Native Hermes Skillstore plugin

Use the native plugin for catalog search, exact-version inspection and preview,
installation, and local status without an MCP server. Install Skillstore from
the same revision as the plugin. Copy [`plugins/skillstore`](../plugins/skillstore)
into the selected Hermes profile as `<HERMES_HOME>/plugins/skillstore`. The
wheel bundles the same directory at `skillstore/hermes_plugins/skillstore`
in its Python installation. Use Hermes' default in-process plugin mode for the
terminal commands below.

Merge these settings into that profile's `config.yaml`, keeping any existing
enabled plugins. Use the actual absolute path to the installed executable and
the path to an existing local registry or the base URL of a trusted registry
served by `soulsteads-skillstore serve` (not a `/mcp` endpoint):

```yaml
plugins:
  enabled:
    - skillstore
  entries:
    skillstore:
      settings:
        executable: /opt/skillstore/bin/soulsteads-skillstore
        store: https://skills.example.org
        agent_install: false
```

For a private registry, put `SKILLSTORE_TOKEN` in the profile's private `.env`,
not in `config.yaml` or the URL. The plugin resolves the token through Hermes
for the active profile and forwards it only to registry commands configured
with an HTTP(S) URL. Authenticated registries outside loopback require HTTPS.
If the registry uses a private CA, set `SSL_CERT_FILE` to the absolute path to
the CA bundle in the profile environment.

Run these in the configured profile, replacing the example skill and version:

```sh
hermes skillstore search demo-skill
hermes skillstore inspect demo-skill 1.0.0
hermes skillstore preview demo-skill 1.0.0
hermes skillstore install demo-skill 1.0.0
hermes skillstore status
```

The plugin targets only the active profile's `skills` directory. Installation
requires a reviewed version and refuses unmanaged copies, local edits, or active
sessions registered with Skillstore. Stop other sessions that use the skills
before replacing them; start a new Hermes session to pick up installed skills.
`status` works offline. The plugin's `status` and `preview` refuse pending
installation recovery rather than changing the profile. If recovery is needed,
run `soulsteads-skillstore status --harness hermes --scope profile --root /path/to/hermes-profile`
directly, using the actual profile directory.

A new Hermes session can use `skillstore_search`, `skillstore_inspect`,
`skillstore_preview`, and `skillstore_status`. Installation from the terminal
does not require agent access. To expose `skillstore_install` to the agent as
well, set `agent_install: true` and start a new session. A model can then
install a reviewed version without a separate confirmation from this plugin.
The manifest lists this optional tool, so Plugin Doctor may warn that it was
not registered under default settings. Use the [backup plugin](#native-hermes-backup-plugin)
for private backups or [stdio MCP](#mcp) for contributions. Do not expose both
the native and MCP catalog tools to the same agent unless you want both surfaces.

### Hermes with a remote registry and local backups

On the **agent host**, install `soulsteads-skillstore` and select the active Hermes
profile. Create an owner-only backup directory (mode `0700`) outside that
profile. Use existing, absolute, non-symlink paths. Put the agent's registry
token under `SKILLSTORE_TOKEN` in the profile's private `.env`, then set this
in the profile's `config.yaml`, replacing the example paths and URL:

```yaml
mcp_servers:
  skillstore:
    command: /opt/skillstore/bin/soulsteads-skillstore
    args:
      - --store
      - https://skills.example.org
      - mcp
      - --harness
      - hermes
      - --scope
      - profile
      - --root
      - /path/to/hermes-profile
      - --backup-dir
      - /path/to/private-backups
    env:
      SKILLSTORE_TOKEN: "${SKILLSTORE_TOKEN}"
```

Run `hermes mcp test skillstore` in that profile to check discovery. The URL is
the registry base URL, **not** a remote `/mcp` endpoint. The MCP process runs
locally over stdio; it searches and downloads from the remote registry but
installs into the agent's local skill directory.
If the child process needs a separate private-CA bundle, list `SSL_CERT_FILE`
under the same `env` mapping with its absolute path. Follow discovery with an
actual search; listing MCP tools does not test registry credentials or TLS.

Once configured, ask Hermes to back up its skills. The opt-in
`skillstore_backup_hermes` tool takes no paths, saves a new archive in the
configured directory, and returns its local path, SHA-256, and file count.
Omit `--backup-dir` to leave the tool disabled. Backups do not contact the
registry, even when it is configured for the other tools. If you also enable
contributions, their staging directory must not overlap the backup directory.

### Contribute a skill through MCP

Add `--source-root` and an existing, absolute staging directory to the MCP
server arguments to enable `skillstore_submit` and `skillstore_propose`. This
works with the same stdio transport, including Hermes. Give this server a
separate agent token when using a shared registry; configure the registry
with `--private-read` if drafts must not be visible anonymously.

1. Put a copy of the intended skill and its supporting files in a dedicated
   staging directory, separate from your live skill root. Check its contents
   for private material. Do not use your home, whole profile, or backup
   directory as the source root.
2. To submit a new version, call `skillstore_submit` with `name`, `path`,
   `version`, `source_uri`, and `revision`. The source URI is a credential-free
   HTTPS URL; the revision identifies the source and is recorded, not fetched.
   To propose a change to an existing release, use `skillstore_propose` with
   `name`, `path`, `base_version`, and `rationale`. In both cases `path` is the
   relative directory of **one** skill, for example `writing/demo-skill`.
   Hidden entries, symlinks, hard links, and special files are refused.
3. Review the pending version or proposal separately. The authorized reviewer
   uses `review` or `proposal-diff` and `decide` through the CLI. Only then
   does the version become installable. MCP never exposes review, approval,
   or withdrawal tools, even if it is started with a reviewer token.

With a directory store, the local process is still trusted. MCP records a
declared `agent` identity (`--actor`, default `mcp-contributor`); it isn't a
security boundary against a process that can write the store directory.

## Tracking-only mode

Use `soulsteads-skillstore tracking` when you want private history and recovery, not a
shared catalog. Tracking does not use a registry, reviewers, Git, or the
network. It can save unpublished skills, local edits, and supporting files.
It never publishes snapshots or makes them eligible for a registry install.
Publishing to a registry is a separate submission and still requires review.
Do not use a tracking snapshot as a managed-target rollback: tracking recovery
creates a new directory for inspection, while rollback replaces one clean,
owned managed target from its retained local snapshot.

### Create and restore private snapshots

Make a dedicated owner-only snapshot directory and a separate private parent
for recoveries. Use absolute paths and point `--skills-root` at the **skills
directory itself**, not the containing profile, home, or project. For Hermes
that is `$HERMES_HOME/skills`; for other harnesses use the actual skills
directory, for example a project's `.agents/skills`. Stop writers to the
skills tree while backing it up.

```sh
mkdir -m 700 "$HOME/skill-snapshots" "$HOME/skill-recoveries"
soulsteads-skillstore tracking --directory "$HOME/skill-snapshots" backup --skills-root "$HERMES_HOME/skills"
soulsteads-skillstore tracking --directory "$HOME/skill-snapshots" list
# Set SNAPSHOT to the snapshot ID printed by backup or list.
soulsteads-skillstore tracking --directory "$HOME/skill-snapshots" restore "$SNAPSHOT" \
  --output "$HOME/skill-recoveries/recovered-skills"
```

### Check the recovery copy

Each backup makes a new owner-only archive. Keep one snapshot directory per
skills tree so their histories stay separate. `list` shows IDs, timestamps,
recorded digests and archive sizes, newest first; it does not verify archive
contents. Restore checks the archive against the SHA-256 in the selected ID
and writes a new `recovered-skills/skills` tree. It does not merge into a live
profile or overwrite an existing directory. Inspect the recovered files before
moving them into use. Preserve the original snapshot ID if you copy an archive
to another private location; keep its filename unchanged.

### Keep the archive private

Only ordinary files and directories in the selected tree are backed up.
Legacy `.skillstore` state at the root is excluded and unsafe entries such as
symlinks are refused. If you put secrets inside your skills tree, the archives
can contain them. Backups are not encrypted or uploaded by Skillstore; don't
put them in a public or synced directory. There is no automatic schedule or
deletion of old snapshots. If a disk error leaves an incomplete recovery
directory, inspect it and retry using a different output path.

## Agent skills and global approval

An agent token can read and update its own library. Give a human a separate
operator token to manage any agent's library. A reviewer token without that
grant can only see revisions explicitly submitted for review, not the agent's
library. These checks apply to the HTTP API even if anonymous global reads are
enabled. The `--actor` option cannot select another identity over HTTP.

### Agent profiles and promotion audiences

Both current services give each agent ID a private profile. In **Agent skills**, open a profile to see skill and revision counts, inspect earlier revisions, download assigned releases or check **Promotion history**. The first save creates the history for a skill. **Use current revision for update** fills in its current revision number. Restoring a previous revision appends its contents to the history.

The Python and native CLIs use the same profile. Connect to the registry URL with the appropriate bearer token for each role. A designated operator adds `--owner ID` to act on a specific profile.

```sh
# As the author
soulsteads-skillstore tracked profile
soulsteads-skillstore tracked list
soulsteads-skillstore tracked save ./demo-skill --expected-revision 0
soulsteads-skillstore tracked save ./demo-skill --expected-revision 1  # after editing
soulsteads-skillstore tracked history demo-skill
soulsteads-skillstore tracked submit demo-skill 2 1.0.0 --agents alpha,beta
soulsteads-skillstore tracked promotions

# As an independent human reviewer, replace ID with the selected ticket ID
soulsteads-skillstore tracked reviews
soulsteads-skillstore tracked review-get ID ./review.tar.gz
soulsteads-skillstore tracked decide ID approve --agents alpha,beta --note "Reviewed revision 2"

# As alpha or beta
soulsteads-skillstore tracked assigned
soulsteads-skillstore tracked assigned-get ID ./demo-skill-1.0.0.tar.gz

# Optional managed adoption in this agent's own skills directory
soulsteads-skillstore preview demo-skill --assigned ID --target ./skills
soulsteads-skillstore install demo-skill --assigned ID --target ./skills
```

Choose **Submit for selected agents** and supply 1–64 distinct, case-sensitive IDs. Check each ID before approval. IDs refer to stable registry identities, including agents provisioned later. Avoid reusing an ID for a different agent. A selected ticket requires a designated human who neither saved nor submitted the revision. The reviewer must confirm the exact list. Use `reject` with that list to decline. Changing the list creates a separate ticket. Each approval pins the submitted bytes, even when the author saves later revisions.

Only the selected profiles and their designated operator can retrieve an assigned package. They receive the artifact identity and approval time. Author history, other recipients and review notes stay private. Reviewers retain access to submitted copies for inspection. To save a separate private copy, inspect the download and upload it to your own profile with the current revision number. Approval does not modify a local harness. Use `--after-id ID` to continue a full page of assignments or promotions.

Use the recipient’s agent token and a registry URL for managed adoption. Select a private target that only this agent uses. Local files and rollback snapshots remain available to anyone who can read that directory. The CLI verifies the assigned ticket, skill name and approved digest, then applies the usual local edit and session checks. If the registry cannot confirm the assignment, installation stops. To adopt a later global release in the same target, replace `--assigned ID` with `--version VERSION` in both commands. The earlier receipt and files remain in local rollback history.

**Submit for global review** or `tracked submit NAME REVISION VERSION` without `--agents` requests publication to everyone with catalog access. A separate decision is required to publish a revision globally, including one previously approved for selected agents. Selected tickets stay in their own private SQLite table. Legacy Python servers cannot display or decide these tickets. Keep the entire private database during migration.

### Provision the intended operator

From the registry host, mint the operator token into a new private file:

```sh
soulsteads-skillstore --store ./registry token operator \
  --tracked-operator --token-file ./operator.token
```

Use the registry's authenticated dashboard: **Agent skills** lets an agent
work in its own library and an operator choose an agent by ID. Upload a
validated Skillstore `.tar.gz` package, or save a local skill directory with
the CLI. Every save names the revision it was based on (use `0` for a new
skill); stale updates are refused rather than overwriting another person's
work. Earlier revisions can be downloaded as archives. Saving a skill does
not read or update the agent's home and does not publish or install anything.

With `SKILLSTORE_STORE` set to the registry URL and `SKILLSTORE_TOKEN` supplied
from the agent's or operator's private credential source:

```sh
soulsteads-skillstore tracked save ./demo-skill --expected-revision 0
soulsteads-skillstore tracked history demo-skill
soulsteads-skillstore tracked get demo-skill 1 ./demo-skill-r1.tar.gz
soulsteads-skillstore tracked submit demo-skill 1 1.0.0
```

Operators pass `--owner AGENT_ID` to those commands. Reviewers use **Agent revision
review** in the dashboard, or `tracked reviews`, `tracked review-get ID OUTPUT`,
and `tracked decide ID approve|reject`.

Skill lists, revision histories, and the pending review queue return up to 200
rows at a time. In the dashboard, use **Load more skills**, **Load older
revisions**, or **Load more submissions**. In the CLI, continue from the last
row of a full page with `tracked list --after-name NAME`, `tracked history NAME
--before-revision REVISION`, or `tracked reviews --after-id ID`. The corresponding
RPC parameters are `after_name`, `before_revision`, and `after_id`.

Only the submitted revision can be
reviewed. Neither the submitter nor the revision's author can approve their
own work under the default review policy. Later private edits don't change a
global release. Approved releases use the ordinary catalog and explicit
preview/install commands. Does not change the standalone local `tracking`
backup commands or expose private libraries through the MCP catalog.

The central registry keeps the private library under `agent-library/`. Include
it in a private, consistent registry backup, with the registry quiesced or
using SQLite's backup API for the database. Don't copy a running SQLite file
alone or distribute the private library with catalog exports.

## Back up an existing Hermes profile to a private registry

Use the [initial Hermes backup connector](initial-hermes-backup.md) to preview
an approved profile and save selected skills as private revision 1. It keeps
existing history intact and does not enable ongoing synchronization.

## Automatically save skill changes

Follow the [multi-agent sync guide](automatic-skill-sync.md) to connect
Hermes, OpenClaw workspaces or Soulsteads Agent Harness. Choose backup,
reviewed updates, group delivery and local filters per agent. A manual save
or a token alone leaves automatic sync off.

## Track skills from Git

Keep each skill in a directory such as `skills/demo-skill/` with its own
`SKILL.md`. Choose either a local checkout or a hosted Git repository. The Git
source and the Skillstore `--store` are separate: either source can be used
with a local or remote registry.

### Local checkout (including a repo with no remote)

```sh
export SKILLSTORE_GIT_REPO=/path/to/skills-checkout
soulsteads-skillstore --store REGISTRY --actor contributor submit-git skills/demo-skill 1.0.0
soulsteads-skillstore --store REGISTRY git-status demo-skill --version 1.0.0
```

This mode works offline and defaults to the checkout's `HEAD`; it ignores
uncommitted and untracked files. Use `--revision` to select a full commit ID,
`refs/heads/...`, `refs/tags/...`, or an already fetched `refs/remotes/...`
ref. The registry records `local:git` instead of your filesystem path. You
can optionally record a credential-free HTTPS provenance URL with `--source`
or `SKILLSTORE_GIT_SOURCE`; checkout mode never contacts that URL. For a
private or SSH-only remote, clone/fetch using your usual Git credentials and
use checkout mode with the desired local ref.

### Hosted repository (direct HTTPS)

No existing checkout is needed for a Git endpoint readable over HTTPS
without credentials. Use `--git-remote` (or `SKILLSTORE_GIT_REMOTE`):

```sh
soulsteads-skillstore --store REGISTRY --actor contributor submit-git skills/demo-skill 1.0.0 \
  --git-remote https://git.example.org/team/skills.git --revision refs/heads/main
soulsteads-skillstore --store REGISTRY git-status demo-skill --version 1.0.0 \
  --git-remote https://git.example.org/team/skills.git --revision refs/heads/main
```

Each invocation fetches one shallow revision into a temporary bare repo on
the CLI host and discards it without checking anything out. Use the final
credential-free HTTPS URL (no redirects) and, for a private CA, set
`SSL_CERT_FILE` to an absolute path to its trusted PEM bundle. `--revision`
defaults to the remote's `HEAD`; explicit branch and tag refs and full commit
IDs are supported, subject to the Git server allowing the fetch. For
`git-status`, pass the same Git URL recorded at submission. A URL returned by
the registry is never used to initiate a fetch on its own. Set only one Git
source environment variable at a time; an explicit `--repo` or `--git-remote`
overrides the environment selection.

### Save several named HTTPS repositories

The native and Python CLIs can read a local TOML file with one entry per repository.
Each entry names a credential-free HTTPS URL and optionally the default ref
or full commit ID. Omit `revision` to use that repository's `HEAD`.

```toml
[sources.team]
url = "https://git.example.org/team/skills.git"
revision = "refs/heads/main"

[sources.docs]
url = "https://git.example.org/docs/skills.git"
revision = "refs/tags/v1.0.0"
```

Save this as an owner-only file (mode `0600`) under your Soulsteads
Skillstore directory, and set `SKILLSTORE_GIT_SOURCES_FILE` to its absolute
path. `git-sources` lists the configured names, URLs and refs without opening
a registry or contacting Git.

```sh
export SKILLSTORE_GIT_SOURCES_FILE="$HOME/.soulsteads/skillstore/git-sources.toml"
soulsteads-skillstore git-sources
soulsteads-skillstore --store REGISTRY --actor contributor submit-git skills/demo-skill 1.0.0 \
  --git-source team
soulsteads-skillstore --store REGISTRY git-status demo-skill --version 1.0.0 \
  --git-source team
```

`--git-source` selects exactly one named repository. It cannot be combined
with `--repo` or `--git-remote`. An explicit `--revision` overrides the
selected entry's default. `git-status` requires the selected URL to match the
URL recorded for that release. Credentials and Git write access are not part
of this configuration: use the checkout workflow above for repositories
that require Git credentials. The Rust preview continues to use the explicit
checkout or HTTPS remote options.

In either mode, `git-status` compares both the resolved commit and the skill's
package digest with the recorded version, and does not submit anything. To
publish an update for review, submit the new revision as a new version. Every
submission stays pending until independently approved. No background polling,
Git pushes, automatic approval, or installation occurs. Keep private skill
backups separate from version-controlled skills.

## Native targets

### Plan the target before changing files

Use `target` to print a JSON plan with the harness, scope, absolute root,
absolute target, and `managed_install` flag. Supply an existing directory
other than `/`. Named paths reject `..`, symlinks, and non-directory path
components. Planning leaves native configuration untouched and works without
profile lookup, store access, or directory creation.

```sh
soulsteads-skillstore target --harness codex --scope project --root .
soulsteads-skillstore --store ./registry install demo-skill --version 1.0.0 \
  --harness codex --scope project --root .
```

### Supported target directories

| Harness ID | Scope | Supply as `--root` | Directory under root | `managed_install` |
| --- | --- | --- | --- | --- |
| `codex` | project | Project directory | `.agents/skills` | true |
| `codex` | profile | OS user home | `.agents/skills` | true |
| `claude-code` | project | Project directory | `.claude/skills` | true |
| `claude-code` | profile | OS user home (default config layout) | `.claude/skills` | true |
| `hermes` | profile | Explicit `HERMES_HOME` | `skills` | true |
| `openclaw` | project | Explicit workspace directory | `skills` | true |
| `openclaw` | profile | Explicit `OPENCLAW_STATE_DIR` | `skills` | true |
| `opencode` | project | Project directory | `.opencode/skills` | true |
| `opencode` | profile | Exact XDG `opencode` config directory | `skills` | true |
| `pi` | project | Project directory | `.agents/skills` | true |
| `pi` | profile | Explicit Pi agent directory, e.g. `~/.pi/agent` | `skills` | true |
| `soulsteads` | profile | Exact tracked Agent Home directory | `skills` | false |
| `soulsteads-harness` | profile | Operator-managed Harness profile with a configured `skills` root | `skills` | true |

Managed targets accept the named arguments on `install`, `preview`, `status`,
`rollback`, `uninstall`, `migrate-state`, `session-begin`, `session-end`, and
`mcp`. Named, explicit, and MCP operations for the same path share the same
receipts and lock. Advisory entries give the intended path but do not enable
the managed lifecycle. See [tested runtime versions](support.md#native-discovery).

Explicit `--target` remains available for staging or operator-configured
roots. Verify the runtime scans only the intended root and not its sibling state.

## Tracked Agent Homes

Do not use generic target management to bypass ownership in a tracked Agent
Home. Stage the reviewed package outside the Home and import its skill directory.

```sh
soulsteads-skillstore --store ./registry install my-skill --version 1.0.0 --target STAGING
soulsteads skill install AGENT STAGING/my-skill
```

Import only the skill directory and leave Skillstore's state beside staging.
For a separate, operator-managed Agent Harness profile, choose
`--harness soulsteads-harness --scope profile --root /srv/agent` and configure
`/srv/agent/skills` in the Harness configuration. Keep tracked Agent Homes
under their own native import workflow.

## Updates, proposals, and sessions

### Reviewed release and locally managed target update

Keep registry review and target replacement as two decisions. A contributor
submits a version or proposal; a different authorized reviewer inspects the
content and approves the exact digest; then an operator previews and adopts an
exact reviewed version in one selected target. An operator can also opt in to
[automatic updates](automatic-skill-sync.md) on the agent host for clean,
managed installations. The registry never pushes files to an agent.

#### Prepare for a safe target change

Before a target change, stop every real skill consumer, check `status`, and
resolve any pending target transaction. `session-begin`/`session-end` add a
separate registration guard for cooperating consumers; they do not discover an
unregistered process. While any registration remains active, install, rollback,
removal, and state migration are refused. After process loss, inspect the
consumer and use `session-end` only once it is stopped. Keep local edits in a
separate copy before an install or rollback; Skillstore refuses to overwrite
them rather than guessing which bytes should win.

#### Inspect, review and adopt an exact version

Submit a new version, have a different authorized human reviewer approve it,
then preview and install it selectively. `install` targets one exact version.
Future updates require another install or a local sync policy. Skillstore
refuses to overwrite unowned
directories or local edits. Keep edits in a separate copy before restoring the
installed version to its original bytes or submitting a proposal.
`diff NAME OLD NEW` shows release changes. `propose NAME DIRECTORY
--base-version VERSION --rationale TEXT` creates
an unpublishable proposal. Review its `proposal-diff ID`; an authorized reviewer
uses `decide ID accept --version NEW_VERSION --note TEXT` to publish, or `reject`
to retain the rejected proposal without releasing it. Agent identities cannot
approve proposals or versions. `withdraw NAME VERSION --reason TEXT` prevents
new installation of a reviewed version while retaining evidence.

#### Track active consumers

`session-begin LABEL --target DIR` registers use of a target and returns an ID.
Install, rollback, removal, and state migration are refused while any registered
session remains active.
Use `session-end ID --target DIR` after it exits. The registry cannot detect
unregistered sessions: stop them before changing their skill directory. A stale
registration is deliberately retained after process loss; inspect `status` and
end it explicitly only when its consumer is stopped.

## Recovery and backup

Choose your recovery path before touching private state.

| What you need to recover | Use |
| --- | --- |
| A separate private skills copy | [Tracking-only mode](#tracking-only-mode) or [Hermes archive](#back-up-one-hermes-profiles-skills). |
| A clean managed target's previous installed version | [Managed rollback](#recover-a-managed-target-or-registry). |
| An interrupted install or remove | Inspect the managed target's retained transaction and run the normal recovery checks. |
| Interrupted registry review/publication metadata | Reopen the registry and inspect its own write-ahead recovery. |

These paths are not interchangeable: a private archive is not a reviewed package.

### Back up one Hermes profile's skills

You can create the same archive without MCP, a registry, or a token. The output
parent must already exist, be owner-private, and be outside the profile. Use
absolute paths with no symlink components:

```sh
soulsteads-skillstore backup-hermes --profile-root /path/to/hermes-profile \
  --output /path/to/private-backups/hermes-skills.tar.gz
```

The mode-`0600` archive contains the configured profile's `skills/` tree,
including locally edited skills and their supporting files. It excludes the
rest of the profile, project skill roots, and Skillstore lifecycle state. Any
private material stored *inside a skill* remains in the archive. No upload,
encryption, or automatic pruning is performed. Quiesce skill writers while
backing up; this is not an atomic snapshot. Links and special files are
refused. Limits are 10,000 files, 20,000 total entries, 32 levels, 64 MiB per
file and 512 MiB total input. A failed write can leave a private `.partial`
file but never overwrites an archive.

Restore a trusted archive to a **new** directory in an existing private
parent, using the digest recorded when you made the backup:

```sh
soulsteads-skillstore restore-hermes /path/to/private-backups/hermes-skills.tar.gz \
  --sha256 "$BACKUP_SHA256" --output /path/to/private-backups/recovered
```

The command validates the archive before creating `recovered/skills`. It
restores ordinary files with owner-only permissions and preserves executable
bits for the owner. It does not merge, execute files, or restore Skillstore
receipts. Inspect the staged skills before moving them into a stopped,
unmanaged or fresh Hermes profile. If a disk write fails, discard or inspect
the incomplete staging directory and retry with a different output path.

### Native Hermes backup plugin

The plugin in [`plugins/skillstore-backup`](../plugins/skillstore-backup)
works without a registry or MCP server. Install Skillstore, then copy that
directory to `<HERMES_HOME>/plugins/skillstore-backup`. The wheel also includes
it under `skillstore/hermes_plugins/skillstore-backup` in the installed Python
environment. Enable it by merging these settings into the selected profile's
`config.yaml`. Use the actual absolute path to the installed executable and
an existing owner-only backup directory outside the profile.

```yaml
plugins:
  enabled:
    - skillstore-backup
  entries:
    skillstore-backup:
      settings:
        executable: /opt/skillstore/bin/soulsteads-skillstore
        backup_dir: /path/to/private-backups
        agent_backup: false
        auto_backup: false
```

```sh
hermes skillstore-backup backup
hermes skillstore-backup restore ARCHIVE_BASENAME --sha256 "$BACKUP_SHA256"
```

The restore command creates a fresh recovery directory alongside backups; it
never overwrites a live skill. To let the agent itself create backups, set
`agent_backup: true` and reload the plugin. This exposes only the no-argument
`skillstore_backup_skills` tool. Restore remains a terminal command.

#### Configure an optional automatic archive

To keep backups automatically, give each opted-in profile a **separate** private
`backup_dir`, set `auto_backup: true`, and reload the plugin. No model tool or
MCP server is needed. The plugin checks the local profile skills after a
successful, non-staged `skill_manage` call and after a real Curator run. A
failed batch or dry run does not trigger a backup. On Hermes versions with
plugin idle tasks, `reconcile` also checks on the first eligible maintenance
pass and about hourly while Hermes is running and the profile has been idle
for at least five minutes. This covers direct file edits and other changes the
hooks do not see. Check that task with `hermes plugins idle-tasks skillstore-backup`.
On versions without idle-task support, the hooks still work but there is no
periodic check.

Automatic backups use `hermes-auto-<SHA256>.tar.gz` in `backup_dir`. A check
retains a new archive only for distinct contents, paths, and permission modes;
timestamps and hidden entries directly under `skills/` do not count. An
unchanged or previously saved tree reuses its verified archive, not a new
history entry. Deleted skills remain recoverable from older archives; use the
hash in the archive name with the same `restore` command. For an on-demand
check with the same behavior, use the installed CLI:

```sh
soulsteads-skillstore backup-hermes --profile-root /path/to/hermes-profile \
  --if-changed-to /path/to/private-backups
```

#### Diagnose a failed automatic backup

A hook checks synchronously, with a 30-second subprocess limit. Backup errors
are logged and do not undo or fail a Hermes skill edit. Automatic backups need
an atomic no-replace rename on the destination filesystem (supported on Linux
and macOS); they refuse to publish if it is unavailable. Failed attempts can
leave owner-only `.skillstore-auto-backup-*.partial` files. After three such
files, stop backup writers and inspect the partials. Move aside only ordinary,
single-link partials before retrying; do not remove verified archives.

#### Handle a verified legacy extra link

An archive made by an earlier hard-link-based build can still have an extra
staging link, even if the partial was moved elsewhere on the same filesystem.
Automatic backups refuse to reuse a multiply linked archive. With writers
stopped, verify the final archive's SHA-256 against its name and confirm the
suspected partial and final name are both regular, owner-private files with
the same device and inode and exactly two links. If you want to retain the
partial separately, copy it into a private directory as a new file and verify
its digest; renaming it does not remove the link. Unlink **only the verified
partial alias**, not the digest-named archive. Confirm the final archive now
has one link and the same SHA-256 before trying again. If you cannot identify
that extra link, preserve the files and investigate rather than guessing.

This is best-effort local recovery, not an atomic snapshot across concurrent
writers, an off-host backup, or a sync to the registry's private **Agent
skills** library. Nothing is submitted to the shared catalog, and old backups
are not pruned.

### Recover a managed target or registry

This is different from [tracking-only recovery](#tracking-only-mode) and
from a `backup-hermes` archive: it resumes a locally managed target operation
or restores its retained target history. It does not obtain a newer registry
release and it does not make an archive a reviewed package.

#### Restore or remove one managed version

`rollback NAME VERSION --target DIR` restores an earlier local snapshot, including
its recorded provenance, without contacting the registry. Local edits still
block replacement: preserve them first. History is retained, including the bad
version, for inspection. A rollback may intentionally recover a version later
withdrawn upstream; the offline receipt is historical evidence, not current approval.

A private assignment and a global release can share a name and version but
have different contents. If multiple digests match, rollback stops without
replacing the files. Run `status --target DIR`, identify the desired entry in
`history` by its receipt and provenance, and copy its full digest, including
the `sha256:` prefix. Run `rollback NAME VERSION --digest DIGEST --target DIR`
or pass `digest` to the `skillstore_rollback` MCP tool. An unknown digest
is refused. Repeated copies of the same digest use the newest matching receipt.

`uninstall NAME --target DIR` removes a clean, owned skill and keeps the last
version and prior history. `status` shows it under `removed`, and `rollback`
can restore any retained version without contacting the registry. Removal
refuses unowned files, local edits and active registrations.

#### Recover the correct transaction

Interrupted install/update/removal operations retain `transaction.json` in the
state directory and any staged or previous trees. The next target operation
verifies digests and completes that transaction. It refuses conflicting edits
instead of deleting them. Do not manually delete the metadata or backups.
Registry review/publication metadata uses a write-ahead journal and idempotent
audit events. Reopening the store completes an interrupted metadata transaction.
These are separate recovery domains: target `transaction.json` protects a
selected local skills directory, while the store journal protects registry
metadata. Any failed mutation in either domain may have taken effect: inspect
the applicable target or store before retrying.

#### Recover private revision history

On startup the native registry listener checks the private library before it
reports readiness. SQLite can roll back an interrupted save in a recognized
library. Wait for an active writer to finish before restarting the listener.
The standalone `verify` command checks the global registry. After a restart,
also check `tracked profile`, `tracked history NAME` and a saved download
with the appropriate agent token.

If startup still fails, stop all writers and preserve a private copy of the
whole registry, including `agent-library/` and all SQLite sidecars. Never
delete a journal to force startup. A database without a recognizable header
can occur if an older build stopped during its first save. Use a compatible
runtime on a separate copy to recover or restore a known-good, consistent
backup. Check the last committed revision before retrying a save.

#### Back up or restore a consistent store and target

`status` does not initialize an unused target. On an existing managed target it
can complete an interrupted transaction. Stop clients and the registry server
before copying the registry, the entire target, and its sibling state directory
(`.skillstore-<target basename>`) to a private backup. For a legacy target include
its internal `.skillstore`. Restore the corresponding directories together to
empty locations, preserving their relative names and private state permissions.
Run `soulsteads-skillstore --store RESTORED verify` and `soulsteads-skillstore status --target RESTORED_TARGET`
and inspect sessions before resuming. State and skills must be on the same
filesystem. Hash chains detect accidental edits; they are not signatures or
protection against an administrator replacing the whole store.

### Migrating legacy targets

Stop the harness and all Skillstore clients (including long-running MCP
servers). Back up the target first. Inspect with explicit `status --target DIR`
to finish any pending transaction. After each consumer stops, run
`session-end SESSION_ID --target DIR` for its old registration.
Run `soulsteads-skillstore migrate-state --target DIR`, then
check `status` again. The command moves state and its lock as one directory on
the same filesystem; it leaves the installed skills and retained receipt bytes
unchanged. If it reports an I/O failure, inspect and retry the same command;
do not move or merge state by hand. Both placements being present is a conflict.
Do not use an older Skillstore executable to access external state. The native
CLI requires migration before named target operations. Only explicit `status`
and `session-end` can access embedded state for recovery. The older Python
CLI also accepts legacy state for the Codex project target.
