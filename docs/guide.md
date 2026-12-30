# Agent Skillstore guides

**[Agent Skillstore](../README.md)** / [Start here](../README.md#quickstart)

Skillstore lets you share reviewed skills, adopt specific versions in local agent tools, and keep private recovery copies. Publishing a version, installing it and backing up a skill tree are separate operations.

## Install and manage skills

| I want to… | Follow this guide |
| --- | --- |
| Install the stable CLI and start a private registry | [Skillstore quickstart](quickstart.md) |
| Compare the stable and Rust preview releases | [Release channels](release-channels.md), [Rust candidate](../rust/README.md) |
| Start a container | [Docker or Podman](containers.md) |
| Choose a sharing, local install or private backup workflow | [Operator guide](usage.md#choose-the-workflow-before-running-a-command) |
| Connect an agent or harness | [MCP](usage.md#mcp), [native targets](usage.md#native-targets) |
| Track one agent's private skill history | [Agent skills](usage.md#agent-skills-and-global-approval) |
| Back up an existing Hermes profile | [Initial private backup](initial-hermes-backup.md) |
| Back up and update agents in Hermes, OpenClaw and Agent Harness | [Automatic skill sync](automatic-skill-sync.md) |
| Recover a skill or investigate an interrupted change | [Recovery and backup](usage.md#recovery-and-backup) |

## Connections and reference

Use [native agent targets](usage.md#native-targets) for supported layouts, or an explicit target for an operator-owned skill root. For a read-only remote catalog, use [Streamable HTTP MCP](usage.md#connect-directly-over-streamable-http). A separate local connection is required for installing into the agent's files.

## Architecture and verification

- [Architecture](ARCHITECTURE.md) explains review authority, target ownership and tracking-only backups.
- [Support and release checks](support.md) defines the tested client versions, evidence and unqualified behavior.
- [OpenCode 2.3.2 discovery evidence](opencode-discovery.md) explains how the native catalog was qualified and how to reproduce it.

These pages describe current source. The stable Python release and Rust preview are separate channels; see the [official releases](https://github.com/soulsteads/soulsteads-agent-skillstore/releases) for exact artifacts. Do not assume a feature on the main branch is already included in the published stable build.
