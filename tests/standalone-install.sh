#!/usr/bin/env bash
# Verify the public installer against real release assets, in a disposable home.
set -euo pipefail
installer=${1:-install.sh}
work=$(mktemp -d "${TMPDIR:-/tmp}/skillstore-install-test.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
export HOME="$work/home with spaces" XDG_DATA_HOME="$work/data with spaces" XDG_CONFIG_HOME="$work/config"
export XDG_CACHE_HOME="$work/unavailable-cache" TMPDIR="$work/tmp"
mkdir -p "$HOME" "$TMPDIR" "$work/fake-bin"
touch "$XDG_CACHE_HOME"
# A fresh CLI-only install may check whether a user manager exists. Simulate
# an unavailable manager; mark and refuse every other service manager action.
printf '#!/bin/sh\nif [ "$#" -eq 2 ] && [ "$1" = --user ] && [ "$2" = show-environment ]; then exit 1; fi\ntouch "$HOME/systemctl-called"\nexit 99\n' > "$work/fake-bin/systemctl"
chmod +x "$work/fake-bin/systemctl"
export PATH="$work/fake-bin:$PATH"
unset UV_CACHE_DIR SKILLSTORE_STORE
# Refuse an unsafe shared parent/bin before downloading or writing a registry.
mkdir -m 700 "$work/other"
ln -s "$work/other" "$HOME/.soulsteads"
if bash -s < "$installer" > "$work/unsafe-suite.log" 2>&1; then
  printf '%s\n' 'Installer unexpectedly followed the shared parent link.' >&2; exit 1
fi
grep -F 'Unsafe Skillstore directory' "$work/unsafe-suite.log" >/dev/null
[[ -z $(ls -A "$work/other") ]]
rm "$HOME/.soulsteads"
mkdir -m 700 "$HOME/.soulsteads"
ln -s "$work/other" "$HOME/.soulsteads/bin"
if bash -s < "$installer" > "$work/unsafe-bin.log" 2>&1; then
  printf '%s\n' 'Installer unexpectedly followed the shared bin link.' >&2; exit 1
fi
grep -F 'Unsafe Skillstore directory' "$work/unsafe-bin.log" >/dev/null
[[ -z $(ls -A "$work/other") && ! -e "$HOME/.soulsteads/skillstore" ]]
rm "$HOME/.soulsteads/bin"
rmdir "$HOME/.soulsteads"
if grep -q "^native_version=''$" "$installer"; then
  # The wheel is fetched normally, but its PyYAML dependency is unavailable.
  # Neither failure may claim the installation path or leave private staging.
  printf 'PyYAML<6\n' > "$work/constraints.txt"
  for setting in UV_OFFLINE=1 "UV_CONSTRAINT=$work/constraints.txt"; do
    if env "$setting" bash -s -- --version v0.3.0 < "$installer" > "$work/dependency.log" 2>&1; then
      printf '%s\n' 'Unexpected success with unavailable dependencies.' >&2
      exit 1
    fi
    [[ ! -e $HOME/.soulsteads && -z $(ls -A "$TMPDIR") ]]
    grep -qF 'Could not prepare stable Skillstore dependencies' "$work/dependency.log"
  done
fi
UV_NO_CACHE=1 bash -s < "$installer" > "$work/install.log"
[[ -z $(ls -A "$TMPDIR") ]]
service="$HOME/.soulsteads/skillstore"
cli="$HOME/.soulsteads/bin/soulsteads-skillstore"
[[ -x $cli ]] || { printf '%s\n' 'No durable CLI after the default Bash install' >&2; exit 1; }
"$cli" --help | grep -E '^(usage: soulsteads-skillstore|Usage: skillstore-rust)' > /dev/null
"$HOME/.soulsteads/bin/skillstore" --help >/dev/null
[[ ! -e $XDG_CONFIG_HOME && ! -e $HOME/systemctl-called ]]
[[ ! -e $service/registry && ! -e $service/demo-skill && ! -e $HOME/Library/LaunchAgents ]]
if grep -Eq 'Ready registry:|Private demo directory:|Optional browser demo' "$work/install.log"; then
  printf '%s\n' 'Default installer unexpectedly ran the demo.' >&2
  exit 1
fi
# The standard installation may be updated; an identical published release
# must succeed as a no-op rather than refuse or replace the owned launchers.
alias="$HOME/.soulsteads/bin/skillstore"
cli_target=$(readlink -- "$cli")
alias_target=$(readlink -- "$alias")
alias_payload=$alias_target
[[ $alias_payload == /* ]] || alias_payload="${alias%/*}/$alias_payload"
identity=$(ls -di -- "$cli" "$alias" "$cli_target" "$alias_payload")
if command -v sha256sum >/dev/null; then
  hash=(sha256sum)
else
  hash=(shasum -a 256)
fi
checksums=$("${hash[@]}" "$cli_target" "$alias_payload")
printf 'keep fixture state\n' > "$service/reinstall-marker"
entries=$(ls -A "$service")
if ! bash -s < "$installer" > "$work/reinstall.log" 2>&1; then
  cat "$work/reinstall.log" >&2
  printf '%s\n' 'Identical default reinstall did not succeed' >&2
  exit 1
fi
grep -F 'already installed' "$work/reinstall.log" >/dev/null
[[ $(readlink -- "$cli") == "$cli_target" && $(readlink -- "$alias") == "$alias_target" ]]
[[ $(ls -di -- "$cli" "$alias" "$cli_target" "$alias_payload") == "$identity" ]]
[[ $("${hash[@]}" "$cli_target" "$alias_payload") == "$checksums" ]]
[[ $(cat "$service/reinstall-marker") == 'keep fixture state' && $(ls -A "$service") == "$entries" ]]
[[ -z $(ls -A "$TMPDIR") && ! -e $XDG_CONFIG_HOME && ! -e $HOME/systemctl-called ]]
[[ ! -e $service/registry && ! -e $service/local-agent.token && ! -e $service/local-reviewer.token ]]
"$cli" --help >/dev/null
"$alias" --help >/dev/null
bash -s -- --demo < "$installer" > "$work/demo.log"
grep -F 'Optional browser demo' "$work/demo.log" > /dev/null
grep -F 'Ready registry:' "$work/demo.log" > /dev/null
mkdir "$work/no-install"
export UNEXPECTED_INSTALL_TOOL="$work/unexpected-install-tool"
for tool in curl uv; do
  printf '#!/bin/sh\nprintf "%%s\\n" "$0" >> "$UNEXPECTED_INSTALL_TOOL"\nexit 99\n' > "$work/no-install/$tool"
  chmod +x "$work/no-install/$tool"
done
PATH="$work/no-install:${cli%/*}:$PATH" bash -s -- --installed < "$installer" > "$work/installed-demo.log"
grep -F 'Ready registry:' "$work/installed-demo.log" > /dev/null
[[ ! -e $UNEXPECTED_INSTALL_TOOL && ! -e $XDG_CONFIG_HOME && ! -e $service/registry && ! -e $HOME/systemctl-called ]]
if [[ $(uname -s) == Linux && $EUID != 0 ]]; then
  prepare_args=(--prepare-service)
  if [[ -x "$service/native/bin/soulsteads-skillstore" ]] && grep -q "^native_version=''$" "$installer"; then
    # The raw dynamic installer requires an explicit trusted native CLI to
    # reuse it; the generated immutable native installer has its own pins.
    prepare_args+=(--installed-cli "$cli")
  fi
  # A failed prepare must leave the existing CLI ready to retry after fixing
  # the config directory, without stranding a registry or either token.
  mkdir -m 500 "$XDG_CONFIG_HOME"
  if PATH="$work/no-install:$PATH" bash -s -- "${prepare_args[@]}" < "$installer" > "$work/readonly.log" 2>&1; then
    printf '%s\n' 'Unexpected service setup under read-only config.' >&2
    exit 1
  fi
  chmod 700 "$XDG_CONFIG_HOME"
  [[ -z $(ls -A "$XDG_CONFIG_HOME") && ! -e $service/registry ]]
  [[ ! -e $service/local-agent.token && ! -e $service/local-reviewer.token ]]
  "$cli" --help >/dev/null

  # Preparing a service after a normal install must work in the same HOME.
  if ! PATH="$work/no-install:$PATH" bash -s -- "${prepare_args[@]}" < "$installer" > "$work/prepare.log" 2>&1; then
    cat "$work/prepare.log" >&2
    printf '%s\n' 'Service preparation failed after the default install in the same home.' >&2
    exit 1
  fi
  unit="$XDG_CONFIG_HOME/systemd/user/soulsteads-agent-skillstore.service"
  grep -qF -- '"--host" "127.0.0.1" "--port" "8765" "--private-read"' "$unit"
  [[ -d $service/registry && $(stat -c '%a' "$service/local-agent.token") == 600 ]]
  [[ ! -e $HOME/systemctl-called && ! -e $UNEXPECTED_INSTALL_TOOL ]]
  "$cli" --help >/dev/null
  printf '%s\n' 'Verified: prepare-only works after the default install in the same home.'

  # The product root and shared bin are owned/private, and the new installer
  # does not even create the former default data directory.
  [[ $(stat -c '%a' "$HOME/.soulsteads") == 700 ]]
  [[ $(stat -c '%a' "$service") == 700 ]]
  [[ $(stat -c '%a' "$HOME/.soulsteads/bin") == 700 ]]
  [[ ! -e $XDG_DATA_HOME && ! -e $HOME/.local/bin ]]
  printf '%s\n' 'Verified: new configuration and bin roots, old defaults untouched.'
fi
printf '%s\n' 'Verified: durable stable CLI, no default demo/service, identical reinstall is a no-op, explicit demo works.'
