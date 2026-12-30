# Pinned Platform components

The `_platform` directory inside `src/skillstore/` is a generated source bundle, not a second implementation. Keep the product's decoder, validation, exception messages, package metadata and installer policy local. The product and its installed wheel need no network connection or separate Platform installation for these helpers.

The Python pin `platform-components.pin.json` records the reviewed public Platform source commit, manifest digest and exporter commit. The shared dashboard palette is a separate `platform-ui/` bundle in the canonical Python web assets, with the same independently reviewed source commit and manifest digest. Do not update the pin from a changed bundle; review the new source and record the expected digest independently. The product includes Platform's Apache-2.0 notice.

The development checkout has a fixed public Git submodule at `platform/`. It
records the same source commit as the generated component manifest. The
submodule is never packaged or accessed by the installed CLI. Ordinary source
archives, wheels and Debian packaging use the verified committed snapshots
without Git or a separate Platform install.

## Verify a development checkout

From a fresh trusted product checkout, run:

```bash
bash scripts/verify-platform-checkout.sh
```

The script first checks the canonical Git submodule declaration and reviewed
gitlink before fetching the exact public commit over HTTPS without credentials.
It then verifies the Python helpers, shared UI, native app launcher and
user service components against that exact source. The Rust snapshots in
`rust/src/product_app/` and `rust/src/platform_service/` include the loopback
cookie and service definition checks. Each bundle has a separate manifest
digest. The product's independent artifact verifier checks the Python packages.
CI runs this before using the generated helpers. For an already initialized
checkout, verify the Python package offline as follows. Use the fresh checkout check above for the full component comparison.

```bash
python3 -I -B scripts/verify-platform-components.py
```

## Update reviewed components

Review the new Platform source revision independently; update the gitlink,
generated bundles, manifest pins, and CI's reviewed literals together. Export
only the selected components from the reviewed commit in the local Platform
checkout to a new directory outside that checkout. The
[Platform component distribution guide](https://github.com/soulsteads/soulsteads-platform/blob/89cc9b9b4be9/docs/component-distribution.md)
explains the export and verification commands. Never edit generated helper
files or silently update the pin to match changed bundle contents.

## Verify release artifacts without Git

After building a wheel and source distribution, verify the actual output
files with the product's independent source and archive check:

```bash
python3 -I -B scripts/verify-platform-components.py \
  --wheel dist/your-package.whl --sdist dist/your-package.tar.gz
```

The verifier checks the exact helper, UI, SQL and sync plugin bytes in the
wheel and source distribution. It also checks the independently pinned
palette manifest and rejects Git metadata or a full Platform checkout.
Each of the following sources serves both implementations.

| Canonical source | Native build link | Use |
| --- | --- | --- |
| `src/skillstore/web_assets` | `rust/web_assets` | HTML, CSS, scripts, icons, issue descriptions and shared palette |
| `src/skillstore/sync_sql` | `rust/sync_sql` | Database schema, directory, group delivery and withdrawal queries |
| `plugins/skillstore-sync` | `rust/host_plugins/hermes` | Hermes adapter and portable helper |
| `integrations/openclaw/skillstore-sync` | `rust/host_plugins/openclaw` | OpenClaw adapter and manifest |

Cargo flattens those links into regular files in the packaged crate. The
container builds directly from the same sources. Only the UI allowlist is
served over HTTP. The CLI exports adapters locally with `sync-plugin`.
See the [native qualification guide](../rust/README.md#refresh-the-shared-dashboard-palette).
The product package workflow also runs product-owned installation and behavior tests.
