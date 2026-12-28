# Soulsteads Agent Skillstore

🌐 [English](README.md) · [简体中文](README.zh-CN.md) · [Español](README.es.md) · [Português (Brasil)](README.pt-BR.md) · [日本語](README.ja.md) · [Deutsch](README.de.md) · [Bahasa Indonesia](README.id.md) · [Русский](README.ru.md) · [Français](README.fr.md)

Esta é uma tradução integral do README em inglês; [a versão em inglês](README.md) é a referência. A tradução não altera a interface nem os comandos do aplicativo.

<!-- English source: README.md at d7f83c5b1ce7a54afb6b13469d55453d3ab1ffbc (blob 24e805e61e6783d69f81f6697a16bdccdf52a6a5). -->

![Agent Skillstore — Revise habilidades antes de adotá-las.](assets/masthead.svg)

**[Início rápido](docs/quickstart.md) · [Uso](docs/usage.md) · [Todos os guias](docs/guide.md)**

[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-blue)](LICENSE)
[![GitHub Actions checks](https://github.com/soulsteads/soulsteads-agent-skillstore/actions/workflows/source-qualification.yml/badge.svg?branch=main)](https://github.com/soulsteads/soulsteads-agent-skillstore/actions/workflows/source-qualification.yml)

**Compartilhe habilidades de agentes sem perder o controle das alterações.**

Uma habilidade é um conjunto reutilizável de instruções, como uma lista de verificação de lançamento ou um guia de revisão de código. Skillstore fornece à equipe um catálogo auto-hospedado de versões que você pode comparar e revisar antes de instalar. Escolha quando atualizar cada agente e restaure a configuração anterior a partir de um backup se a alteração não funcionar para você.

<a name="skillstore-in-action"></a>

## Skillstore em ação

Explore habilidades revisadas e veja quais versões estão prontas para uso. Esta captura de tela de desktop mostra um registro de demonstração. O catálogo no navegador está incluído no release estável.

![Catálogo de desktop do Skillstore mostrando três habilidades de exemplo e suas versões revisadas.](assets/skillstore-catalog.jpg)

<a name="what-is-a-skill"></a>

## O que é uma habilidade?

As habilidades podem incluir arquivos de suporte e exemplos, além de instruções. O catálogo permite inspecionar esses arquivos e instruções antes de escolher uma versão.

<a name="where-it-helps"></a>

## Onde ele ajuda

- **Compartilhe uma lista de verificação que toda a equipe possa usar.** Envie sua lista de release uma vez. Um revisor pode ler a versão enviada e aprová-la para o catálogo compartilhado. Os colegas podem visualizar o que mudará antes da instalação.
- **Evite que melhorias entrem em vigor de surpresa.** Depois de um release, alguém propõe uma etapa adicional para detectar notas de atualização ausentes. Um revisor vê exatamente o que mudou e pode publicar a proposta como uma nova versão. Os colegas escolhem quando atualizar.
- **Experimente sem alterar a cópia da equipe.** Salve uma reescrita da sua habilidade de revisão de código em uma biblioteca privada. Compare-a com uma revisão anterior, restaure essa revisão se preferir ou envie uma versão específica para revisão quando estiver pronta para compartilhar.

O [catálogo no navegador](docs/usage.md#browse-the-registry-in-a-browser) serve para explorar, comparar e revisar. Instale habilidades na configuração de um agente usando a [CLI ou um harness conectado](docs/quickstart.md#use-with-a-harness). A aprovação registra a decisão de um revisor sobre aquela versão; não garante como um agente se comportará.

<a name="quickstart"></a>

## Início rápido

**Linux:** para instalar o Skillstore e iniciar seu serviço privado de usuário, execute o comando abaixo em uma sessão de login com systemd. Você precisará de `curl` e, para o release Python v0.3.0 publicado, Python 3.11+ e `uv`.

```bash
curl -fsSL https://raw.githubusercontent.com/soulsteads/soulsteads-agent-skillstore/main/install.sh | bash -s -- --service
```

Abra a URL exibida e entre com o token de revisor que está no arquivo privado. Seu registro começa vazio, pronto para receber suas habilidades. Já instalou pelo Homebrew? [Reutilize essa CLI para o serviço](docs/quickstart.md#use-a-homebrew-installed-cli).

**Somente CLI (Linux ou macOS):**

```bash
curl -fsSL https://raw.githubusercontent.com/soulsteads/soulsteads-agent-skillstore/main/install.sh | bash
```

Isso instala a CLI sem serviço, assim como o [Homebrew](docs/release-channels.md). No macOS, inicialize seu registro antes de seguir a [configuração do LaunchAgent](docs/usage.md#macos-launchd).

[Verifique a versão instalada](docs/quickstart.md#install-the-stable-release). A opção `--version` do Python está disponível em builds mais recentes a partir do código-fonte; o release publicado v0.3.0 é anterior a ela.

[Inicie seu próprio registro privado](docs/quickstart.md#start-your-own-registry) · [Adicione sua primeira habilidade](docs/quickstart.md#quickstart)

<a name="guides"></a>

## Guias

- [Configurar um registro compartilhado](docs/usage.md#shared-registries)
- [Explorar habilidades no navegador](docs/usage.md#browse-the-registry-in-a-browser)
- [Fazer backup privado de habilidades](docs/usage.md#tracking-only-mode)
- [Conectar um harness](docs/quickstart.md#use-with-a-harness)

[Arquitetura](docs/ARCHITECTURE.md) · [Suporte e verificações de release](docs/support.md)

*Parte da [infraestrutura de equipes de agentes Soulsteads](https://github.com/soulsteads/soulsteads); use Skillstore de forma independente com sua CLI documentada ou um harness compatível.*

<a name="license"></a>

## Licença

O Skillstore e a habilidade `manage-skills` que o acompanha são licenciados sob a [Licença Apache 2.0](LICENSE). As habilidades distribuídas pelo registro mantêm suas próprias licenças.

Consulte os [canais de release](docs/release-channels.md) para arquivos nativos, Debian, Homebrew e a prévia do Rust com adesão opcional.

<!-- Soulsteads project concept and direction: Scott Glover (scottgl@gmail.com). -->
