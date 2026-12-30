# Back up and update skills across agents

Current Python and Rust builds support the same registry, dashboard, plugin
files and `auto-sync` request. Use the client, registry and host adapter from
this source revision. Earlier published builds can lack these commands.

![The agent directory shows private revision counts, blocked work and recent reports for four example agents.](../assets/agent-directory.png)

## Connect an agent

1. On the registry host, [create the registry and reviewer](usage.md#shared-registries).
   A human who manages several agents needs a [tracked operator token](usage.md#provision-the-intended-operator).
   Keep a separate human reviewer for shared releases.
2. Sign in as that operator. Open **Agent skills → Set up an agent**. Choose
   Hermes, an OpenClaw workspace or profile, or Soulsteads Agent Harness.
   Give each independent library a stable, distinct agent ID, private profile,
   and token. The ID must match the actor on that agent token.
3. Enter the registry URL as seen from the agent, absolute paths on its host,
   and any local skill limits. Enter the actual executable path on that agent
   host: ordinary installations use `~/.soulsteads/bin/soulsteads-skillstore`.
   Expand the home directory to an absolute path, including on macOS. Keep
   the token in that agent's private directory (for example under its own
   `~/.soulsteads/skillstore/`); no system-wide directory is needed. The
   examples below use illustrative Linux home directories; substitute your
   actual host paths. Use HTTPS outside loopback. For a first backup,
   [preview the local files](#preview-a-backup-offline) first. Choose
   **Automatic sync on an agent** and **Generate configuration**. The page
   builds the examples locally. It never reads a credential file or writes
   an agent configuration.
4. For a new agent, run the generated token command on the **registry host**
   using the actual registry directory. Transfer the file privately to the
   **agent host**. Use mode `0600` or `0400`, owned by the agent's OS account,
   outside the skills tree and sync state. Never paste the bearer into YAML,
   TOML, JSON, a registry URL, or a command argument.
5. On the **agent host**, export the matching plugin, if needed, then merge
   the settings into the existing profile. Keep existing plugins, agents,
   roots, and permissions. Review the files eligible for backup before enabling
   the integration. The first pass can save existing skills.
6. Open **Agent skills → Open library → Refresh sync report**. Check entries
   and revision history. Use **Why sync was blocked** to inspect issues.
   For exact local results, choose **Set up sync → Generate for → One manual
   sync pass**. Save its JSON privately on the agent host and run
   `soulsteads-skillstore auto-sync < request.json`. This runs a real pass.

### Preview a backup offline

Under **Generate for**, select **Offline backup preview**. Supply the
profile directory, the OpenClaw workspace if applicable and any include or
exclude list. Generate the request and save it as `request.json` in a private
directory on the agent host. Run this command there.

```sh
soulsteads-skillstore auto-sync --preview < request.json
```

The result lists local backup candidates with their file counts and sizes,
blocked names with a reason, and a skipped count. Inspect the actual files
for secrets before enabling backup. The preview checks package validity,
permissions, known sensitive files and credential patterns. It does not
read the token file or sync journal, write state, contact the registry,
install updates or check for conflicts with older backups.

The generated request also sets `"preview": true` so it stays offline if
you forget the flag. You can use `--preview` on an ordinary manual profile
request with backup enabled as well. Resume and named enrollment requests
cannot be previewed.

### Choose what an agent may sync

| Local policy | Effect |
| --- | --- |
| `backup: true` | Save eligible new and changed skill directories as private revisions, including their supporting files. Local deletion and renaming preserve previous history. |
| `catalog_updates: true` | Update clean managed catalog installs from this registry to newer, reviewed versions. Install the initial catalog version yourself. |
| `groups: [docs]` | Join up to 16 configured groups as a publisher or recipient. A recipient can get a first installation and later updates after review. |
| `include: [write-docs, release-check]` | Limit all three actions to the listed names. |
| `exclude: [draft-tools]` | Leave these names under manual control for all three actions. |

Set at least one of the first three options. Omitted switches are off.
Use **one** of `include` or `exclude` with 1–128 distinct skill names, or omit
both to select all eligible names. Names use lowercase letters and digits,
with single hyphens between words, up to 64 characters. Filtering stops
future local sync for that name. Existing revisions, review grants and files
remain. Choose named enrollment below if a single skill should submit a
particular catalog review version.

### Set time limits for a busy registry

**Registry request timeout in seconds** sets `request_timeout_secs` in
`profile_sync` or Harness's `[skills.sync]`. It defaults to 10 seconds
and accepts 1–60. **Sync timeout in seconds** sets `timeout_secs` for
the whole host pass. It defaults to 25 seconds and accepts 1–300.
A pass can make several registry requests. The host stops the helper at
the overall limit even while a request is pending. The manual CLI uses
the per-request setting without the host timer.

If the final report times out, check the private history and rerun the
same pass with the journal intact. A confirmed revision stays in history
even if the client never received its report confirmation.

### Hermes profile

In the chosen profile, create an owned `plugins` directory if necessary.
Run the installed CLI as the profile owner. The destination must be new.
For an upgrade, export to a separate staging directory, compare the files
and replace the old adapter while the host is stopped.

```sh
profile="${HERMES_HOME:-$HOME/.hermes}"
mkdir -p "$profile/plugins"
soulsteads-skillstore sync-plugin hermes "$profile/plugins/skillstore-sync"
```

Merge the following into `config.yaml`. `auto_sync: true` and `profile_sync`
opt this profile into an initial pass at plugin registration. Hermes checks
fresh sessions, settled successful `skill_manage` changes, completed curator
runs and eligible idle periods. The interval defaults to 60 minutes and accepts
60–1440 minutes. Hermes must support plugin idle tasks for that last check.

```yaml
plugins:
  enabled: [skillstore-sync]
  entries:
    skillstore-sync:
      settings:
        auto_sync: true
        registry: https://skills.example.org
        owner: atlas
        executable: /home/atlas/.soulsteads/bin/soulsteads-skillstore
        token_file: /home/atlas/.soulsteads/skillstore/atlas.token
        timeout_secs: 25
        interval_minutes: 60
        profile_sync:
          backup: true
          catalog_updates: true
          request_timeout_secs: 10
          groups: [docs]
          exclude: [draft-tools]
```

### Multiple OpenClaw workspaces

Run `soulsteads-skillstore sync-plugin openclaw /srv/agent/plugins/skillstore-sync`
under an existing owned parent directory. Merge these entries into
`openclaw.json` and reload the gateway. Match `agent` to an OpenClaw ID
and `owner` to a registry agent. Set an explicit absolute workspace for each.
A gateway accepts up to 32 bindings. Each needs a distinct agent ID, owner
and non-overlapping skills tree. A shared OpenClaw state directory can use
one `profile` binding for its shared skills.

```json
{
  "agents": {
    "list": [
      {"id": "editor", "workspace": "/srv/agents/editor"},
      {"id": "research", "workspace": "/srv/agents/research"}
    ]
  },
  "plugins": {
    "allow": ["skillstore-sync"],
    "load": {"paths": ["/srv/agent/plugins/skillstore-sync"]},
    "entries": {
      "skillstore-sync": {
        "enabled": true,
        "config": {
          "bindings": [
            {
              "agent": "editor", "scope": "workspace", "owner": "piper",
              "registry": "https://skills.example.org",
              "token_file": "/home/openclaw/.soulsteads/skillstore/piper.token",
              "executable": "/home/openclaw/.soulsteads/bin/soulsteads-skillstore",
              "interval_minutes": 5, "timeout_secs": 25,
              "profile_sync": {"backup": true, "catalog_updates": true, "groups": ["docs"]}
            },
            {
              "agent": "research", "scope": "workspace", "owner": "robin",
              "registry": "https://skills.example.org",
              "token_file": "/home/openclaw/.soulsteads/skillstore/robin.token",
              "executable": "/home/openclaw/.soulsteads/bin/soulsteads-skillstore",
              "profile_sync": {"backup": true, "include": ["research-notes"]}
            }
          ]
        }
      }
    }
  }
}
```

The gateway checks at startup, fresh sessions, after successful edits and
at an interval of 1–1440 minutes (default 1). It combines nearby edits into
one pass. Each binding can set its own time limits. At most four background
helpers run together per gateway. For a fresh session, the gateway runs
that agent's queued check immediately or waits for its current pass. A
helper's timeout starts when it launches. Stopping the gateway cancels
queued and running checks.

### Soulsteads Agent Harness

Use a compatible Harness source build with a standalone profile. Merge into
a trusted `agent.toml` and set the zero-based index of its `skills` directory.
Harness invokes the installed CLI directly.

```toml
[agent]
id = "scout"

[skills]
roots = ["/srv/scout/skills"]

[skills.sync]
root_index = 0
registry = "https://skills.example.org"
token_file = "/home/scout/.soulsteads/skillstore/scout.token"
executable = "/home/scout/.soulsteads/bin/soulsteads-skillstore"
backup = true
catalog_updates = true
groups = ["docs"]
on_start = true
required = false
timeout_secs = 25
request_timeout_secs = 10
```

Run `soulsteads-harness --config agent.toml skill-sync --check` to check the
local setup without contacting the registry. Drop `--check` to sync now.
`on_start` runs before new sessions discover skills. Resuming an existing
session preserves its pins. `required = true` stops startup on sync failures
or blocked work. `skills.approval = "deny"` disables sync. Keep credentials,
skill state and executable outside writable tool workspaces. Use a dedicated
ordinary profile outside trusted launches, goal runs and tracked Agent Homes.

### Share a private skill with a group

1. As the operator, open **Sync groups → Create sync group**. Choose a
   registered publisher, 1–64 registered recipients and 1–32 skill names.
   The registry allows 128 groups. Only one group can supply a particular
   skill to a given recipient.
2. Add the group ID to the publisher's local policy with backup enabled and
   to each recipient's policy. Include the chosen skills in any local filters.
   **Check setup and approvals** shows who last reported the group enabled,
   the latest backed-up revision, the review state and the available revision.
3. On the publisher's next pass each eligible private head opens a review for
   exactly those recipients. An independent human uses **Agent revision review**
   to inspect the package, confirm the audience and approve or reject it.
4. Recipients pull the latest approved group revision on their next pass.
   Pending and rejected revisions leave the last approved revision available.
   Global publication requires a separate submission and approval.
5. Choose **Refresh delivery status**. Expand the confirmation count for
   each revision to see which recipients reported a clean installation
   on their last pass. A new approval resets the count. An older report,
   local exclusion, edit or uninstall can leave a recipient unconfirmed.
   Check the report time and open the recipient's library for guidance.
   Confirmation reflects the agent's report at that time. It cannot
   establish what is currently running on a disconnected host.

Editing the publisher, recipients or skills creates a new group generation
and closes outstanding reviews for the old generation. Deletion stops new
delivery. Both preserve installed files and previously approved individual
access. Never recycle an agent ID for an unrelated identity. When the operator
changes the publisher, the new publisher's revisions need fresh independent
review. Recipients can adopt that approved revision even if its revision
number is lower than the old publisher's; the numbers are independent.
The receipt records its publisher and generation, and keeps earlier receipts
for recovery. Rollback protection still compares revisions within the same
publisher, including retained history. An ambiguous earlier receipt is held
for explicit local recovery instead of guessing its publisher.

Use these equivalent CLI operations with `SKILLSTORE_STORE` set to the
registry URL and `SKILLSTORE_TOKEN` set from the operator's private file.
Read `generation` from `tracked groups` before editing, inspecting or
deleting a group. Supply the exact current value where shown. In the
`group-status` result, each recipient's `confirmed` list names the group
skills that match their latest approved revisions.

```sh
soulsteads-skillstore tracked agents
soulsteads-skillstore tracked sync-status --owner atlas
soulsteads-skillstore tracked group-save docs --publisher atlas --agents piper,scout --skills write-docs
soulsteads-skillstore tracked groups
soulsteads-skillstore tracked group-status docs --expected-generation "$generation"
```

To edit, repeat `group-save` with the full new definition and
`--expected-generation "$generation"`. To stop delivery run
`tracked group-delete docs --expected-generation "$generation"`.
Use `tracked agents --after-owner ID` after a 200-row page. An agent may
use `tracked sync-status` to read its own report.

### What is saved and what stays local

* Profile backup scans `<root>/skills`, up to eight path components,
  8,192 entries and 1,024 skill names. Use one unique directory name
  matching each `SKILL.md`. Keep unmarked third-party copies outside the
  selection. Hermes bundled names, recognized Hub and ClawHub installs,
  hidden directories and Skillstore-managed installs are skipped. Links,
  duplicate names, unsafe files and invalid packages block affected work.
* Use owned private directories and ordinary files. Credential checks are
  limited. Review packages before enabling backup and keep secrets outside
  the tree. A first pass adopts a matching private head. A differing head
  blocks upload until the histories are reconciled.
* The latest report stores runtime, enabled modes, group IDs, filter type,
  counts, recognized issue codes and server time. For approved group
  installations, the client also confirms the registry's assignment IDs.
  Local file lists, skill filters, paths, per-skill errors and credentials
  stay out of the report. Saved revisions
  do include the submitted package. A missing or old report cannot establish
  whether a host is running.
* Local edits, conflicting installs and registered active sessions prevent
  replacement. Rollback protects an earlier version from reapplying a release
  already in local history. A newly reviewed version can still advance it.
  Explicit group uninstall prevents automatic reinstallation. Manual
  assignments remain under manual control. Keep the install receipts and
  private journal. Disable the plugin or remove the local policy to pause.

## Named enrollment and discovery

Use these settings for an explicit starting revision, per-skill review
versions, or enrollment of only newly authored children in one directory.
Choose this mode separately from `profile_sync`. The portable `sync.py` supports
these settings. Profile-wide backup and managed updates require the installed
Python or Rust CLI.

## Prepare the registry and profile

1. Create or choose an authenticated Skillstore registry. Use HTTPS for a
   registry outside loopback. Keep the registry's existing reviewer policy.
2. Mint a dedicated agent bearer for the profile. On the registry host, use the
   local registry directory, the agent ID you intend to enroll, and an unused
   token file in a private directory.

   ```sh
   soulsteads-skillstore --store /srv/skillstore --kind agent token my-agent \
     --token-file /path/to/private/my-agent.token
   ```

   Make the token file available to the client profile's operating-system user
   with mode `0600` or `0400`. Keep it outside the skills tree. Put only the
   absolute file path in plugin configuration. Use a distinct reviewer account
   for the pending queue.
3. Choose skill names to enroll. Set `expected_revision: 0` to start a private
   history for a new name, or obtain the exact current revision with
   `soulsteads-skillstore tracked history NAME` as that agent. A skill must have
   a valid `SKILL.md` whose name matches its enrolled name. A skill in a
   category can use a relative `path`, such as
   `documentation/my-skill`, beneath the selected `skills/` directory.

### Install matching plugin and helper files

Use the plugin and helper from the same Skillstore distribution. The Python
wheel installs the Hermes plugin under
`skillstore/hermes_plugins/skillstore-sync` and the OpenClaw plugin under
`skillstore/openclaw_plugins/skillstore-sync`. In a source checkout, they are
under `plugins/skillstore-sync` and `integrations/openclaw/skillstore-sync`.

## Hermes

Install the whole `skillstore-sync` plugin directory under the selected profile's
`plugins/` directory. Add the plugin to that profile's existing
`plugins.enabled` list and configure its entry in `config.yaml`.

```yaml
plugins:
  enabled:
    - skillstore-sync
  entries:
    skillstore-sync:
      settings:
        auto_sync: true
        executable: /absolute/path/to/soulsteads-skillstore
        registry: https://skillstore.example.org
        owner: my-agent
        token_file: /path/to/private/my-agent.token
        skills:
          my-skill:
            expected_revision: 0
```

### Verify the Hermes reconciliation activity

The plugin checks successful, settled Hermes skill edits and completed curator
runs. A new session and the native plugin idle task reconcile saved changes
after interruptions or external edits. Check the task with
`hermes plugins idle-tasks skillstore-sync` in the selected profile. A fresh
Hermes host reads updated plugin settings.

Hermes can run the bundled Python helper in its existing interpreter. To select
a native Skillstore build that includes the `auto-sync` command, add
`reconcile_command: [/absolute/path/to/soulsteads-skillstore, auto-sync]`
under `settings`.

## OpenClaw

Add the plugin directory to `plugins.load.paths` in the selected OpenClaw
profile. Include `skillstore-sync` in the profile's plugin allowlist and
enable its entry. Keep your other existing plugin entries. Select one configured
agent and scope in the plugin settings.

```json
{
  "plugins": {
    "allow": ["skillstore-sync"],
    "load": {
      "paths": ["/absolute/path/to/openclaw/skillstore-sync"]
    },
    "entries": {
      "skillstore-sync": {
        "enabled": true,
        "config": {
          "agent": "main",
          "scope": "workspace",
          "registry": "https://skillstore.example.org",
          "owner": "my-agent",
          "token_file": "/path/to/private/my-agent.token",
          "executable": "/absolute/path/to/soulsteads-skillstore",
          "reconcile_command": [
            "/absolute/path/to/python3",
            "/absolute/path/to/hermes_plugins/skillstore-sync/sync.py"
          ],
          "skills": {
            "my-skill": {"expected_revision": 0}
          }
        }
      }
    }
  }
}
```

Set `agents.defaults.workspace` or the named agent's `workspace` to an
absolute directory for workspace scope. Use `"scope": "profile"` to enroll
skills in the selected OpenClaw state directory instead. The hook observes
successful native file edits and applied Skill Workshop changes for the selected
agent. The Gateway groups nearby edit events and checks enrolled skills at
startup and during idle operation. An embedded `openclaw agent --local` turn
also reconciles native edits. Reload or restart the selected runtime after
changing plugin settings.

The example uses Python 3.11 or newer on Unix for the bundled portable helper.
When the deployed Skillstore binary includes `auto-sync`, set
`"reconcile_command": ["/absolute/path/to/soulsteads-skillstore", "auto-sync"]`
to use the native helper directly.

## Opt a version into review

Add `review_version` under a single enrolled skill. This example proposes
version `1.2.0` for the next changed private revision.

```yaml
skills:
  my-skill:
    expected_revision: 0
    review_version: "1.2.0"
```

Keep the original `expected_revision` in the profile configuration after
enrollment. The local journal follows subsequent saves from that starting
revision. A configured version is assigned to one revision. Pick a new version
when a later revision is ready for review. Removing `review_version` pauses
pending submission retries for that version and private saves continue. A
submission that already reached the registry stays in the review queue until a
reviewer decides it.

Automatic review requires a registry that supports guarded submissions.
For each owner and skill, the registry checks the version inside the same
transaction as it creates the ticket. An exact previously submitted revision
and version always resolves to its original ticket. A version already used
for a different revision yields `review-version-conflict`. The private save
still succeeds, and the conflicting review intent is closed. Choose an
unused version for your next edit, or submit the exact private revision
manually under an unused version.

In the dashboard, open **Agent skills → Show revisions** and use
**Submit for global review** on that revision. The result appears next to
the form. If the request result is uncertain, ask the reviewer to check
the owner, skill, revision and version. Retrying the exact revision and
version returns the same ticket if the registry already received it.

When a generated version collides with an earlier fixed-version intent in
the profile, the helper keeps that original intent and saves the new
revision privately. The next generated version can resume review without
changing the policy.

If the hook reports `review-guard-unsupported`, upgrade the registry and
helper together. The hook keeps outstanding review intents for exact retry.
Private saves can continue until the configured review policy reaches its
pending limit. The corresponding local skill edits remain available during
the pause. Remove the review policy if you need to continue saving privately
while the registry is awaiting upgrade.

Use `review_prefix` to request review for every future save of a skill.
It replaces `review_version` for that skill. For example,
`review_prefix: "1.4.0-review.team-a"` assigns revision 3 the version
`1.4.0-review.team-a.3`. Choose a different prefix for distinct release
owners. The registry's pending queue does not reserve a published version.
If an approval encounters a published-version collision, an authorized user
can submit the same private revision under an available version with
`soulsteads-skillstore tracked submit NAME REVISION VERSION`. The reviewer
can then reject the superseded ticket.

Changing or removing the prefix pauses unresolved submissions authorized by
the old prefix. Restore that exact setting to resume them. The hook retires
locally confirmed generated review intents after the registry returns the
ticket. If eight generated intents remain unresolved for one skill, resolve
them under their original settings or remove the prefix to continue saving
privately. The reviewer still decides whether to approve each proposal.

## Discover newly authored skills

Create a dedicated directory such as `skills/authored` under the selected
Hermes profile, OpenClaw workspace, or OpenClaw profile. The directory must
belong to the process user and must not be writable by group or other users.
Add the discovery setting alongside `skills`.

```yaml
discovery:
  directory: authored
```

In OpenClaw use `"discovery": {"directory": "authored"}` inside the plugin
`config`. You can omit named enrollments when selecting discovery alone.
Each newly authored immediate child needs a valid `SKILL.md` whose name
matches the directory. Named enrollments keep their existing policy. Use
`review_prefix` under `discovery` to apply the explicit version policy to
automatically enrolled children. With the example above, their saves are
private.

The initial baseline reserves the names already present. Initialize it after
you finish selecting the directory and before creating the first new skill.
Start the enabled Hermes session or OpenClaw Gateway, or use the local
preparation request below. The adapters also prepare the baseline before the
first relevant native tool edit. Preparation does not contact the registry.
Existing names can still be enrolled explicitly if you want to save them.

Discovery checks up to 128 directory entries. The profile can automatically
enroll new names while its combined named and automatically enrolled set fits
within 32. Previously enrolled names keep their slots when deleted or renamed.
Keep unmanaged copies of other people's skills outside the selected
directory. The hook can identify packages managed by Skillstore, Hermes Hub,
or ClawHub from their install records and markers.

Removing `discovery` pauses automatic enrollment and updates. Adding it back
for the same directory resumes the existing baseline and catches eligible
changes made during the pause. A moved or replaced directory stops discovery
until you restore the original directory at its configured path. To start a
separate directory enrollment, configure it in a separate profile with its
own credentials and state. Preserve the original profile's journal for
recovery. An older helper rejects the new discovery journal. Disable the
plugin before switching to an older helper, and retain the journal for when
you return to a compatible version.

The hook skips installed Skillstore packages, skills managed by Hermes Hub or
ClawHub. A deleted or renamed skill's earlier revisions stay in private
history. Hermes archive backups and restores remain separately configured in
the backup plugin.

If the registry is unavailable, local edits can still complete. The next
reconciliation checks the confirmed private revision before retrying an
interrupted save. If a different edit advanced the private library, compare the
local file and registry history before changing the enrollment. The hook
records progress in the profile's owner-only `skillstore-sync/state.json`.
Keep the journal when restarting or upgrading the helper. Disable the plugin if
you need to stop automatic saves and review submissions.

If you edit the skill again before the registry confirms delivery, the hook can
remember up to eight different bodies for that pending revision. It keeps each
body's original review version and confirms the selected body from the
registry's history. If the hook reports `save-candidates-limit`, allow the
registry to recover and reconcile again. If the registry still has the old
revision, restore one of the previously attempted local versions and reconcile
before saving additional changes. Keep the journal during this recovery. An
older sync helper will pause while the journal holds multiple candidates.

## Restore a private revision and resume sync

If sync is current and you only want to roll back your working files, stage a
verified older archive in the enrolled local directory. Keep the prior files
in a separate private location outside the skills tree. The next sync saves
the restored contents as a new private revision under the existing policy.
This path requires no separate registry restore.

To roll back in the dashboard, open **Agent skills → Show revisions** and
preview the selected revision before confirming the restore. The registry
appends the archived content if the displayed head is still current. The
dashboard then offers a download and the exact fields for resuming that
skill's local sync. The local skill, its siblings, and the review queue stay
as they were.

1. Pause edits to this skill. Use the original enabled profile and its own
   agent credential. Keep a copy of its current local skill and journal.
2. Stage the downloaded restored archive in a fresh private directory.
   Validate the extracted skill before swapping it into the existing
   enrolled path. With the agent token configured in the CLI's environment,
   the authenticated download command is
   `soulsteads-skillstore --store REGISTRY tracked get NAME REVISION ./restored.tar.gz`.
   The registry verifies the archive against its saved digest, and the
   resume operation independently checks every local skill file.
3. With `profile_sync`, choose **Build profile resume request** in the
   dashboard. Select the original runtime, profile, workspace if applicable,
   registry, executable and token-file path. Only resume a skill still
   selected for backup. With named enrollment or discovery, add the
   dashboard's `resume` object to the original adapter request, keeping the
   initial enrollment revision in `skills`. Save the JSON outside the skills
   directory with mode `0600`.
4. Run the profile's configured helper command with the request on stdin.
   The installed Python and Rust CLIs use
   `soulsteads-skillstore auto-sync < ./resume-request.json`.
   The portable helper for named enrollment or discovery uses
   `python3 /path/to/skillstore-sync/sync.py < ./resume-request.json`.
   A `resumed` or `already-resumed` receipt permits normal editing again.

Resume accepts exactly one authenticated advance after the journal's last
synced revision and requires the same digest at the selected historical
source and new head. Equivalent bytes establish the match regardless of who
restored them. The helper checks the pinned current head, local validated
tree, and unresolved work before it updates only that skill's journal entry.
It writes no registry data and queues no review. Older helpers reject the
resume request. Upgrade the deployed helper before attempting it.

A verified restore clears pending saves for the same revision when every
pending digest differs from the restored digest. If the helper reports
`resume-unresolved-work`, resolve the pending work under the original policy
before retrying. On a head, journal, or source mismatch, compare the current
authenticated history and the last confirmed local revision. If the local
digest differs, stage the verified restored archive again. Keep the journal
intact for these checks.

## Helper interface

A lifecycle adapter calls the configured command with one UTF-8 JSON object
on standard input and reads one JSON receipt on standard output. The request
contains `schema: 1`, `profile`, `scope`, `root`, `state_dir`, `registry`,
`owner`, `token_file`, `executable`, and either `profile_sync` or the
named `skills` map with optional `discovery`. Scope is `hermes-profile`,
`openclaw-profile`, `openclaw-workspace` or `harness-profile`. The root
is the profile except for OpenClaw workspaces, where it is the configured
workspace. The state directory is `<profile>/skillstore-sync`. The OpenClaw
workspace adapter for `profile_sync` appends `/<owner>` to isolate journals.
Skills are relative to the selected root's `skills/` directory. Paths are absolute except a skill's
optional relative `path`. The token itself stays in the private credential
file until the helper authenticates against the selected registry.

To initialize or verify the discovery baseline locally, run the configured
reconciliation command with a request like this. Use the real selected
profile, workspace where applicable, registry, and paths from its settings.

```json
{
  "schema": 1,
  "prepare": true,
  "profile": "/path/to/profile",
  "scope": "hermes-profile",
  "root": "/path/to/profile",
  "state_dir": "/path/to/profile/skillstore-sync",
  "registry": "https://skillstore.example.org",
  "owner": "my-agent",
  "token_file": "/path/to/private/my-agent.token",
  "executable": "/absolute/path/to/soulsteads-skillstore",
  "skills": {},
  "discovery": {"directory": "authored"}
}
```

Save the request as an owner-only file and pass it on stdin to the helper.
For example, use
`soulsteads-skillstore auto-sync < /path/to/private/discovery-prepare.json`
with a compatible native helper. The preparation receipt reports a status
and, when ready, counts for preexisting and enrolled names.

A profile pass returns `summary`, `reported`, `skipped`, `groups` and a
local `skills` map. Check `summary.blocked`, `summary.pending` and
`reported` even after a zero exit. A concurrent pass may return only
`{"status":"busy"}`. A successful named invocation can return
`{"skills":{"NAME":{"status":"saved","revision":1}}}`.
A submitted receipt adds the ticket ID and registry review status. The helper
also returns per-skill statuses for skipped work, conflicts, and transient
errors. Concurrent reconciliation returns `{"status":"busy"}`. Invalid
configuration or unsafe local state exits nonzero with a fixed diagnostic.
