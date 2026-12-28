# Soulsteads Agent Skillstore

🌐 [English](README.md) · [简体中文](README.zh-CN.md) · [Español](README.es.md) · [Português (Brasil)](README.pt-BR.md) · [日本語](README.ja.md) · [Deutsch](README.de.md) · [Bahasa Indonesia](README.id.md) · [Русский](README.ru.md) · [Français](README.fr.md)

Dies ist eine vollständige Übersetzung der englischen README; [die englische Fassung](README.md) ist maßgeblich. Die Übersetzung ändert weder die Anwendungsoberfläche noch die Befehle.

<!-- English source: README.md at d7f83c5b1ce7a54afb6b13469d55453d3ab1ffbc (blob 24e805e61e6783d69f81f6697a16bdccdf52a6a5). -->

![Agent Skillstore — Skills vor der Einführung prüfen.](assets/masthead.svg)

**[Schnellstart](docs/quickstart.md) · [Nutzung](docs/usage.md) · [Alle Anleitungen](docs/guide.md)**

[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-blue)](LICENSE)
[![GitHub Actions checks](https://github.com/soulsteads/soulsteads-agent-skillstore/actions/workflows/source-qualification.yml/badge.svg?branch=main)](https://github.com/soulsteads/soulsteads-agent-skillstore/actions/workflows/source-qualification.yml)

**Teile Agenten-Skills, ohne die Kontrolle über Änderungen zu verlieren.**

Ein Skill ist eine wiederverwendbare Sammlung von Anweisungen, etwa eine Release-Checkliste oder ein Code-Review-Leitfaden. Skillstore stellt deinem Team einen selbst gehosteten Versionskatalog bereit, den ihr vor der Installation vergleichen und prüfen könnt. Entscheide, wann jeder Agent aktualisiert wird, und stelle die vorherige Einrichtung aus einer Sicherung wieder her, wenn dir eine Änderung nicht hilft.

<a name="skillstore-in-action"></a>

## Skillstore in Aktion

Durchsuche geprüfte Skills und erfahre, welche Versionen einsatzbereit sind. Dieser Desktop-Screenshot zeigt eine Demo-Registry. Der Browser-Katalog ist Bestandteil des stabilen Releases.

![Skillstore-Desktop-Katalog mit drei Beispiel-Skills und ihren geprüften Versionen.](assets/skillstore-catalog.jpg)

<a name="what-is-a-skill"></a>

## Was ist ein Skill?

Skills können neben Anweisungen auch Begleitdateien und Beispiele enthalten. Im Katalog kannst du diese Dateien und Anweisungen prüfen, bevor du eine Version auswählst.

<a name="where-it-helps"></a>

## Wobei es hilft

- **Teile eine Checkliste, die das ganze Team nutzen kann.** Reiche deine Release-Checkliste einmal ein. Eine prüfende Person kann die eingereichte Version lesen und für den gemeinsamen Katalog freigeben. Teammitglieder können vor der Installation sehen, was sich ändert.
- **Verhindere, dass Verbesserungen überraschend wirksam werden.** Nach einem Release schlägt jemand einen zusätzlichen Schritt vor, um fehlende Upgrade-Hinweise zu entdecken. Eine prüfende Person sieht genau, was sich geändert hat, und kann den Vorschlag als neue Version veröffentlichen. Teammitglieder entscheiden selbst, wann sie aktualisieren.
- **Experimentiere, ohne die Kopie des Teams zu verändern.** Speichere eine Überarbeitung deines Code-Review-Skills in einer privaten Bibliothek. Vergleiche sie mit einer früheren Revision, stelle diese bei Bedarf wieder her oder reiche eine bestimmte Version zur Prüfung ein, wenn du sie teilen möchtest.

Der [Browser-Katalog](docs/usage.md#browse-the-registry-in-a-browser) dient zum Durchsuchen, Vergleichen und Prüfen. Installiere Skills in der Umgebung eines Agenten über die [CLI oder einen verbundenen Harness](docs/quickstart.md#use-with-a-harness). Die Freigabe dokumentiert die Entscheidung der prüfenden Person zu dieser Version; sie garantiert nicht, wie sich ein Agent verhalten wird.

<a name="quickstart"></a>

## Schnellstart

**Linux:** Führe den folgenden Befehl in einer systemd-Anmeldesitzung aus, um Skillstore zu installieren und seinen privaten Benutzerdienst zu starten. Du benötigst `curl` und für die veröffentlichte Python-Version v0.3.0 Python 3.11+ sowie `uv`.

```bash
curl -fsSL https://raw.githubusercontent.com/soulsteads/soulsteads-agent-skillstore/main/install.sh | bash -s -- --service
```

Öffne die ausgegebene URL und melde dich mit dem Reviewer-Token aus der privaten Datei an. Deine Registry ist anfangs leer und bereit für deine Skills. Bereits über Homebrew installiert? [Verwende diese CLI für den Dienst weiter](docs/quickstart.md#use-a-homebrew-installed-cli).

**Nur CLI (Linux oder macOS):**

```bash
curl -fsSL https://raw.githubusercontent.com/soulsteads/soulsteads-agent-skillstore/main/install.sh | bash
```

Damit installierst du die CLI ohne Dienst, genau wie mit [Homebrew](docs/release-channels.md). Initialisiere unter macOS zuerst deine Registry und folge dann der [LaunchAgent-Einrichtung](docs/usage.md#macos-launchd).

[Prüfe die installierte Version](docs/quickstart.md#install-the-stable-release). Die Python-Option `--version` ist in neueren Builds aus dem Quellcode verfügbar; das veröffentlichte Release v0.3.0 stammt aus der Zeit davor.

[Starte deine eigene private Registry](docs/quickstart.md#start-your-own-registry) · [Füge deinen ersten Skill hinzu](docs/quickstart.md#quickstart)

<a name="guides"></a>

## Anleitungen

- [Eine gemeinsame Registry einrichten](docs/usage.md#shared-registries)
- [Skills im Browser durchsuchen](docs/usage.md#browse-the-registry-in-a-browser)
- [Skills privat sichern](docs/usage.md#tracking-only-mode)
- [Einen Harness verbinden](docs/quickstart.md#use-with-a-harness)

[Architektur](docs/ARCHITECTURE.md) · [Support und Release-Prüfungen](docs/support.md)

*Teil der [Soulsteads-Infrastruktur für Agententeams](https://github.com/soulsteads/soulsteads); nutze Skillstore eigenständig mit der dokumentierten CLI oder einem kompatiblen Harness.*

<a name="license"></a>

## Lizenz

Skillstore und der mitgelieferte Skill `manage-skills` stehen unter der [Apache License 2.0](LICENSE). Skills, die über die Registry verteilt werden, behalten ihre eigenen Lizenzen.

Informationen zu nativen Archiven, Debian, Homebrew und der optional zu aktivierenden Rust-Vorschau findest du unter [Release-Kanäle](docs/release-channels.md).

<!-- Soulsteads project concept and direction: Scott Glover (scottgl@gmail.com). -->
