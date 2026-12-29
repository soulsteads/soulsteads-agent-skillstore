#!/usr/bin/env bash
# Exercise the generated root installer against the exact hosted payload.
# Only the asset download is redirected to a local file.
set -euo pipefail
umask 077
assets=$(cd "${1:?release assets}" && pwd -P)
(cd "$assets" && shasum -a 256 -c SHA256SUMS)
scratch=$(mktemp -d)
scratch=$(cd "$scratch" && pwd -P)
trap 'rm -rf -- "$scratch"' EXIT
export HOME="$scratch/home" TMPDIR="$scratch" XDG_CONFIG_HOME="$scratch/config"
export SKILLSTORE_TEST_ASSETS="$assets"
mkdir "$HOME" "$scratch/tools"
cat > "$scratch/tools/curl" <<'CURL'
#!/usr/bin/env bash
set -euo pipefail
while [[ "$1" != https://* ]]; do shift; done
[[ $1 == https://github.com/soulsteads/soulsteads-agent-skillstore/releases/download/v*/soulsteads-agent-skillstore-*.tar.gz ]]
[[ $2 == --output || $2 == -o ]]
cp "$SKILLSTORE_TEST_ASSETS/${1##*/}" "$3"
if [[ -n ${SKILLSTORE_TEST_BAD_ASSET:-} ]]; then printf 'corruption' >> "$3"; fi
CURL
chmod 700 "$scratch/tools/curl"
for tool in uv python3 python3.12 systemctl; do
    printf '#!/bin/sh\nexit 97\n' > "$scratch/tools/$tool"
    chmod 700 "$scratch/tools/$tool"
done
export PATH="$scratch/tools:$PATH"
if SKILLSTORE_TEST_BAD_ASSET=1 bash "$assets/install.sh" >"$scratch/failed.log" 2>&1; then
    echo "Unexpectedly installed altered payload" >&2
    exit 1
fi
grep -F 'Native archive checksum mismatch' "$scratch/failed.log"
test ! -e "$HOME/.soulsteads"
cmp "$assets/install.sh" "$assets/install-prefix.sh"
if SKILLSTORE_TEST_BAD_ASSET=1 bash "$assets/install.sh" --channel stable --prefix "$scratch/prefix" >"$scratch/failed-prefix.log" 2>&1; then
    echo "Unexpectedly installed altered payload into explicit prefix" >&2
    exit 1
fi
grep -F 'Release archive checksum mismatch' "$scratch/failed-prefix.log"
test ! -e "$scratch/prefix"
bash "$assets/install.sh" --channel stable --prefix "$scratch/prefix"
"$scratch/prefix/bin/skillstore" --version
bash tests/standalone-install.sh "$assets/install.sh"
if [[ $(uname -s) == Linux ]]; then
    bash "$assets/install.sh" --prepare-service --installed-cli "$scratch/prefix/bin/soulsteads-skillstore"
    test -f "$XDG_CONFIG_HOME/systemd/user/soulsteads-agent-skillstore.service"
    test -f "$HOME/.soulsteads/skillstore/local-reviewer.token"
    test ! -e "$HOME/.soulsteads/skillstore/venv"
    "$scratch/prefix/bin/skillstore" --store "$HOME/.soulsteads/skillstore/registry" verify
fi
echo "PASS generated native installers and private service preparation"
