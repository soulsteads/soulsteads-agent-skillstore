# Soulsteads Agent Skillstore

A registry and installer for reviewed, versioned Agent Skills. Share an approved
skill across projects or harnesses, inspect its exact bytes, and choose when to
adopt or recover it. It can run locally or serve a shared registry; it is not an
agent runtime and does not require Agent Home or a model account.

**Early release:** [v0.2.0](https://github.com/soulsteads/soulsteads-agent-skillstore/releases/tag/v0.2.0)
publishes a Python wheel and source distribution. Skillstore is tested on Linux;
macOS qualification is pending and Windows is not supported.

## Start here

- **First local install:** Follow the [quickstart](#quickstart) to review, install, and recover a disposable sample without changing a harness.
- **Shared registry:** Read the [shared-registry guide](docs/usage.md#shared-registries) for access and reviewer setup; the [browser dashboard](docs/usage.md#browse-the-registry-in-a-browser) is available on `main`, not in v0.2.0.
- **Private history:** Use [tracking-only mode](docs/usage.md#tracking-only-mode) when you need backups rather than publication or review.

[Architecture](docs/ARCHITECTURE.md) · [Operator guide](docs/usage.md) · [Tested harnesses](docs/support.md#native-discovery)

## What it does

- **Review before adoption:** a separately authorized reviewer approves an exact package digest; review alone does not alter a skill directory.
- **Update on your terms:** an operator previews and selects an exact version. Local edits, unmanaged directories, and registered sessions block replacement.
- **Recover locally:** managed targets retain receipts and snapshots; tracking backups restore into a new directory for inspection. These are separate recovery paths.

## Install from source

The [quickstart](docs/quickstart.md) covers a source installation. Release-asset checks and the inert Debian package build are in [packaging](docs/packaging.md).

### Debian package

See [Debian packaging](docs/packaging.md#debian-package); building or installing it does not activate a service.

## Quickstart

On Linux with Python 3.11 or later, use the [v0.2.0 wheel or source distribution](https://github.com/soulsteads/soulsteads-agent-skillstore/releases/tag/v0.2.0), then follow the [disposable local quickstart](docs/quickstart.md). It creates a local registry, reviews one sample, previews it, installs it, and restores it without changing harness configuration.

### Remove and restore offline

For a managed target, use [recovery and backup](docs/usage.md#recovery-and-backup). Keep its sibling state directory with the skill root; tracking restores always stage a new recovery directory.

## Use with a harness

- [Choose a native target](docs/usage.md#native-targets) for Codex, Claude Code, Hermes, OpenClaw, OpenCode, or Pi; use explicit `--target` for another compatible root.
- The local [stdio MCP server](docs/usage.md#mcp) can search, inspect, preview, install, roll back, uninstall, and report status under the same rules as the CLI.
- The remote [Streamable HTTP MCP endpoint](docs/usage.md#connect-directly-over-streamable-http) is read-only catalog search and inspection of reviewed releases. It does not expose installs, local targets, drafts, approvals, or private snapshots.
- The [native Hermes plugin](docs/usage.md#native-hermes-skillstore-plugin) offers local catalog and adoption workflows without MCP; use [tracking and backup](docs/usage.md#tracking-only-mode) for private recovery.

Installing a skill copies files; it does not execute them, edit native harness configuration, or grant execution permissions. Start a fresh harness session after adoption.

## License

Skillstore and its bundled `manage-skills` skill are licensed under the [Apache License 2.0](LICENSE). Skills distributed through the registry retain their own licenses.
