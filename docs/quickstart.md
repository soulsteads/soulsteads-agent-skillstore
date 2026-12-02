# Quickstart

Publish, review, install, and recover one disposable skill locally. This path
requires Linux and Python 3.11 or later; it does not need a model account or a
harness, and it leaves harness configuration unchanged.

## Install

From the [v0.2.0 release page](https://github.com/soulsteads/soulsteads-agent-skillstore/releases/tag/v0.2.0), download the wheel, source archive, and `SHA256SUMS` into the same directory. The checksum file covers both archives. Verify them, then install the wheel in an activated virtual environment:

```sh
sha256sum --strict --check SHA256SUMS &&
  python3 -m pip install ./soulsteads_agent_skillstore-0.2.0-py3-none-any.whl
```

To run the checkout instead, install the revision you are evaluating:

```sh
uv tool install .
```

The canonical command is `soulsteads-skillstore`; `skillstore` remains a
compatibility alias for existing Hermes and MCP configurations. Use the
canonical name in new scripts and service units.

## Publish and install a sample skill

Run this block in one shell. The `--actor` values are local labels, not
authentication; for separate permissions, use a [shared registry](usage.md#shared-registries).

```sh
set -eu
work=$(mktemp -d)
work=$(cd "$work" && pwd -P)
cd "$work"
mkdir demo-skill
cat > demo-skill/SKILL.md <<'EOF'
---
name: demo-skill
description: Summarize a short note in one sentence.
---
Read the note and write one sentence that preserves its main point.
EOF

# Create a registry, submit the package, and approve the exact version.
soulsteads-skillstore init ./registry --reviewer demo-reviewer
soulsteads-skillstore --store ./registry --actor demo-author submit ./demo-skill 1.0.0 \
  --source https://example.org/demo-skills.git --revision quickstart-v1
soulsteads-skillstore --store ./registry --actor demo-reviewer review demo-skill 1.0.0 approve \
  --note 'Reviewed the demonstration instructions'

# Discover the release, preview the file changes, and install it.
soulsteads-skillstore --store ./registry search demo-skill
soulsteads-skillstore --store ./registry inspect demo-skill --version 1.0.0
soulsteads-skillstore --store ./registry preview demo-skill --version 1.0.0 --target ./skills
soulsteads-skillstore --store ./registry install demo-skill --version 1.0.0 --target ./skills
soulsteads-skillstore status --target ./skills
```

`status` shows `demo-skill` at version `1.0.0` with a clean receipt. Its
instructions are in `skills/demo-skill/SKILL.md`. Installation copies files; it
does not execute them. For a real package, record the actual credential-free
source URL and an immutable revision.

## Remove and restore offline

These commands use the locally retained snapshot and do not contact the registry:

```sh
soulsteads-skillstore uninstall demo-skill --target ./skills
soulsteads-skillstore rollback demo-skill 1.0.0 --target ./skills
soulsteads-skillstore status --target ./skills
```

Keep the skill root and its sibling `.skillstore-skills` directory together for
managed-target recovery. Only the active copy is installed in the skill root.
For shared registries, target sessions, local edits, and other recovery paths,
follow the [operator guide](usage.md).
