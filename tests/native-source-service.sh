#!/usr/bin/env bash
# The documented service setup must accept the output of ./build.sh.
set -euo pipefail
umask 077
root=$(cd "$(dirname "$0")/.." && pwd -P)
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
export HOME="$scratch/home" XDG_CONFIG_HOME="$scratch/config"
mkdir -p "$HOME/.soulsteads/bin" "$scratch/tools"
cli="$HOME/.soulsteads/bin/soulsteads-skillstore"
for tool in curl systemctl uv python python3; do
    printf '#!/bin/sh\necho "unexpected invocation" >> "%s/calls"\nexit 97\n' "$scratch" >"$scratch/tools/$tool"
    chmod 700 "$scratch/tools/$tool"
done
export PATH="$scratch/tools:$PATH"
prepare() {
    bash "$root/install.sh" --prepare-service --installed-cli "$cli"
}
cp /usr/bin/false "$cli"
if prepare; then exit 1; fi
test ! -e "$HOME/.soulsteads/skillstore"
cp "${1:?supply the source-built native CLI}" "$cli"
prepare
state="$HOME/.soulsteads/skillstore"
unit="$XDG_CONFIG_HOME/systemd/user/soulsteads-agent-skillstore.service"
test "$(stat -c %a "$state/local-agent.token")" = 600
test "$(stat -c %a "$state/local-reviewer.token")" = 600
test ! -e "$state/venv"
grep -F "$cli" "$unit"
grep -F -- '"--private-read"' "$unit"
"$cli" --store "$state/registry" verify
sha256sum "$unit" "$state/local-agent.token" "$state/local-reviewer.token" >"$scratch/installed"
if prepare; then exit 1; fi
sha256sum --status -c "$scratch/installed"
test ! -e "$scratch/calls"
echo 'PASS private service setup from a native source launcher'
