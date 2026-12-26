# Soulsteads Agent Skillstore

🌐 [English](README.md) · [简体中文](README.zh-CN.md) · [Español](README.es.md) · [Português (Brasil)](README.pt-BR.md) · [日本語](README.ja.md) · [Deutsch](README.de.md) · [Bahasa Indonesia](README.id.md) · [Русский](README.ru.md) · [Français](README.fr.md)

本页是英文 README 的完整译文；[英文版](README.md)为准。文档已翻译，应用界面和命令不变。

<!-- English source: README.md at d7f83c5b1ce7a54afb6b13469d55453d3ab1ffbc (blob 24e805e61e6783d69f81f6697a16bdccdf52a6a5). -->

![Agent Skillstore — 采用技能之前先进行审核。](assets/masthead.svg)

**[快速开始](docs/quickstart.md) · [使用方法](docs/usage.md) · [所有指南](docs/guide.md)**

[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-blue)](LICENSE)
[![GitHub Actions checks](https://github.com/soulsteads/soulsteads-agent-skillstore/actions/workflows/source-qualification.yml/badge.svg?branch=main)](https://github.com/soulsteads/soulsteads-agent-skillstore/actions/workflows/source-qualification.yml)

**共享智能体技能，同时保持对更改的控制。**

技能是一组可复用的指令，例如发布检查清单或代码审查指南。Skillstore 为团队提供自托管的版本目录，让你可以在安装前比较和审核。自行决定何时更新每个智能体，如果更改不适用，则从备份恢复以前的配置。

<a name="skillstore-in-action"></a>

## Skillstore 实际使用

浏览已审核的技能，查看哪些版本可以使用。这张桌面截图展示的是演示注册库。稳定发行版中包含浏览器目录。

![Skillstore 桌面目录显示三个示例技能及其已审核版本。](assets/skillstore-catalog.jpg)

<a name="what-is-a-skill"></a>

## 什么是技能？

技能除了指令之外还可以包含辅助文件和示例。目录让你在选择版本前检查这些文件和指令。

<a name="where-it-helps"></a>

## 适用场景

- **共享整个团队都可以使用的检查清单。** 只需提交一次发布检查清单。审核者可以阅读提交的版本，再批准将其纳入共享目录。队友可以在安装前预览将发生的改动。
- **避免改进出乎意料地生效。** 一次发布后，有人提出增加一个步骤，以发现遗漏的升级说明。审核者可以准确看到改动，并将该提议发布为新版本。队友自己决定何时更新。
- **在不改变团队副本的情况下进行试验。** 将改写后的代码审核技能保存到私有库中。可以与较早的修订版本比较，在更喜欢旧版时恢复该版本，或者在准备共享时提交特定版本进行审核。

[浏览器目录](docs/usage.md#browse-the-registry-in-a-browser)用于浏览、比较和审核。使用 [CLI 或已连接的 harness（智能体运行框架）](docs/quickstart.md#use-with-a-harness) 将技能安装到智能体的配置中。批准记录的是审核者对该版本的决定，并不能保证智能体的行为。

<a name="quickstart"></a>

## 快速开始

**Linux：** 要安装 Skillstore 并启动其私有用户服务，请在 systemd 登录会话中运行以下命令。需要 Python 3.11+、`curl` 和 `uv`。

```bash
(set -o pipefail; curl -fsSL https://raw.githubusercontent.com/soulsteads/soulsteads-agent-skillstore/main/scripts/install-service.sh | bash)
```

打开命令打印出的 URL，使用私有文件中的审核者令牌登录。注册库初始为空，可以添加你的技能。已通过 Homebrew 安装？[复用该 CLI 来运行服务](docs/quickstart.md#use-a-homebrew-installed-cli)。

**仅安装 CLI（Linux 或 macOS）：**

```bash
(set -o pipefail; curl -fsSL https://raw.githubusercontent.com/soulsteads/soulsteads-agent-skillstore/main/install.sh | bash)
```

这会安装 CLI 而不启动服务，与 [Homebrew](docs/release-channels.md) 的安装方式相同。在 macOS 上，请先初始化注册库，再按照 [LaunchAgent 设置步骤](docs/usage.md#macos-launchd)操作。

[检查已安装的版本](docs/quickstart.md#install-the-stable-release)。Python 的 `--version` 选项已在更新的源码构建中提供；固定的 v0.3.0 发行版早于该选项。

[启动你自己的私有注册库](docs/quickstart.md#start-your-own-registry) · [添加第一个技能](docs/quickstart.md#quickstart)

<a name="guides"></a>

## 指南

- [设置共享注册库](docs/usage.md#shared-registries)
- [在浏览器中浏览技能](docs/usage.md#browse-the-registry-in-a-browser)
- [私下备份技能](docs/usage.md#tracking-only-mode)
- [连接 harness](docs/quickstart.md#use-with-a-harness)

[架构](docs/ARCHITECTURE.md) · [支持与发布检查](docs/support.md)

*属于 [Soulsteads 团队智能体基础设施](https://github.com/soulsteads/soulsteads) 的一部分；可使用文档所述的 CLI 或兼容 harness 独立使用 Skillstore。*

<a name="license"></a>

## 许可证

Skillstore 及随附的 `manage-skills` 技能采用 [Apache License 2.0](LICENSE) 许可证。通过注册库分发的技能保留各自的许可证。

有关原生归档包、Debian、Homebrew 和需主动选择启用的 Rust 预览版，请参阅 [发布渠道](docs/release-channels.md)。

<!-- Soulsteads project concept and direction: Scott Glover (scottgl@gmail.com). -->
