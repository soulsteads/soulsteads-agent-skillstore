# Skillstore GitHub release channels

Routine PRs run the preflight. Use the manual package and parity workflows
for Linux and macOS qualification. Dispatch the release-channel workflow to
collect the platform archives for the selected channel before staging them
for publication.

## Choose a channel

The currently published stable Skillstore release is Python `v0.3.0`. The root installer follows the latest qualified stable GitHub release; the new native stable channel is selected only after its numeric release is published and matches the complete native manifest. Its wheel and source distribution continue to support
Python 3.11 and later. The target-specific archive bundles wheels for
CPython 3.12. The Rust preview tag is `rust-v0.2.0-beta.1`. Create it as a
GitHub prerelease, then let stable continue to resolve as latest.

| Channel | Bash command | Homebrew formula | Debian package | Executable |
| --- | --- | --- | --- | --- |
| Python compatibility (v0.3.0) | `curl -fsSL https://raw.githubusercontent.com/soulsteads/soulsteads-agent-skillstore/main/install.sh | bash -s -- --channel python --prefix /absolute/new-prefix` | `soulsteads-agent-skillstore` | `soulsteads-agent-skillstore` | `soulsteads-skillstore`, `skillstore` |
| Rust preview | `curl -fsSL https://raw.githubusercontent.com/soulsteads/soulsteads-agent-skillstore/main/install.sh | bash -s -- --channel rust --prefix /absolute/new-prefix` | `soulsteads-agent-skillstore-rust` | `soulsteads-agent-skillstore-rust` | `soulsteads-skillstore-rust` |

Linux AMD64 and ARM64 Rust preview packages support glibc 2.39 and newer.
The Bash and Homebrew installers reject older or unavailable glibc before
installing the payload. This is a supported-host floor even on machines
where a particular command can run with an older loader.

Add each chosen prefix's `bin` to PATH. The preview does not own the stable
command names. Use a distinct explicit registry store for preview testing.
The root `install.sh` is the [no-clone stable CLI setup](quickstart.md#install-the-stable-release),
with [explicit Linux service setup](quickstart.md#start-your-own-registry).
Use the root installer's explicit `--channel` and `--prefix` options if you
prefer a separate prefix. Neither default install starts a service.

## Install with existing Homebrew dependencies

In Bash on Intel macOS with existing Python.org 3.12 or older OpenSSL command
links, install the Brew dependencies without linking them globally before
installing the stable formula. This preserves existing command links.

```sh
dependencies=$(brew deps --include-build python@3.12)
while IFS= read -r dependency; do
  case "$dependency" in
    openssl|openssl@[0-9]*) brew install --skip-link "$dependency" </dev/null ;;
  esac
done <<< "$dependencies"
brew install --skip-link python@3.12
```

The stable formula selects Brew’s `python@3.12` through its private opt
path and installs PyYAML from the verified archive wheelhouse.

## Understand the published assets

Each GitHub release distributes one `SHA256SUMS`, four platform archives,
and its own formula. Stable also distributes its Python wheel, source
distribution and architecture-independent Debian package. The preview
uploads architecture-specific Debian packages. The download filenames use a
dot before the beta suffix, for example
`soulsteads-agent-skillstore-rust_0.2.0.beta.1_amd64.deb`.
Debian still reports version `0.2.0~beta.1`, which sorts before `0.2.0`.
Formula files can be placed under `Formula/` in a Homebrew tap.

## Qualify and attach release assets

For release operators, create the exact tag and dedicated GitHub draft
with the prerelease flag appropriate to its channel. Dispatch **Skillstore
release channels** on that tag with its explicit channel and tag inputs.
The hosted jobs build and smoke-test on Intel and ARM Linux and macOS,
then verify the exact collection and run Homebrew installs. The hosted
Ubuntu ARM64 image does not include Homebrew. That job bootstraps it from
a digest-pinned official installer and may build dependencies from source. Use the
attach option to upload checked assets to that draft. Review the complete
asset inventory and published digests before publishing. No PyPI upload is
part of these workflows.

## Prepare the first native stable release

The `native` workflow channel is for a future stable release. The dynamic root `install.sh` currently resolves the published Python v0.3.0 release. Explicit `--version v0.3.0` or `--channel python --prefix PATH` preserves that compatibility package after a native stable release. The native generated installer remains separately pinned to its own release. The published preview
keeps its separate executable. For a native build now, use the
[source instructions](quickstart.md#install-from-source).

Build a local archive and, on Linux, the Debian package with the current
Cargo version. Use a new private output directory.

```bash
out=$(mktemp -d)
scripts/package-release.sh native "$out"
scripts/smoke-release.sh native "$out"
```

CI runs the same builds on Linux AMD64 and ARM64, Intel macOS and Apple
silicon. The native collection contains four archives, two architecture-specific
Debian packages, `soulsteads-agent-skillstore.rb`, `install.sh`, `install-prefix.sh`
and a single `SHA256SUMS` covering all nine files. Both generated installer
asset names contain the same root script and pin all four archive digests.
They reject a mismatch before extracting or running the executable. PR builds may rehearse these steps with a beta version.
The native draft workflow requires an exact final `vX.Y.Z` tag matching
Cargo and newer than v0.3.0.

For the release candidate, verify the complete artifact set and run the
installer test on each target. The test uses the local archives and refuses
corrupt downloads. The release workflow also tests Homebrew on each target
and the actual Debian installations on both Linux architectures.

```bash
(cd release-assets && shasum -a 256 -c SHA256SUMS)
bash scripts/smoke-native-install.sh release-assets
```

After qualification, use the `native` dispatch on the reviewed release tag
to attach the verified collection to its draft. Inspect the draft and verify
all digests before publishing. After publication, verify the real published digest inventory and the dynamic root installer resolves and installs the new exact stable package. The generated pinned `install.sh` and `install-prefix.sh` are byte-identical compatibility assets, not additional public source installers. Do not replace the dynamic repository root script with a generated immutable release copy; the exact release assets retain their independent pins. Update published-version documentation only after qualification and actual publication.

### Installation from a qualified native release

Use the verified installer from that release. Linux requires glibc 2.39 or
later. Both platforms require Bash, `curl`, `tar` and `shasum`. The native
runtime needs no Python or uv. The Linux `--service` option also checks the
listening port with `ss` and requires a systemd user manager.

```bash
bash ./install.sh
export PATH="$HOME/.soulsteads/bin:$PATH"
soulsteads-skillstore --version
```

The default install links `soulsteads-skillstore` and `skillstore` under
`~/.soulsteads/bin` to the private payload in `~/.soulsteads/skillstore/native`.
For a separate new prefix use `bash ./install.sh --channel stable --prefix /absolute/new-prefix`.
The Debian package provides both commands in `/usr/bin` and the executable
under `/usr/lib/soulsteads-agent-skillstore/bin`. No default install starts a
listener. For an existing registry, follow the [backup and migration
steps](quickstart.md#move-a-python-registry).

On Linux, `bash ./install.sh --prepare-service` prepares a fresh private
registry and a user unit without starting it. Use `--service` for immediate
activation. Add `--installed-cli /absolute/path/to/soulsteads-skillstore`
to either command to reuse a trusted matching native installation. On macOS,
use the [launchd setup](quickstart.md#start-your-own-registry).
