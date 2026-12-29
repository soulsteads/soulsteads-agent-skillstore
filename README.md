# Soulsteads Agent Skillstore

🌐 [English](README.md) · [简体中文](README.zh-CN.md) · [Español](README.es.md) · [Português (Brasil)](README.pt-BR.md) · [日本語](README.ja.md) · [Deutsch](README.de.md) · [Bahasa Indonesia](README.id.md) · [Русский](README.ru.md) · [Français](README.fr.md)

![Agent Skillstore — Review skills before adoption.](assets/masthead.svg)

**[Quickstart](docs/quickstart.md) · [Usage](docs/usage.md) · [All guides](docs/guide.md)**

[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-blue)](LICENSE)
[![GitHub Actions checks](https://github.com/soulsteads/soulsteads-agent-skillstore/actions/workflows/source-qualification.yml/badge.svg?branch=main)](https://github.com/soulsteads/soulsteads-agent-skillstore/actions/workflows/source-qualification.yml)

**Share agent skills without losing control of changes.**

A skill is a reusable set of instructions, like a release checklist or code-review guide. Skillstore gives your team a self-hosted catalog of versions you can compare and review before installing. Choose when to update each agent and restore the previous setup from a backup if the change doesn't work for you.

## Skillstore in action

In this demo registry, open `demo-skill` and compare a pending release with the latest reviewed version. The comparison shows the change without installing anything.

[![Animated Skillstore demo: open a sample skill and compare pending version 1.1.0 with reviewed version 1.0.0.](assets/skillstore-version-comparison.gif)](assets/skillstore-version-comparison.gif)

<details>
<summary>Static screenshot</summary>

![Skillstore’s desktop catalog showing three sample skills and their reviewed versions.](assets/skillstore-catalog.jpg)

</details>

The browser catalog is included in the stable release.

## What is a skill?

Skills can include supporting files and examples as well as instructions. The catalog lets you inspect those files and instructions before choosing a version.

## Where it helps

- **Share a checklist the whole team can use.** Submit your release checklist once. A reviewer can read the submitted version, then approve it for the shared catalog. Teammates can preview what will change before installing it.
- **Keep improvements from taking effect by surprise.** After a release, someone proposes an extra step to catch missing upgrade notes. A reviewer sees exactly what changed and can publish that proposal as a new version. Teammates choose when to update.
- **Experiment without changing the team’s copy.** Save a rewrite of your code-review skill to a private library. Compare it with an earlier revision, restore that revision if you prefer it, or submit a specific version for review when it’s ready to share.

The [browser catalog](docs/usage.md#browse-the-registry-in-a-browser) is for browsing, comparing, and reviewing. Install into an agent’s setup with the [CLI or a connected harness](docs/quickstart.md#use-with-a-harness). Approval records a reviewer’s decision about that version; it doesn’t guarantee how an agent will behave.

## Quickstart

Use your own account on Linux or macOS. The stable Python package needs
Python 3.11 or newer and `uv`.

```bash
curl -fsSL https://raw.githubusercontent.com/soulsteads/soulsteads-agent-skillstore/main/install.sh | bash
```

On a fresh interactive Linux install, press Enter to start the private
registry as a user service, or enter `n` to run it in the foreground.
Open the printed URL to connect using the reviewer token file.

If the installer only set up the CLI, [start a private registry](docs/quickstart.md#start-your-own-registry),
then [add your first skill](docs/quickstart.md#quickstart). You can review
a skill in your browser before installing it into an agent.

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
