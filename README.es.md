# Soulsteads Agent Skillstore

🌐 [English](README.md) · [简体中文](README.zh-CN.md) · [Español](README.es.md) · [Português (Brasil)](README.pt-BR.md) · [日本語](README.ja.md) · [Deutsch](README.de.md) · [Bahasa Indonesia](README.id.md) · [Русский](README.ru.md) · [Français](README.fr.md)

Esta es una traducción completa del README en inglés; [la versión inglesa](README.md) es la referencia. La traducción no modifica la interfaz ni los comandos de la aplicación.

<!-- English source: README.md at d7f83c5b1ce7a54afb6b13469d55453d3ab1ffbc (blob 24e805e61e6783d69f81f6697a16bdccdf52a6a5). -->

![Agent Skillstore — Revisa las habilidades antes de adoptarlas.](assets/masthead.svg)

**[Inicio rápido](docs/quickstart.md) · [Uso](docs/usage.md) · [Todas las guías](docs/guide.md)**

[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-blue)](LICENSE)
[![GitHub Actions checks](https://github.com/soulsteads/soulsteads-agent-skillstore/actions/workflows/source-qualification.yml/badge.svg?branch=main)](https://github.com/soulsteads/soulsteads-agent-skillstore/actions/workflows/source-qualification.yml)

**Comparte habilidades de agentes sin perder el control de los cambios.**

Una habilidad es un conjunto reutilizable de instrucciones, como una lista de verificación de publicación o una guía de revisión de código. Skillstore ofrece a tu equipo un catálogo autohospedado de versiones que puedes comparar y revisar antes de instalar. Elige cuándo actualizar cada agente y restaura la configuración anterior desde una copia de seguridad si el cambio no te resulta útil.

<a name="skillstore-in-action"></a>

## Skillstore en acción

Explora las habilidades revisadas y consulta qué versiones están listas para usar. Esta captura de escritorio muestra un registro de demostración. El catálogo en el navegador está incluido en la versión estable.

![Catálogo de escritorio de Skillstore con tres habilidades de ejemplo y sus versiones revisadas.](assets/skillstore-catalog.jpg)

<a name="what-is-a-skill"></a>

## ¿Qué es una habilidad?

Las habilidades pueden incluir archivos auxiliares y ejemplos además de instrucciones. El catálogo permite inspeccionar esos archivos e instrucciones antes de elegir una versión.

<a name="where-it-helps"></a>

## Para qué sirve

- **Comparte una lista de comprobación que pueda usar todo el equipo.** Envía tu lista para publicaciones una sola vez. Una persona encargada de la revisión puede leer la versión enviada y aprobar su inclusión en el catálogo compartido. Los compañeros pueden ver qué cambiará antes de instalarla.
- **Evita que las mejoras entren en vigor por sorpresa.** Después de una publicación, alguien propone un paso adicional para detectar notas de actualización que falten. Una persona revisora ve exactamente qué cambió y puede publicar esa propuesta como versión nueva. Los compañeros eligen cuándo actualizar.
- **Experimenta sin modificar la copia del equipo.** Guarda una reescritura de tu habilidad de revisión de código en una biblioteca privada. Compárala con una revisión anterior, restaura esa revisión si la prefieres o envía una versión concreta para revisión cuando esté lista para compartir.

El [catálogo en el navegador](docs/usage.md#browse-the-registry-in-a-browser) permite explorar, comparar y revisar. Instala las habilidades en la configuración de un agente con la [CLI o un harness conectado](docs/quickstart.md#use-with-a-harness). La aprobación registra la decisión de una persona revisora sobre esa versión; no garantiza cómo se comportará un agente.

<a name="quickstart"></a>

## Inicio rápido

**Linux:** para instalar Skillstore e iniciar su servicio privado de usuario, ejecuta lo siguiente en una sesión de inicio de sesión de systemd. Necesitarás `curl` y, para la versión publicada de Python v0.3.0, Python 3.11+ y `uv`.

```bash
curl -fsSL https://raw.githubusercontent.com/soulsteads/soulsteads-agent-skillstore/main/install.sh | bash -s -- --service
```

Abre la URL que se imprime e inicia sesión con el token de revisión del archivo privado. El registro empieza vacío, listo para tus habilidades. ¿Ya lo instalaste mediante Homebrew? [Reutiliza esa CLI para el servicio](docs/quickstart.md#use-a-homebrew-installed-cli).

**Solo CLI (Linux o macOS):**

```bash
curl -fsSL https://raw.githubusercontent.com/soulsteads/soulsteads-agent-skillstore/main/install.sh | bash
```

Esto instala la CLI sin un servicio, al igual que [Homebrew](docs/release-channels.md). En macOS, inicializa el registro antes de seguir la [configuración de LaunchAgent](docs/usage.md#macos-launchd).

[Comprueba tu versión instalada](docs/quickstart.md#install-the-stable-release). La opción `--version` de Python está disponible en compilaciones de código fuente más recientes; la versión publicada v0.3.0 es anterior a esa opción.

[Inicia tu propio registro privado](docs/quickstart.md#start-your-own-registry) · [Añade tu primera habilidad](docs/quickstart.md#quickstart)

<a name="guides"></a>

## Guías

- [Configurar un registro compartido](docs/usage.md#shared-registries)
- [Explorar habilidades en un navegador](docs/usage.md#browse-the-registry-in-a-browser)
- [Hacer copias de seguridad privadas de habilidades](docs/usage.md#tracking-only-mode)
- [Conectar un harness](docs/quickstart.md#use-with-a-harness)

[Arquitectura](docs/ARCHITECTURE.md) · [Soporte y comprobaciones de publicación](docs/support.md)

*Parte de la [infraestructura de equipos de agentes Soulsteads](https://github.com/soulsteads/soulsteads); usa Skillstore de forma independiente con su CLI documentada o un harness compatible.*

<a name="license"></a>

## Licencia

Skillstore y la habilidad `manage-skills` que incluye se distribuyen bajo la [licencia Apache 2.0](LICENSE). Las habilidades distribuidas mediante el registro conservan sus propias licencias.

Consulta los [canales de publicación](docs/release-channels.md) para conocer los archivos nativos, Debian, Homebrew y la versión preliminar de Rust, que requiere activación explícita.

<!-- Soulsteads project concept and direction: Scott Glover (scottgl@gmail.com). -->
