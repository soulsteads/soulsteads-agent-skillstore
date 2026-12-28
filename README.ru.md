# Soulsteads Agent Skillstore

🌐 [English](README.md) · [简体中文](README.zh-CN.md) · [Español](README.es.md) · [Português (Brasil)](README.pt-BR.md) · [日本語](README.ja.md) · [Deutsch](README.de.md) · [Bahasa Indonesia](README.id.md) · [Русский](README.ru.md) · [Français](README.fr.md)

Это полный перевод англоязычного README; [английская версия](README.md) является основной. Перевод не меняет интерфейс или команды приложения.

<!-- English source: README.md at d7f83c5b1ce7a54afb6b13469d55453d3ab1ffbc (blob 24e805e61e6783d69f81f6697a16bdccdf52a6a5). -->

![Agent Skillstore — Проверяйте навыки перед внедрением.](assets/masthead.svg)

**[Быстрый старт](docs/quickstart.md) · [Использование](docs/usage.md) · [Все руководства](docs/guide.md)**

[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-blue)](LICENSE)
[![GitHub Actions checks](https://github.com/soulsteads/soulsteads-agent-skillstore/actions/workflows/source-qualification.yml/badge.svg?branch=main)](https://github.com/soulsteads/soulsteads-agent-skillstore/actions/workflows/source-qualification.yml)

**Делитесь навыками агентов, не теряя контроля над изменениями.**

Навык — это повторно используемый набор инструкций, например список проверок релиза или руководство по ревью кода. Skillstore предоставляет вашей команде самостоятельно размещаемый каталог версий, которые можно сравнить и проверить перед установкой. Выбирайте момент обновления каждого агента и восстанавливайте предыдущую конфигурацию из резервной копии, если изменение вам не подходит.

<a name="skillstore-in-action"></a>

## Skillstore в действии

Просматривайте проверенные навыки и узнавайте, какие версии готовы к использованию. На этом снимке экрана настольного интерфейса показан демонстрационный реестр. Каталог в браузере входит в стабильный выпуск.

![Каталог Skillstore на настольном компьютере с тремя примерами навыков и их проверенными версиями.](assets/skillstore-catalog.jpg)

<a name="what-is-a-skill"></a>

## Что такое навык?

Навыки могут содержать вспомогательные файлы и примеры, помимо инструкций. Каталог позволяет изучить эти файлы и инструкции перед выбором версии.

<a name="where-it-helps"></a>

## В каких случаях помогает Skillstore

- **Делитесь контрольным списком для всей команды.** Отправьте свой контрольный список выпуска один раз. Проверяющий может прочитать отправленную версию и одобрить её для общего каталога. Коллеги могут заранее посмотреть изменения перед установкой.
- **Избегайте неожиданного вступления улучшений в силу.** После выпуска кто-то предлагает дополнительный шаг для обнаружения пропущенных примечаний об обновлении. Проверяющий видит все изменения и может опубликовать предложение как новую версию. Коллеги сами выбирают, когда обновляться.
- **Экспериментируйте, не меняя командную копию.** Сохраните переработанный навык проверки кода в личной библиотеке. Сравните его с более ранней редакцией, восстановите её при необходимости или отправьте конкретную версию на проверку, когда будете готовы поделиться ею.

[Каталог в браузере](docs/usage.md#browse-the-registry-in-a-browser) предназначен для просмотра, сравнения и проверки. Устанавливайте навыки в окружение агента через [CLI или подключённый harness](docs/quickstart.md#use-with-a-harness). Одобрение фиксирует решение проверяющего по данной версии; оно не гарантирует поведение агента.

<a name="quickstart"></a>

## Быстрый старт

**Linux:** чтобы установить Skillstore и запустить его приватную пользовательскую службу, выполните команду в сеансе входа systemd. Понадобится `curl`, а для опубликованного выпуска Python v0.3.0 также Python 3.11+ и `uv`.

```bash
curl -fsSL https://raw.githubusercontent.com/soulsteads/soulsteads-agent-skillstore/main/install.sh | bash -s -- --service
```

Откройте указанный URL и войдите с токеном проверяющего из приватного файла. Реестр изначально пуст и готов для ваших навыков. Уже установили через Homebrew? [Используйте эту CLI для службы](docs/quickstart.md#use-a-homebrew-installed-cli).

**Только CLI (Linux или macOS):**

```bash
curl -fsSL https://raw.githubusercontent.com/soulsteads/soulsteads-agent-skillstore/main/install.sh | bash
```

Команда устанавливает CLI без службы, как и [Homebrew](docs/release-channels.md). В macOS инициализируйте реестр, прежде чем переходить к [настройке LaunchAgent](docs/usage.md#macos-launchd).

[Проверьте установленную версию](docs/quickstart.md#install-the-stable-release). Опция Python `--version` доступна в более новых сборках из исходного кода; опубликованный выпуск v0.3.0 вышел раньше неё.

[Запустите собственный приватный реестр](docs/quickstart.md#start-your-own-registry) · [Добавьте первый навык](docs/quickstart.md#quickstart)

<a name="guides"></a>

## Руководства

- [Настройка общего реестра](docs/usage.md#shared-registries)
- [Просмотр навыков в браузере](docs/usage.md#browse-the-registry-in-a-browser)
- [Приватное резервное копирование навыков](docs/usage.md#tracking-only-mode)
- [Подключение harness](docs/quickstart.md#use-with-a-harness)

[Архитектура](docs/ARCHITECTURE.md) · [Поддержка и проверки выпуска](docs/support.md)

*Часть [инфраструктуры команд агентов Soulsteads](https://github.com/soulsteads/soulsteads); используйте Skillstore независимо через документированный CLI или совместимый harness.*

<a name="license"></a>

## Лицензия

Skillstore и входящий в комплект навык `manage-skills` лицензируются по [Apache License 2.0](LICENSE). Навыки, распространяемые через реестр, сохраняют собственные лицензии.

Сведения о нативных архивах, Debian, Homebrew и предварительной версии Rust, включаемой по отдельному выбору, см. в разделе [Каналы выпуска](docs/release-channels.md).

<!-- Soulsteads project concept and direction: Scott Glover (scottgl@gmail.com). -->
