# Packaging and release artifacts

## Release artifacts

[v0.2.0](https://github.com/soulsteads/soulsteads-agent-skillstore/releases/tag/v0.2.0)
publishes `soulsteads_agent_skillstore-0.2.0-py3-none-any.whl`,
`soulsteads_agent_skillstore-0.2.0.tar.gz`, and `SHA256SUMS`. Verify the matching
checksum before installing either artifact. The [quickstart](quickstart.md)
uses the wheel in an activated Python environment; the source distribution can
be installed with the same package manager when source installation is preferred.

## Debian package

For Debian 13 or later, build a binary package from a clean checkout with `uv`
and `dpkg-deb` available. This does not install the package or activate a service:

```sh
scripts/build-deb.sh --out-dir ./dist/debian
```

The build creates a wheel from source and packages its Python payload under
`/usr/lib/python3/dist-packages`. It includes both `soulsteads-skillstore` and
the `skillstore` compatibility alias, bundled skills, and Hermes plugins. The
package depends on Python 3.11+ and PyYAML; its isolated CLI smoke test also
needs the system Python `yaml` module, so install Debian's `python3-yaml` when
building locally. Git-backed skill commands are a Debian `Recommends`.

The Debian version comes from the built wheel's release version and preserves
prerelease and epoch ordering. Python local version labels such as `+local` are
not supported for Debian builds. Epochs appear as `%3a` in artifact filenames
and `:` in package metadata.

For containers, see the [container deployment guide](containers.md). For
installation, registry operation, and recovery, return to the [operator guide](usage.md).
