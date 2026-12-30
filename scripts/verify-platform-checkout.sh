#!/usr/bin/env bash
# Fresh trusted checkout only. The reviewed literal pin is not read from .gitmodules.
# Source: Platform cf856c4, docs/component-distribution.md.
PLATFORM_COMMIT=cf856c40882b6c1ef34a207733b09c1fd5e8143b
set -euo pipefail
export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null
export GIT_TERMINAL_PROMPT=0 GIT_ALLOW_PROTOCOL=https
[[ "$PLATFORM_COMMIT" =~ ^[0-9a-f]{40}$ ]]
[[ -f .gitmodules && ! -L .gitmodules ]]
modules=$(git rev-parse HEAD:.gitmodules)
[[ "$(git ls-tree HEAD -- .gitmodules)" == "100644 blob $modules"$'\t.gitmodules' ]]
[[ "$(git ls-files --stage -- .gitmodules)" == "100644 $modules 0"$'\t.gitmodules' ]]
[[ "$(git hash-object --no-filters .gitmodules)" == "$modules" ]]
git config --no-includes --blob HEAD:.gitmodules -z --list |
  cmp -s - <(printf '%s\0' $'submodule.platform.path\nplatform' \
    $'submodule.platform.url\nhttps://github.com/soulsteads/soulsteads-platform')
[[ "$(git ls-tree HEAD -- platform)" == "160000 commit $PLATFORM_COMMIT"$'\tplatform' ]]
[[ "$(git ls-files --stage -- platform)" == "160000 $PLATFORM_COMMIT 0"$'\tplatform' ]]
# Fresh checkout: no pre-existing local submodule URL override.
if git config --local --get-all submodule.platform.url >/dev/null; then
  exit 1
fi
git -c submodule.recurse=false -c credential.helper= submodule update --init --checkout -- platform
python3 -B platform/tooling/component_bundle.py verify-consumer \
  --consumer . \
  --bundle src/skillstore/_platform \
  --commit "$PLATFORM_COMMIT" \
  --component python-debian-version \
  --component python-json-pairs \
  --manifest-sha256 344bb305502d960809c64adc3420309608080776fc89ff0987d30e8de11ba2d8
python3 -B platform/tooling/component_bundle.py verify-consumer \
  --consumer . \
  --bundle src/skillstore/web_assets/platform-ui --commit "$PLATFORM_COMMIT" \
  --component ui-theme \
  --manifest-sha256 43f24a7bc11b045c7190e79f631cfcae7b6d33412ba76313a85409e7abcc630a
python3 -B platform/tooling/component_bundle.py verify-consumer \
  --consumer . \
  --bundle rust/src/product_app --commit "$PLATFORM_COMMIT" \
  --component rust-product-app --component rust-loopback-cookie --component rust-user-layout \
  --manifest-sha256 4c1f10fb4a5725638eed4509794a70dbff667c94d08c431c3d12dcc660c754d3
python3 -B platform/tooling/component_bundle.py verify-consumer \
  --consumer . \
  --bundle rust/src/platform_service --commit "$PLATFORM_COMMIT" \
  --component rust-user-service --component rust-systemd-literal \
  --component rust-service-control --component rust-service-systemd \
  --component rust-service-launchd \
  --manifest-sha256 7571269365d0ef9c871dfe6c42c7b0d056bbd04477b678ff51ea62a9a10b747b
# Only these exact repository-relative links; Cargo flattens them into regular
# package files. The stable package contains the canonical assets directly.
for entry in 'web_assets ../src/skillstore/web_assets' 'sync_sql ../src/skillstore/sync_sql' \
  'host_plugins/hermes ../../plugins/skillstore-sync' \
  'host_plugins/openclaw ../../integrations/openclaw/skillstore-sync' \
  'LICENSE ../LICENSE' 'NOTICE ../NOTICE'; do
  read -r name target <<< "$entry"
  [[ -L "rust/$name" && "$(readlink "rust/$name")" == "$target" ]]
done
python3 -I -B scripts/verify-platform-components.py
