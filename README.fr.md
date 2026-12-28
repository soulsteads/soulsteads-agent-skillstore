# Soulsteads Agent Skillstore

🌐 [English](README.md) · [简体中文](README.zh-CN.md) · [Español](README.es.md) · [Português (Brasil)](README.pt-BR.md) · [日本語](README.ja.md) · [Deutsch](README.de.md) · [Bahasa Indonesia](README.id.md) · [Русский](README.ru.md) · [Français](README.fr.md)

Cette page est une traduction intégrale du README anglais ; [la version anglaise](README.md) fait référence. La traduction ne modifie ni l’interface ni les commandes de l’application.

<!-- English source: README.md at d7f83c5b1ce7a54afb6b13469d55453d3ab1ffbc (blob 24e805e61e6783d69f81f6697a16bdccdf52a6a5). -->

![Agent Skillstore — Examinez les compétences avant de les adopter.](assets/masthead.svg)

**[Démarrage rapide](docs/quickstart.md) · [Utilisation](docs/usage.md) · [Tous les guides](docs/guide.md)**

[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-blue)](LICENSE)
[![GitHub Actions checks](https://github.com/soulsteads/soulsteads-agent-skillstore/actions/workflows/source-qualification.yml/badge.svg?branch=main)](https://github.com/soulsteads/soulsteads-agent-skillstore/actions/workflows/source-qualification.yml)

**Partagez les compétences des agents sans perdre le contrôle des modifications.**

Une compétence est un ensemble d’instructions réutilisables, par exemple une liste de vérification de publication ou un guide de revue de code. Skillstore offre à votre équipe un catalogue de versions auto-hébergé que vous pouvez comparer et examiner avant installation. Choisissez quand mettre à jour chaque agent et restaurez la configuration précédente depuis une sauvegarde si la modification ne vous convient pas.

<a name="skillstore-in-action"></a>

## Skillstore en action

Parcourez les compétences examinées et voyez quelles versions sont prêtes à l’emploi. Cette capture d’écran de bureau présente un registre de démonstration. Le catalogue dans le navigateur est inclus dans la version stable.

![Catalogue de bureau Skillstore montrant trois compétences d’exemple et leurs versions examinées.](assets/skillstore-catalog.jpg)

<a name="what-is-a-skill"></a>

## Qu’est-ce qu’une compétence ?

Les compétences peuvent inclure des fichiers complémentaires et des exemples en plus des instructions. Le catalogue permet d’examiner ces fichiers et instructions avant de choisir une version.

<a name="where-it-helps"></a>

## Dans quels cas l’utiliser ?

- **Partagez une liste de contrôle utilisable par toute l’équipe.** Soumettez une fois votre liste de contrôle de publication. Une personne chargée de la revue peut lire la version soumise, puis l’approuver pour le catalogue partagé. Les membres de l’équipe peuvent voir ce qui changera avant l’installation.
- **Évitez que des améliorations ne prennent effet par surprise.** Après une publication, quelqu’un propose une étape supplémentaire pour repérer des notes de mise à niveau manquantes. La personne chargée de la revue voit précisément ce qui a changé et peut publier cette proposition sous forme de nouvelle version. Les membres de l’équipe choisissent quand effectuer la mise à jour.
- **Expérimentez sans modifier la copie de l’équipe.** Enregistrez une réécriture de votre compétence de revue de code dans une bibliothèque privée. Comparez-la à une révision antérieure, restaurez celle-ci si vous la préférez ou soumettez une version précise à la revue lorsqu’elle est prête à être partagée.

Le [catalogue dans le navigateur](docs/usage.md#browse-the-registry-in-a-browser) permet de parcourir, comparer et examiner les compétences. Installez-les dans la configuration d’un agent via la [CLI ou un harness connecté](docs/quickstart.md#use-with-a-harness). Une approbation enregistre la décision de la personne chargée de la revue sur cette version ; elle ne garantit pas le comportement de l’agent.

<a name="quickstart"></a>

## Démarrage rapide

**Linux :** pour installer Skillstore et lancer son service utilisateur privé, exécutez la commande suivante dans une session de connexion systemd. Vous aurez besoin de `curl` et, pour la version Python v0.3.0 publiée, de Python 3.11+ et de `uv`.

```bash
curl -fsSL https://raw.githubusercontent.com/soulsteads/soulsteads-agent-skillstore/main/install.sh | bash -s -- --service
```

Ouvrez l’URL affichée et connectez-vous avec le jeton de revue figurant dans le fichier privé. Votre registre est initialement vide, prêt à accueillir vos compétences. Déjà installé via Homebrew ? [Réutilisez cette CLI pour le service](docs/quickstart.md#use-a-homebrew-installed-cli).

**CLI uniquement (Linux ou macOS) :**

```bash
curl -fsSL https://raw.githubusercontent.com/soulsteads/soulsteads-agent-skillstore/main/install.sh | bash
```

Cela installe la CLI sans service, comme avec [Homebrew](docs/release-channels.md). Sur macOS, initialisez votre registre avant de suivre la [configuration de LaunchAgent](docs/usage.md#macos-launchd).

[Vérifiez votre version installée](docs/quickstart.md#install-the-stable-release). L’option Python `--version` est disponible dans des builds plus récents du code source ; la version publiée v0.3.0 lui est antérieure.

[Démarrer votre propre registre privé](docs/quickstart.md#start-your-own-registry) · [Ajouter votre première compétence](docs/quickstart.md#quickstart)

## Guides

- [Configurer un registre partagé](docs/usage.md#shared-registries)
- [Parcourir les compétences dans un navigateur](docs/usage.md#browse-the-registry-in-a-browser)
- [Sauvegarder des compétences en privé](docs/usage.md#tracking-only-mode)
- [Connecter un harness](docs/quickstart.md#use-with-a-harness)

[Architecture](docs/ARCHITECTURE.md) · [Assistance et vérifications de publication](docs/support.md)

*Fait partie de [l’infrastructure Soulsteads pour équipes d’agents](https://github.com/soulsteads/soulsteads) ; utilisez Skillstore indépendamment via sa CLI documentée ou un harness compatible.*

<a name="license"></a>

## Licence

Skillstore et la compétence `manage-skills` incluse sont distribués sous la [licence Apache 2.0](LICENSE). Les compétences distribuées par le registre conservent leurs propres licences.

Consultez les [canaux de publication](docs/release-channels.md) pour les archives natives, Debian, Homebrew et l’aperçu Rust à activer explicitement.

<!-- Soulsteads project concept and direction: Scott Glover (scottgl@gmail.com). -->
