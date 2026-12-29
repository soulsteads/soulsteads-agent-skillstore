# Soulsteads Agent Skillstore

🌐 [English](README.md) · [简体中文](README.zh-CN.md) · [Español](README.es.md) · [Português (Brasil)](README.pt-BR.md) · [日本語](README.ja.md) · [Deutsch](README.de.md) · [Bahasa Indonesia](README.id.md) · [Русский](README.ru.md) · [Français](README.fr.md)

![Agent Skillstore — Review skills before adoption.](assets/masthead.svg)

**[Quickstart](docs/quickstart.md) · [Usage](docs/usage.md) · [All guides](docs/guide.md)**

[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-blue)](LICENSE)
[![GitHub Actions checks](https://github.com/soulsteads/soulsteads-agent-skillstore/actions/workflows/source-qualification.yml/badge.svg?branch=main)](https://github.com/soulsteads/soulsteads-agent-skillstore/actions/workflows/source-qualification.yml)

**Share agent skills without losing control of changes.**

A skill is a reusable set of instructions, like a release checklist or code-review guide. Skillstore gives your team a self-hosted catalog of versions you can compare and review before installing. Choose when to update each agent and restore the previous setup from a backup if the change doesn't work for you.

## Skillstore in action

Browse reviewed skills and see which versions are ready to use. This desktop screenshot shows a demo registry. The browser catalog is included in the stable release.

![Skillstore’s desktop catalog showing three sample skills and their reviewed versions.](assets/skillstore-catalog.jpg)

## What is a skill?

Skills can include supporting files and examples as well as instructions. The catalog lets you inspect those files and instructions before choosing a version.

## Where it helps

- **Share a checklist the whole team can use.** Submit your release checklist once. A reviewer can read the submitted version, then approve it for the shared catalog. Teammates can preview what will change before installing it.
- **Keep improvements from taking effect by surprise.** After a release, someone proposes an extra step to catch missing upgrade notes. A reviewer sees exactly what changed and can publish that proposal as a new version. Teammates choose when to update.
- **Experiment without changing the team’s copy.** Save a rewrite of your code-review skill to a private library. Compare it with an earlier revision, restore that revision if you prefer it, or submit a specific version for review when it’s ready to share.

The [browser catalog](docs/usage.md#browse-the-registry-in-a-browser) is for browsing, comparing, and reviewing. Install into an agent’s setup with the [CLI or a connected harness](docs/quickstart.md#use-with-a-harness). Approval records a reviewer’s decision about that version; it doesn’t guarantee how an agent will behave.

## Quickstart

The [source build](docs/quickstart.md#install-from-source) and [container](docs/containers.md) now run the Rust CLI and service. The root installer selects the latest published stable GitHub release; the verified v0.3.0 release is the Python build.

**Linux compatibility**

- **Tested installers:** Debian 13 (x86-64), both the default Python v0.3.0 stable release and the explicitly selected native v0.4.0 prerelease, without starting a service.
- **Release requirements:** `curl` and either `sha256sum` or `shasum`. The stable Python release also needs Python 3.11+ and `uv`; native Linux archives need `tar` and glibc 2.39 or later. An incomplete explicit native prerelease also needs `jq`.
- **Source and services:** The current `--source` installer requires `shasum` for pinned source verification; the Linux user-service setup requires a running systemd user session.
- **Other distributions:** Native v0.4.0 CLI workflows passed in disposable Arch Linux and Fedora 45 x86-64 environments. Full Python installation and service setup there, and Omarchy itself, remain unverified.

**Linux:** To install Skillstore and start its private user service, run this in a systemd login session. You’ll need `curl` and, for the published Python v0.3.0 release, Python 3.11+ and `uv`.

```bash
curl -fsSL https://raw.githubusercontent.com/soulsteads/soulsteads-agent-skillstore/main/install.sh | bash -s -- --service
```

Open the URL it prints and sign in with the reviewer token from the private file. Your registry starts empty, ready for your skills. Already installed via Homebrew? [Reuse that CLI for the service](docs/quickstart.md#use-a-homebrew-installed-cli).

**CLI only (Linux or macOS):**

```bash
curl -fsSL https://raw.githubusercontent.com/soulsteads/soulsteads-agent-skillstore/main/install.sh | bash
```

This installs the CLI without a service, like [Homebrew](docs/release-channels.md). On macOS, initialize your registry before following the [LaunchAgent setup](docs/usage.md#macos-launchd).

For the explicitly selected native Linux prerelease, see [select a version](docs/quickstart.md#select-a-version-or-build-from-source). An incomplete prerelease requires `jq` for verification; the default remains stable.

[Check your installed version](docs/quickstart.md#install-the-stable-release). The Python `--version` option is available in newer source builds; the published v0.3.0 release predates it.

For the Linux desktop app and `service` lifecycle commands, [install Skillstore
from this source checkout](docs/quickstart.md#install-from-source).

[Start your own private registry](docs/quickstart.md#start-your-own-registry) · [Add your first skill](docs/quickstart.md#quickstart)

## Guides

- [Set up a shared registry](docs/usage.md#shared-registries)
- [Browse skills in a browser](docs/usage.md#browse-the-registry-in-a-browser)
- [Back up skills privately](docs/usage.md#tracking-only-mode)
- [Connect a harness](docs/quickstart.md#use-with-a-harness)

[Architecture](docs/ARCHITECTURE.md) · [Support and release checks](docs/support.md)

*Part of [Soulsteads team agent infrastructure](https://github.com/soulsteads/soulsteads); use Skillstore independently with its documented CLI or a compatible harness.*

## License

Skillstore and its bundled `manage-skills` skill are licensed under the
[Apache License 2.0](LICENSE). Skills distributed through the registry retain
their own licenses.

See [release channels](docs/release-channels.md) for native archives, Debian, Homebrew, and the opt-in Rust preview.

<!-- Soulsteads project concept and direction: Scott Glover (scottgl@gmail.com). -->

### Running without the web UI

`serve` enables the browser interface by default. Pass `--no-web-ui` or set
`SOULSTEADS_WEB_UI=false` (or `0`) to disable its pages and browser sessions,
while keeping the registry HTTP API available with its configured access policy.
`true` or `1` enables the default; invalid values are rejected. The flag takes
precedence over the environment. Both the Python and native Rust servers support
this option.
