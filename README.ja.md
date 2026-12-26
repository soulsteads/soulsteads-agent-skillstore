# Soulsteads Agent Skillstore

🌐 [English](README.md) · [简体中文](README.zh-CN.md) · [Español](README.es.md) · [Português (Brasil)](README.pt-BR.md) · [日本語](README.ja.md) · [Deutsch](README.de.md) · [Bahasa Indonesia](README.id.md) · [Русский](README.ru.md) · [Français](README.fr.md)

このページは英語 README の全文翻訳です。[英語版](README.md)を正本とします。翻訳対象はドキュメントであり、アプリの画面やコマンドは変更されません。

<!-- English source: README.md at d7f83c5b1ce7a54afb6b13469d55453d3ab1ffbc (blob 24e805e61e6783d69f81f6697a16bdccdf52a6a5). -->

![Agent Skillstore — 導入前にスキルをレビュー。](assets/masthead.svg)

**[クイックスタート](docs/quickstart.md) · [使い方](docs/usage.md) · [すべてのガイド](docs/guide.md)**

[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-blue)](LICENSE)
[![GitHub Actions checks](https://github.com/soulsteads/soulsteads-agent-skillstore/actions/workflows/source-qualification.yml/badge.svg?branch=main)](https://github.com/soulsteads/soulsteads-agent-skillstore/actions/workflows/source-qualification.yml)

**変更を管理しながらエージェントのスキルを共有しましょう。**

スキルは、リリースのチェックリストやコードレビューガイドのような、再利用可能な指示の集まりです。Skillstore は、インストール前に比較・レビューできるセルフホスト型のバージョンカタログをチームに提供します。各エージェントを更新するタイミングを選び、変更が合わない場合はバックアップから以前の設定を復元できます。

<a name="skillstore-in-action"></a>

## Skillstore の利用イメージ

レビュー済みのスキルを閲覧して、利用可能なバージョンを確認できます。このデスクトップのスクリーンショットはデモ用のレジストリです。ブラウザーのカタログは安定版リリースに含まれています。

![3 つのサンプルスキルとレビュー済みバージョンを表示した Skillstore のデスクトップカタログ。](assets/skillstore-catalog.jpg)

<a name="what-is-a-skill"></a>

## スキルとは？

スキルには指示だけでなく補助ファイルや例を含めることもできます。カタログで、バージョンを選ぶ前にそれらのファイルや指示を確認できます。

<a name="where-it-helps"></a>

## 活用場面

- **チーム全員で使えるチェックリストを共有。** リリース用チェックリストを一度提出すれば、レビュアーが提出されたバージョンを読んで共有カタログへの掲載を承認できます。チームのメンバーはインストール前に変更内容を確認できます。
- **意図しないタイミングで改善が反映されるのを防ぐ。** リリース後、誰かが不足しているアップグレードノートを検出する追加手順を提案したとします。レビュアーは変更内容を正確に確認して、その提案を新しいバージョンとして公開できます。各メンバーは更新するタイミングを自分で選べます。
- **チームのコピーを変えずに実験。** 書き直したコードレビュースキルをプライベートライブラリに保存します。以前のリビジョンと比較し、そちらが良ければ復元することも、共有できる状態になったら特定のバージョンをレビューに提出することもできます。

[ブラウザーのカタログ](docs/usage.md#browse-the-registry-in-a-browser)では閲覧、比較、レビューを行えます。[CLI または接続した harness](docs/quickstart.md#use-with-a-harness) でエージェントの環境にインストールします。承認とは、そのバージョンに対するレビュアーの判断の記録であり、エージェントの動作を保証するものではありません。

<a name="quickstart"></a>

## クイックスタート

**Linux：** Skillstore をインストールし、プライベートなユーザーサービスを起動するには、systemd のログインセッションで次のコマンドを実行します。Python 3.11+、`curl`、`uv` が必要です。

```bash
(set -o pipefail; curl -fsSL https://raw.githubusercontent.com/soulsteads/soulsteads-agent-skillstore/main/scripts/install-service.sh | bash)
```

表示された URL を開き、プライベートファイルに保存されたレビュアートークンでサインインします。レジストリは空の状態で開始され、スキルを追加できます。すでに Homebrew でインストールしましたか？[その CLI をサービスで再利用する](docs/quickstart.md#use-a-homebrew-installed-cli)ことができます。

**CLI のみ（Linux または macOS）：**

```bash
(set -o pipefail; curl -fsSL https://raw.githubusercontent.com/soulsteads/soulsteads-agent-skillstore/main/install.sh | bash)
```

これは [Homebrew](docs/release-channels.md) と同じく、サービスなしで CLI をインストールします。macOS では、レジストリを初期化してから [LaunchAgent の設定](docs/usage.md#macos-launchd)を行ってください。

[インストールしたバージョンを確認](docs/quickstart.md#install-the-stable-release)します。Python の `--version` オプションは新しいソースビルドで利用できますが、固定された v0.3.0 リリースにはまだ含まれていません。

[自分専用のプライベートレジストリを起動](docs/quickstart.md#start-your-own-registry) · [最初のスキルを追加](docs/quickstart.md#quickstart)

<a name="guides"></a>

## ガイド

- [共有レジストリを設定](docs/usage.md#shared-registries)
- [ブラウザーでスキルを閲覧](docs/usage.md#browse-the-registry-in-a-browser)
- [スキルをプライベートにバックアップ](docs/usage.md#tracking-only-mode)
- [harness を接続](docs/quickstart.md#use-with-a-harness)

[アーキテクチャ](docs/ARCHITECTURE.md) · [サポートとリリースの確認](docs/support.md)

*[Soulsteads のチーム向けエージェント基盤](https://github.com/soulsteads/soulsteads) の一部です。文書化された CLI または互換性のある harness で Skillstore を単独利用できます。*

<a name="license"></a>

## ライセンス

Skillstore と同梱の `manage-skills` スキルは [Apache License 2.0](LICENSE) の下でライセンスされています。レジストリを通じて配布されるスキルには、それぞれ独自のライセンスが引き続き適用されます。

ネイティブアーカイブ、Debian、Homebrew、明示的に選択して利用する Rust プレビューについては、[リリースチャネル](docs/release-channels.md)をご覧ください。

<!-- Soulsteads project concept and direction: Scott Glover (scottgl@gmail.com). -->
