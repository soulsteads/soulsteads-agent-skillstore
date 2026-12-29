# Changelog

## 0.4.0

First native stable Skillstore release candidate, after the published Python
[v0.3.0](https://github.com/soulsteads/soulsteads-agent-skillstore/releases/tag/v0.3.0)
and separate [Rust preview](https://github.com/soulsteads/soulsteads-agent-skillstore/releases/tag/rust-v0.2.0-beta.1).

- Package the native CLI with both `soulsteads-skillstore` and `skillstore` commands for Linux and macOS. The default source build and containers already use Rust; the historic Python package and explicit preview release remain separate.
- Cover local and remote catalog reads, reviewed Git and directory submissions, proposal decisions, managed installs, rollback and private history in the native CLI. Rehearse Python-to-Rust-to-Python compatibility on a separate backup before switching a real registry.
- Serve the shared browser catalog and both native MCP transports, including scoped browser sessions and token revocation. Browser sessions require sign-in again after a restart.
- Support explicit native user-service setup and shared configuration paths, with the Linux desktop launcher and manual macOS service guidance distinguished from the default CLI-only install.
- Use verified shared Platform assets, strict package checks and cached root builds. The native release must qualify the four supported host architectures, package aliases, private setup and checksum manifest before publication.
- The single root installer follows the latest published stable release and supports exact numeric versions or verified official source builds. It validates the complete native stable manifest, preserves the immutable generated release installers, and keeps the historical Python v0.3.0 compatibility channel and opt-in Rust preview separate. No default install starts a registry or service.

## 0.3.0

- Publish verified Python wheel, source distribution, platform install archives,
  and an architecture-independent Linux Debian package through GitHub Releases.
- Add a native Bash installer and Homebrew packaging for the stable channel.
- Include the standalone Bash quickstart and reviewed Skillstore management and
  compatibility updates since 0.2.0.

## Rust 0.2.0-beta.1

- First opt-in GitHub prerelease for the native Skillstore preview.
- Linux AMD64 and ARM64 preview installations require glibc 2.39 or newer.
  Bash and Homebrew check the supported floor before installing.
- Use `soulsteads-skillstore-rust` with a separate store during preview. The
  stable Python commands, packages, and default download channel are preserved.

## 0.2.0

This first published GitHub release covers the public default branch history
through `d5c2c366efae` and adds the following
release-preparation changes.

### Highlights

- Rename the canonical executable to `soulsteads-skillstore`; keep `skillstore`
  as an explicit compatibility alias for existing Hermes and MCP configurations.
- Add a Linux systemd listener installer for the private loopback registry. It
  writes a non-clobbering unit only, requires an existing absolute store and a
  viable installed executable, keeps secrets out of the unit, and never starts
  or enables systemd itself.
- Support user units at the XDG configuration location and system units at the
  fixed root-protected system unit directory, requiring a named non-root system
  service account.
- Smoke the canonical executable in the published-release artifact workflow.

### Included public commits

All commits already on the public default branch in this release range are
included below. No unmerged branch is represented.

- [`1850585`](https://github.com/soulsteads/soulsteads-agent-skillstore/commit/1850585b2e41) Publish the Skillstore source preview
- [`10a949a`](https://github.com/soulsteads/soulsteads-agent-skillstore/commit/10a949a77ea0) Update the Skillstore source preview
- [`c4ef359`](https://github.com/soulsteads/soulsteads-agent-skillstore/commit/c4ef359a8764) feat: add private skill tracking and network MCP
- [`0008f35`](https://github.com/soulsteads/soulsteads-agent-skillstore/commit/0008f35bec05) chore(release): prepare v0.1.1
- [`7b24bb6`](https://github.com/soulsteads/soulsteads-agent-skillstore/commit/7b24bb6eaf56) ci: qualify Skillstore packages and Home rollback
- [`95f468c`](https://github.com/soulsteads/soulsteads-agent-skillstore/commit/95f468cf5946) feat: add Docker and Podman deployment
- [`c066445`](https://github.com/soulsteads/soulsteads-agent-skillstore/commit/c066445ce019) docs: require Docker 28 for loopback port publishing
- [`d5c2c36`](https://github.com/soulsteads/soulsteads-agent-skillstore/commit/d5c2c366efae) ci: build assets when a GitHub release is published
