# Skillstore quickstart

**[Agent Skillstore](../README.md)**  /  [All guides](guide.md)

Use this guide to submit, review and adopt a skill without installing a model or harness first.

| Step | Outcome |
| --- | --- |
| [Install the CLI](#install-the-stable-release) | Private command installation, no service or token created. |
| [Start a private registry](#start-your-own-registry) | An empty catalog and separate token files. |
| [Try the review workflow](#quickstart) | A reviewed version you can inspect or download. |
| [Connect a harness](#use-with-a-harness) | Adopt reviewed skills into a specific native target. |

## Install from source

On Linux or macOS, start in a trusted checkout with a Rust toolchain, a C compiler and Python 3 for the optional file-copy helper. The CLI, web server, service and MCP transports run natively. Git imports also require Git.

```bash
(umask 077; ./build.sh --install-dir "$HOME/.soulsteads/bin")
skillstore_cli="$HOME/.soulsteads/bin/soulsteads-skillstore"
export PATH="$HOME/.soulsteads/bin:$PATH"
"$skillstore_cli" --version
```

For a new Linux registry with a private service, continue to
[service setup](#start-the-source-built-linux-user-service-and-desktop-app).
For a standalone registry, run
`"$skillstore_cli" init "$HOME/.soulsteads/skillstore/registry" --reviewer local-reviewer`.
Choose one path because service setup initializes its own empty registry.

The helper refuses to replace another executable. For a separate evaluation, choose a different bin directory and a new registry. Use `--channel stable` to rebuild the legacy Python package, or `--channel rust` for the parallel `soulsteads-skillstore-rust` command name.

### Move a Python registry

Save the installer locally to use flags. Rerun the standard Bash installer to upgrade the CLI in `~/.soulsteads/bin`.
The installer verifies the selected release and switches both CLI names together.
A service using a private executable retains its original build. Follow the
registry upgrade steps below before switching that service to the new release.

Stop the old listener and all writers. Back up the entire private registry, including the token files and `agent-library`, before opening it with a new version. Test `soulsteads-skillstore --store /path/to/copy verify`, inspect existing revisions and compare the installed target's status against a copy first. Keep the old launcher and service definition available. Switch the listener only after verification. Reuse the same registry root and web settings. Browser users sign in again after restart.

To return to the earlier version, stop the native listener, preserve newer state separately and point the old launcher at the untouched backup. Do not run two services against the same registry. See [native qualification and cutover](../rust/README.md#rehearse-a-bounded-registry-cutover).

## Install the stable release

Run the optional `bash install.sh` commands from a checkout of this
repository. The standard installer needs no extra arguments.

On Linux or macOS, run this as your own user. You will need Bash, `curl`, and `shasum`. The verified published Python v0.3.0 release also needs Python 3.11+, `uv`, and network access to the Python package index. A qualified native stable release uses `tar` and needs no Python or uv.

```bash
curl -fsSL https://raw.githubusercontent.com/soulsteads/soulsteads-agent-skillstore/main/install.sh | bash
```

This selects the latest stable GitHub release, verifies its complete published checksum manifest and selected package, installs into your private directory, and links both command names into `~/.soulsteads/bin`. The verified v0.3.0 release is Python; the separate Rust preview is never selected by default. If that directory
isn't on your PATH, follow the printed instruction. On a fresh Linux install
from a terminal with a systemd user manager, press Enter to start a private
registry as a background service. Enter `n` to run it in the foreground and
press Ctrl+C to stop it. The installer shows the local catalog URL and the
paths to the private token files. Installations without a terminal or user
manager print setup guidance. Reruns preserve the registry and service
configuration. A default update refuses to switch between Python and the native
engine; select an explicit release after reviewing compatibility. For Homebrew and platform packages, see the [release guide](release-channels.md). For future native release assets, see [native installation](release-channels.md#installation-from-a-qualified-native-release).

### Select a version or build from source

```bash
bash install.sh --version v0.3.0
```

```bash
bash install.sh --source
```

The first command explicitly selects the historical stable Python package and can update an existing owned CLI installation. Review release compatibility before deliberately switching engines; this does not migrate registry data. The second verifies one exact official main commit and uses its existing locked native `build.sh` (requires Rust/Cargo, Git and Python 3 for the existing build tooling) without replacing an existing installation. Neither starts a service, creates a registry, nor selects the preview release. For a distinct Python compatibility prefix or the published preview, see the [release guide](release-channels.md).

To try the published native v0.4.0 Linux prerelease on a fresh installation, explicitly select it (requires `jq` while the release is incomplete):

```bash
bash install.sh --version v0.4.0
```

The installer verifies its exact published prerelease metadata and the selected platform archive against `SHA256SUMS` and GitHub's uploaded asset digest. Unavailable platforms and missing or mismatched checksums are refused. The default remains the latest stable Python release until a complete native stable release is published.

### Verify the installed CLI version

For a newer Python build that includes this change, run
`soulsteads-skillstore --version` (or `skillstore --version`) to check the
installed package version offline. Neither a registry nor a token is required.
The published v0.3.0 wheel predates this option; its installer verifies installed package metadata instead. A native release reports its version directly. For the
separate Rust preview, use `soulsteads-skillstore-rust --version`.

## Start your own registry

To set up the actual private browser catalog and API as a Linux user service,
run from a login session with systemd user services:

```bash
bash install.sh --service
```

### Sign in to the new registry

If the Bash installer already installed the Python v0.3.0 stable CLI, this reuses it without downloading packages or creating another environment. For an existing native installation from the dynamic root installer or source, add `--installed-cli "$HOME/.soulsteads/bin/soulsteads-skillstore"` to explicitly select that trusted native CLI. The installer prints the new registry's address
(`http://127.0.0.1:8765/`) and separate
mode-0600 agent and reviewer token files. Open the URL on the same computer,
enter the reviewer token, and choose **Connect**. Start adding your own
skills; the registry is empty. Existing registries and services are never
overwritten.

With a current-source CLI and the [installed Linux desktop app](usage.md#open-the-linux-desktop-app),
run `soulsteads-skillstore app`. Use the same reviewer token file in the desktop
window. The agent token is for submitting and installing skills.

### Prepare only, or run without systemd

To prepare the registry and unit without starting systemd, run:

```bash
bash install.sh --prepare-service
```

Use the printed command when ready. To run
without a service manager, or on macOS, follow the
[private registry guide](usage.md#shared-registries) and optional
[macOS service steps](usage.md#macos-launchd).

### Where your private data lives

The new Bash installation keeps private registry configuration, token files and
user state under `~/.soulsteads/skillstore/`. This is a new default; previous
installation paths are not searched, moved or migrated. Existing files are left untouched.
Stop a Linux user service with
`systemctl --user disable --now soulsteads-agent-skillstore.service`.
For remote access, first set up [private access](usage.md#connect-from-another-machine).

### Use a Homebrew-installed CLI

On Linux, use a trusted stable v0.3.0 Homebrew install instead of downloading
another copy of Skillstore:

```bash
launcher="$(brew --prefix soulsteads-agent-skillstore)/bin/soulsteads-skillstore"
bash install.sh --service --installed-cli "$launcher"
```

Only the setup script is fetched. It checks the selected stable installation,
creates the same private registry and tokens, and records that launcher's
real path in the unit. No `uv` or package reinstall is needed. Use
`--prepare-service` in place of `--service` to write the setup without
starting it. Review the service path after a Homebrew upgrade before
removing the prior keg.

### Try a disposable demo

Pass `--demo` to `install.sh` to install the stable CLI into a temporary
directory and run through a sample submission and review. Pass `--installed`
instead to run the demo with `soulsteads-skillstore` already on `PATH`. Both
leave the demo directory for inspection without starting a service or
installing a skill into your active skill root.

## Run a source build

Prefer Docker or Podman? See the [container deployment guide](containers.md).

### Start the source-built Linux user service and desktop app

From the Skillstore source checkout, run these commands in your systemd user
session. Select the native executable you built in
[Install from source](#install-from-source). The explicit path must point
to a trusted executable. The setup command uses it to create the registry,
issue both tokens and install the service without downloading another CLI.

```sh
skillstore_cli="$HOME/.soulsteads/bin/soulsteads-skillstore"
bash install.sh --prepare-service --installed-cli "$skillstore_cli"
"$skillstore_cli" service enable
"$skillstore_cli" service start
"$skillstore_cli" service status
```

The first command creates an empty private registry and separate agent and
reviewer token files. It prints their locations and keeps existing installations
intact. To open a native window, [build and install the Linux desktop app](usage.md#open-the-linux-desktop-app)
from a separate Soulsteads Platform source checkout. Then run:

```sh
"$skillstore_cli" app
```

Enter the reviewer token from the file printed by the installer. The default
local catalog is available at `http://127.0.0.1:8765/`. If the desktop window
shows a connection error, run `"$skillstore_cli" service status` and check the
[port selection and overrides](usage.md#open-the-linux-desktop-app). The
[service commands](usage.md#control-the-user-listener) cover stopping, restarting,
and removing the unit while retaining registry data and credentials.

### Debian package

On a supported Linux host with Rust, Python 3.12, binutils and `dpkg-deb`,
build and smoke-test the native archive and Debian package from a trusted
checkout. This creates local artifacts and leaves services inactive.

```sh
out=$(mktemp -d)
scripts/package-release.sh native "$out"
scripts/smoke-release.sh native "$out"
```

See [release channels](release-channels.md) for supported platforms,
package names, aliases and publication requirements.

### Legacy Python source and package

To reproduce the Python implementation, run `uv tool install .` from a
checkout with Python 3.11 or later, or run `python3 -m pip install .` in an
activated virtual environment. With uv, use
`"$(uv tool dir --bin)/soulsteads-skillstore" app --help` to check the
installed entry point.

For the Python Debian package on Debian 13 or later, use `uv` and `dpkg-deb`:

```sh
scripts/build-deb.sh --out-dir ./dist/debian
```

The command builds the wheel from source, installs its payload under
`/usr/lib/python3/dist-packages` in `soulsteads-agent-skillstore`, generates
both `soulsteads-skillstore` and the `skillstore` compatibility alias, preserves
the bundled skills and Hermes plugins, and smoke-tests extracted bytes with an
isolated `HOME` and `PYTHONPATH`. The package depends on Python 3.11+ and
PyYAML; its isolated CLI smoke test also requires the system Python `yaml`
module (install Debian's `python3-yaml` when building locally). Git-backed skill
commands are a Debian `Recommends`.

The Debian version is derived from the built wheel's release version. It
preserves prerelease and epoch ordering; Python local version labels (such as
`+local`) are not supported for Debian builds. Epochs appear as `%3a` in artifact
filenames and `:` in package metadata.

## Quickstart

1. **Submit:** in the browser, connect with the agent token from the private file. Submit your own skill's `.tar.gz` in **Global catalog**. Fill in the version and where that exact revision came from. The release is pending review; no skill is installed.
2. **Review:** disconnect, then connect with the separate reviewer token. In **Catalog release review**, open the pending release, read the instructions, and approve or reject it.
3. **Verify:** after approval, find the version in **Global catalog**, where you can inspect or download it. Give collaborators their own tokens.
4. **Adopt:** use the [CLI](usage.md) or a [connected harness](#use-with-a-harness) to preview and install that exact reviewed version into the chosen skill root.

## Use with a harness

- [Choose a native target](usage.md#native-targets) for Codex, Claude Code,
  Hermes, OpenClaw, OpenCode, or Pi. Use explicit `--target` for a standalone
  Soulsteads Harness or another operator-configured skill root.
- [Configure the stdio MCP server](usage.md#mcp) in a compatible harness.
- [Connect over Streamable HTTP](usage.md#connect-directly-over-streamable-http) for authenticated, read-only catalog access.
  Skillstore does not edit native configuration or grant execution permissions.
- [Connect Hermes to a shared registry](usage.md#hermes-with-a-remote-registry-and-local-backups)
  over stdio MCP and enable private skills-only backups on the agent host.
- [Set up automatic backups and reviewed updates](automatic-skill-sync.md)
  for Hermes, OpenClaw, or Soulsteads Agent Harness in either source build.
- [Use the native Hermes Skillstore plugin](usage.md#native-hermes-skillstore-plugin)
  to find, preview, and install reviewed skills without MCP.
- [Submit skill updates through MCP](usage.md#contribute-a-skill-through-mcp)
  from an explicitly configured staging directory. Approval stays separate.
- [Track skills from Git](usage.md#track-skills-from-git) using an offline
  checkout or a hosted HTTPS repository. Submit exact committed versions for review.
- [Install the native Hermes backup plugin](usage.md#native-hermes-backup-plugin)
  to back up a profile's skills and restore them into a separate directory.
- [Import into a tracked Soulsteads Agent Home](usage.md#tracked-agent-homes)
  through Home's native import. Skillstore does not manage the tracked lifecycle.

See the [operator guide](usage.md) for updates, proposals, local edits,
backups, and migration, and [support and release checks](support.md) for
the exact versions tested and the limits of those checks.

