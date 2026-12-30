#!/usr/bin/env bash
set -euo pipefail
umask 077

die() { printf '%s\n' "$*" >&2; exit 1; }
need() { command -v "$1" >/dev/null || die "Required command not found: $1"; }
require() { need "$1"; }
select_release_hash() {
  if command -v sha256sum >/dev/null; then
    hash_command=(sha256sum)
  elif command -v shasum >/dev/null; then
    hash_command=(shasum -a 256)
  else
    die 'Install sha256sum or shasum first.'
  fi
}

# BEGIN Platform release-resolver.sh (147755eab640fb8271acab05cb8f6dd97f81062c)
# SPDX-License-Identifier: Apache-2.0
# The published release is the authority for dynamic installs. No user-supplied
# host, metadata endpoint, shell interpolation, arbitrary asset, or fallback.
resolve_tag() {
  local endpoint response effective code
  explicit_release_tag=${version:-}
  if [[ -n $version ]]; then
    endpoint="$base/releases/tag/$version"
  else
    endpoint="$base/releases/latest"
  fi
  response=$(curl -q --fail --silent --show-error --head --location --max-redirs 5 \
    --proto '=https' --proto-redir '=https' --connect-timeout 15 --max-time 30 \
    --output /dev/null --write-out '%{http_code}\t%{url_effective}' "$endpoint") \
    || die 'Could not resolve the official published GitHub release.'
  IFS=$'\t' read -r code effective <<< "$response"
  [[ $code == 200 && $effective == "$base/releases/tag/"* ]] || die 'Unexpected published release location.'
  tag=${effective#"$base/releases/tag/"}
  [[ $tag =~ ^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ && ${#tag} -le 40 \
    && $response == "$code"$'\t'"$base/releases/tag/$tag" ]] || die 'Expected a concrete numeric release tag.'
  [[ -z $version || $version == "$tag" ]] || die 'Published tag differs from the requested version.'
}

fetch() {
  local output=$1 limit=$2 duration=$3 url=$4 response code effective host
  response=$(curl -q --fail --silent --show-error --location --max-redirs 5 \
    --proto '=https' --proto-redir '=https' --connect-timeout 15 --max-time "$duration" \
    --max-filesize "$limit" --output "$output" --write-out '%{http_code}\t%{url_effective}' "$url") \
    || die 'GitHub download failed; no artifact was installed.'
  IFS=$'\t' read -r code effective <<< "$response"
  [[ $code == 200 && $effective == https://* ]] || die 'GitHub did not return a successful download.'
  host=${effective#https://}
  host=${host%%/*}
  case "$host" in
    github.com|release-assets.githubusercontent.com|objects.githubusercontent.com) ;;
    *) die 'Unexpected GitHub release attachment location.';;
  esac
  [[ $(wc -c < "$output" | tr -d ' ') -le $limit ]] || die 'Release download exceeds the approved size.'
}

# Only an explicitly selected, officially published prerelease can have an
# incomplete matrix. The public API is authoritative for channel and the
# selected asset's uploaded digest; an older stable tag is not a prerelease.
verify_partial_prerelease() {
  local metadata="$1.release.json" endpoint response
  [[ -n ${explicit_release_tag:-} && $explicit_release_tag == "$tag" ]] || die 'SHA256SUMS is missing the required release payloads.'
  command -v jq >/dev/null || die 'An incomplete prerelease requires jq to verify official GitHub metadata. Install jq or wait for the complete release.'
  [[ $base =~ ^https://github\.com/soulsteads/[a-z0-9-]+$ ]] || die 'Unexpected official release repository.'
  endpoint="https://api.github.com/repos/${base#https://github.com/}/releases/tags/$tag"
  # Do not redirect, authenticate, or parse metadata using text patterns.
  response=$(curl -q --fail --silent --show-error --proto '=https' \
    --connect-timeout 15 --max-time 30 --max-filesize 1048576 \
    --header 'Accept: application/vnd.github+json' --output "$metadata" \
    --write-out '%{http_code}\t%{url_effective}' "$endpoint") \
    || die 'Could not verify official prerelease metadata.'
  [[ $response == 200$'\t'"$endpoint" && $(wc -c < "$metadata" | tr -d ' ') -le 1048576 ]] \
    || die 'Unexpected official prerelease metadata response.'
  jq -e -s --arg tag "$tag" --arg asset "$asset" --arg digest "sha256:$digest" '
    length == 1 and (.[0] |
      type == "object" and .tag_name == $tag and .draft == false and .prerelease == true
      and (.assets | type == "array" and
        ([.[] | select(.name == $asset)] | length == 1 and
          .[0].state == "uploaded" and .[0].digest == $digest)))
  ' "$metadata" >/dev/null 2>&1 || die 'Incomplete release is not a verified published prerelease with the selected asset.'
}

verify_checksum_manifest() {
  local manifest=$1 row name sum count=0 seen=$'\n'
  local pattern='^([a-f0-9]{64})  ([A-Za-z0-9_+.-]+)$'
  digest=
  # Product adapter supplies exact full payload names (never globs or guesses).
  # Reject malformed lines, duplicates, unknown names, incomplete final
  # lines and a missing selected digest. Only verified explicit prereleases
  # may omit other payloads.
  while true; do
    row=
    if ! IFS= read -r row; then
      [[ -z $row ]] || die 'Incomplete SHA256SUMS line.'
      break
    fi
    [[ $row =~ $pattern ]] || die 'Malformed SHA256SUMS line.'
    sum=${BASH_REMATCH[1]} name=${BASH_REMATCH[2]}
    [[ $expected_names == *$'\n'"$name"$'\n'* ]] || die 'Unexpected SHA256SUMS payload.'
    [[ $seen != *$'\n'"$name"$'\n'* ]] || die 'Duplicate SHA256SUMS payload.'
    seen="$seen$name"$'\n'
    count=$((count+1))
    if [[ $name == "$asset" ]]; then digest=$sum; fi
  done < "$manifest"
  [[ -n $digest && $count -le $expected_count ]] || die 'SHA256SUMS is missing the required release payloads.'
  if [[ -n ${required_manifest_name:-} ]]; then
    [[ $seen == *$'\n'"$required_manifest_name"$'\n'* ]] || die 'SHA256SUMS is missing a required product metadata payload.'
  fi
  if [[ $count != "$expected_count" ]]; then
    verify_partial_prerelease "$manifest"
  fi
}
# END Platform release-resolver.sh

# BEGIN Platform source-checkout.sh (147755eab640fb8271acab05cb8f6dd97f81062c)
# SPDX-License-Identifier: Apache-2.0
# Source acquisition only. A generated product installer supplies fixed base,
# source_verify, private work, die and require. The caller owns its lock,
# build output, publication and any separately authorized setup.
git_safe() { git -c credential.helper= -c submodule.recurse=false -c http.followRedirects=false "$@"; }

resolve_source() {
  local inherited_git ref branch
  require git
  # Discard inherited Git configuration/identity. A caller may be inside a
  # checkout whose local URL rewrites differ from official source, or set
  # TMPDIR inside that checkout.
  for inherited_git in ${!GIT_@}; do unset "$inherited_git"; done
  export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null
  export GIT_TERMINAL_PROMPT=0 GIT_ALLOW_PROTOCOL=https GIT_ASKPASS=/bin/false
  export GIT_CEILING_DIRECTORIES="$work"
  git_safe init -q --bare --template= "$work/lookup"
  ref=$(git_safe -C "$work/lookup" ls-remote --refs "$base.git" refs/heads/main) || die 'Could not resolve official source.'
  IFS=$'\t' read -r revision branch <<< "$ref"
  [[ $revision =~ ^[a-f0-9]{40}$ && $branch == refs/heads/main && $ref == "$revision"$'\t'"$branch" ]] || die 'Invalid source revision.'
}

checkout_source() {
  source_dir="$work/source"
  [[ ${revision:-} =~ ^[a-f0-9]{40}$ && ! -e $source_dir && ! -L $source_dir ]] || die 'Invalid or already prepared source checkout.'
  git_safe init -q --template= "$source_dir"
  git_safe -C "$source_dir" remote add origin "$base.git"
  git_safe -C "$source_dir" fetch --no-tags --depth=1 origin "$revision" || die 'Could not fetch the exact source revision.'
  git_safe -C "$source_dir" checkout -q --detach "$revision" || die 'Could not check out official source.'
  (
    cd "$source_dir"
    [[ $(git rev-parse HEAD) == "$revision" ]] || die 'Source revision mismatch.'
    [[ -f build.sh && ! -L build.sh && -x build.sh ]] || die 'This source revision has no supported build.sh.'
    [[ $(git ls-tree HEAD -- build.sh) == 100755\ blob\ *$'\tbuild.sh' ]] || die 'Source build entrypoint is not tracked.'
  )
}

verify_source_checkout() (
  cd "$source_dir"
  [[ $(git rev-parse HEAD) == "$revision" ]] || die 'Source revision mismatch.'
  # Existing reviewed consumers have exactly one canonical Platform submodule.
  [[ $(git ls-tree -r HEAD | awk '$1 == "160000" {print $4}') == platform ]] || die 'Unexpected source submodules.'
  [[ -f .gitmodules && ! -L .gitmodules ]] || die 'Missing canonical Platform submodule declaration.'
  git config --no-includes --blob HEAD:.gitmodules -z --list |
    cmp -s - <(printf '%s\0' $'submodule.platform.path\nplatform' \
      $'submodule.platform.url\nhttps://github.com/soulsteads/soulsteads-platform') || die 'Unexpected source submodule URL.'
  case "$source_verify" in
    scripts/verify-platform.sh|scripts/verify-platform-source.sh|scripts/verify-platform-checkout.sh) ;;
    *) die 'Unknown product source verification hook.';;
  esac
  [[ -f "$source_verify" && ! -L "$source_verify" ]] || die 'Missing source verification hook.'
  entry=$(git ls-tree HEAD -- "$source_verify")
  [[ $entry == 100755\ blob\ *$'\t'"$source_verify" || $entry == 100644\ blob\ *$'\t'"$source_verify" ]] || die 'Source verification hook is not a tracked regular file.'
  bash "$source_verify"
)
# END Platform source-checkout.sh

# BEGIN Platform version-probe.sh (147755eab640fb8271acab05cb8f6dd97f81062c)
# SPDX-License-Identifier: Apache-2.0
# Private staged executable probe. identity is a fixed reviewed adapter
# literal. No publication or product initialization; caller owns diagnostics.
probe_version() {
  local executable=$1 expected=${2-} identity=${3:-$executables} reported probe_dir
  version_probe_error=
  verified_version=
  probe_dir=$(mktemp -d "$work/version-home.XXXXXXXX") || {
    version_probe_error='Could not prepare the private version check.'
    return 1
  }
  # A checksum proves bytes, not compatibility. Run only --version with an
  # isolated HOME and no inherited configuration, credentials or product env.
  chmod 700 "$executable" || {
    version_probe_error='Could not prepare the staged executable.'
    return 1
  }
  reported=$(cd "$probe_dir" && env -i PATH="$PATH" HOME="$probe_dir" TMPDIR="$work" \
    XDG_CONFIG_HOME="$probe_dir/.config" XDG_DATA_HOME="$probe_dir/.local/share" \
    "$executable" --version 2>/dev/null) || {
    version_probe_error='The verified executable cannot run on this system.'
    return 1
  }
  if [[ -n $expected ]]; then
    [[ $reported == "$identity $expected" ]] || {
      version_probe_error='Executable version differs from the selected release.'
      return 1
    }
  else
    [[ $reported == "$identity "* && ${#reported} -le 128 && $reported != *$'\n'* ]] || {
      version_probe_error='Source executable did not report the expected product identity.'
      return 1
    }
  fi
  verified_version=$reported
}
# END Platform version-probe.sh


# Populated only in the installer generated from a qualified native asset set.
# Empty pins keep the published v0.3.0 installation path intact.
native_version=''
native_linux_amd64=''
native_linux_arm64=''
native_macos_arm64=''
native_macos_x86_64=''

# Explicit isolated package installs share the same root script and pins.
# The subshell keeps cleanup local to this one mode.
install_prefix() (
channel=${1:?stable, rust or native channel}
prefix=${2:?absolute new installation prefix}
case "$prefix" in /*) ;; *) exit 2 ;; esac
[[ ! -e "$prefix" && ! -L "$prefix" ]] || die 'Installation prefix already exists.'
if [[ $channel == stable && -n $native_version ]]; then channel=native; fi
if [[ $channel == python ]]; then channel=stable; fi
case "$channel" in
    native)
        [[ -n $native_version ]] || { printf '%s\n' 'No pinned native stable release yet.' >&2; exit 2; }
        name=soulsteads-agent-skillstore; tag=v$native_version; version=$native_version ;;
    stable) name=soulsteads-agent-skillstore; tag=v0.3.0; version=${tag#v} ;;
    rust) name=soulsteads-agent-skillstore-rust; tag=rust-v0.2.0-beta.1; version=${tag#rust-v} ;;
    *) printf 'Choose stable, python, rust or native\n' >&2; exit 2 ;;
esac
case "$(uname -s):$(uname -m)" in
    Linux:x86_64) platform=linux-amd64 ;;
    Linux:aarch64|Linux:arm64) platform=linux-arm64 ;;
    Darwin:arm64) platform=macos-arm64 ;;
    Darwin:x86_64) platform=macos-x86_64 ;;
    *) exit 2 ;;
esac
if [[ "$channel" != stable && "$platform" == linux-* ]]; then
    minimum='^glibc ([0-9]{1,4})\.([0-9]{1,4})(\.[0-9]{1,4})?$'
    if ! libc=$(LC_ALL=C getconf GNU_LIBC_VERSION 2>/dev/null) ||
        [[ ! "$libc" =~ $minimum ]] ||
        (( 10#${BASH_REMATCH[1]} < 2 || (10#${BASH_REMATCH[1]} == 2 && 10#${BASH_REMATCH[2]} < 39) )); then
        printf 'Native Skillstore on Linux requires glibc 2.39 or later.\n' >&2
        exit 2
    fi
fi
select_release_hash
bundle="$name-$version-$platform"
archive="$bundle.tar.gz"
base="https://github.com/soulsteads/soulsteads-agent-skillstore/releases/download/$tag"
work=$(mktemp -d) || die 'Could not create private download directory.'
trap 'rm -rf -- "$work"' EXIT
get() { curl -q --proto '=https' --proto-redir '=https' --fail --silent --show-error --location --max-time 120 "$base/$1" -o "$work/$1"; }
if [[ "$channel" == native ]]; then
    case "$platform" in
        linux-amd64) expected=$native_linux_amd64 ;;
        linux-arm64) expected=$native_linux_arm64 ;;
        macos-arm64) expected=$native_macos_arm64 ;;
        macos-x86_64) expected=$native_macos_x86_64 ;;
    esac
else
    get SHA256SUMS || die 'Could not download release checksums.'
    expected=$(awk -v name="$archive" '$2 == name { print $1 }' "$work/SHA256SUMS") || die 'Could not read release checksums.'
fi
get "$archive" || die 'Could not download release archive.'
[[ "$expected" =~ ^[[:xdigit:]]{64}$ ]] || die 'Missing or invalid release archive checksum.'
actual=$("${hash_command[@]}" < "$work/$archive") || die 'Could not hash release archive.'
[[ "${actual%% *}" == "$expected" ]] || die 'Release archive checksum mismatch.'
tar -xzf "$work/$archive" -C "$work" || die 'Could not extract verified release archive.'
if [[ "$channel" == stable ]]; then
    "${PYTHON:-python3.12}" --version >/dev/null || die 'Required Python is unavailable.'
    PYTHON="${PYTHON:-python3.12}" bash "$work/$bundle/install.sh" "$prefix" || die 'Could not install verified Python package.'
else
    # Smoke the verified payload before creating the user's prefix.
    preview="$work/$bundle/bin/soulsteads-skillstore-rust"
    if [[ "$channel" == native ]]; then
        preview="$work/$bundle/bin/soulsteads-skillstore"
        alias_version=$("$work/$bundle/bin/skillstore" --version) || die 'Verified package alias version check failed.'
        [[ "$alias_version" == "skillstore-rust $version" ]] || die 'Verified package alias version mismatch.'
    fi
    preview_version=$("$preview" --version) || die 'Verified package version check failed.'
    [[ "$preview_version" == "skillstore-rust $version" ]] || die 'Verified package version mismatch.'
    "$preview" --help >/dev/null || die 'Verified package help failed.'
    mkdir "$prefix" || die 'Could not create installation prefix.'
    # Roll back only the directory this process just created. Do not remove a
    # moved/replaced prefix, or walk through a user-controlled symlink.
    identity=$(ls -di -- "$prefix") || die 'Could not identify installation prefix.'
    cleanup_preview() {
        if [[ ! -L "$prefix" && -d "$prefix" && $(ls -di -- "$prefix") == "$identity" ]]; then
            rm -rf -- "$prefix"
        fi
        rm -rf -- "$work"
    }
    trap cleanup_preview EXIT
    cp -R "$work/$bundle/." "$prefix/" || die 'Could not copy verified release package.'
    trap 'rm -rf -- "$work"' EXIT
fi

)

run_demo() {
  local cli=$1 work=$2 mode=$3 registry="$2/registry" token_file
  printf 'Private demo directory: %s\n' "$work"
  mkdir "$work/demo-skill"
  cat > "$work/demo-skill/SKILL.md" <<'SKILL'
---
name: demo-skill
description: Summarize a short note in one sentence.
---
Read the note and write one sentence that preserves its main point.
SKILL
  "$cli" init "$registry" --reviewer demo-reviewer
  "$cli" --store "$registry" --actor demo-author submit "$work/demo-skill" 1.0.0 \
    --source https://example.org/demo-skills.git --revision quickstart-v1
  "$cli" --store "$registry" --actor demo-reviewer review demo-skill 1.0.0 approve \
    --note 'Reviewed the demonstration instructions'
  "$cli" --store "$registry" search demo-skill
  "$cli" --store "$registry" inspect demo-skill --version 1.0.0
  printf 'Ready registry: %s\n' "$registry"
  printf 'Search again: %q --store %q search demo-skill\n' "$cli" "$registry"
  if [[ $mode == demo ]]; then
    token_file="$work/demo-browser.token"
    printf 'Optional browser demo (copy both commands):\n'
    printf '  %q --store %q --kind agent token demo-browser --token-file %q\n' "$cli" "$registry" "$token_file"
    printf '  %q --store %q serve --host 127.0.0.1 --port 8765 --private-read\n' "$cli" "$registry"
  fi
  printf 'Quickstart completed in %s seconds (elapsed).\n' "$SECONDS"
}

choose_linux_start() (
  local reply
  { exec 3<>/dev/tty; } 2>/dev/null || return 0
  while true; do
    printf 'Install and start the Skillstore user service? [Y/n] ' >&3
    IFS= read -r reply <&3 || return 0
    case "$reply" in
      ''|[yY]|[yY][eE][sS]) printf '%s\n' service; return ;;
      [nN]|[nN][oO]) printf '%s\n' foreground; return ;;
      *) printf 'Enter Y or n.\n' >&3 ;;
    esac
  done
)

# Keep setup inside a complete function definition so a truncated stream
# does not start installing before Bash has parsed the full script.
main() {
mode=cli
installed_cli=''
requested_version=''
stage=''
dynamic_native=false
source_verify=scripts/verify-platform-checkout.sh
base=https://github.com/soulsteads/soulsteads-agent-skillstore
case "${1-}" in
  "") [[ $# == 0 ]] || die 'See --help.' ;;
  --version)
    [[ $# == 2 && $2 =~ ^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ && ${#2} -le 40 ]] || die 'Expected --version vX.Y.Z.'
    requested_version=$2
    [[ -z $native_version || $requested_version == "v$native_version" ]] || die 'This generated native installer is pinned to its published version; use the root installer for another version.'
    ;;
  --source) [[ $# == 1 ]] || die 'See --help.'; mode=source ;;
  --channel)
    [[ $# == 4 && $3 == --prefix && -n $2 && -n $4 ]] || die 'Specify --channel stable|python|rust|native --prefix PATH. See --help.'
    install_prefix "$2" "$4"
    return
    ;;
  --demo|--installed) [[ $# == 1 ]] || die 'See --help.'; mode=${1#--} ;;
  --service|--prepare-service)
    mode=${1#--}
    if [[ $# == 3 && $2 == --installed-cli && -n $3 ]]; then
      installed_cli=$3
    elif [[ $# != 1 ]]; then
      die 'See --help.'
    fi
    ;;
  -h|--help)
    [[ $# == 1 ]] || die 'See --help.'
    cat <<'HELP'
Usage: bash install.sh [--version vX.Y.Z | --source | --demo | --installed | {--service | --prepare-service} [--installed-cli /path/to/soulsteads-skillstore]]
       bash install.sh --channel stable|python|rust|native --prefix /absolute/new-prefix

Install the latest stable Skillstore CLI under ~/.soulsteads/bin on Linux or macOS,
without cloning or building. Rerun to update a supported standard installation.
A fresh Linux install offers a background user service in an interactive
systemd login session. Choose n to run the new private registry in the
foreground. Headless installs print setup guidance. Upgrades preserve the
existing registry and service configuration. A bare update refuses to switch
between the Python and native engines; choose an explicit version deliberately.
Requires curl and network access. The legacy Python release also requires
Python 3.11+ and uv. Release downloads require sha256sum or shasum;
native archives also require tar. Source builds still require shasum for the
pinned build verifier.

  --version vX.Y.Z   Select an exact supported release (CLI only).
                     An incomplete published native prerelease requires jq.
  --source           Build official main with its native build.sh (CLI only).
  --demo             Run a disposable review demo with the stable release.
  --installed        Run the demo using soulsteads-skillstore already on PATH.

For a separate new installation prefix:
  --channel stable --prefix PATH  Install the pinned package (Python 3.12 for the legacy wheel archive).
  --channel python --prefix PATH  Install the historical Python v0.3.0 compatibility package.
  --channel rust --prefix PATH    Install the separate Rust preview package.
  --channel native --prefix PATH  Install a qualified pinned native stable package (if available).
  The prefix must be absolute and must not already exist. These modes do not start a service.

On Linux with systemd user services:
  --service          Set up a private registry under ~/.soulsteads/skillstore and start the catalog/API.
  --prepare-service  Set up the same registry and unit without starting it.
  --installed-cli    Reuse a trusted stable launcher (such as Homebrew) or
                     an explicitly selected native source build on Linux.

Neither mode replaces an existing registry, unit, or CLI installation.
See https://github.com/soulsteads/soulsteads-agent-skillstore/blob/main/docs/quickstart.md
HELP
    exit 0 ;;
  *) die 'See --help.' ;;
esac

SECONDS=0
if [[ $mode == installed ]]; then
  need soulsteads-skillstore
  cli=$(command -v soulsteads-skillstore)
  work=$(mktemp -d "${TMPDIR:-/tmp}/soulsteads-agent-skillstore.XXXXXXXX")
  run_demo "$cli" "$(cd "$work" && pwd -P)" "$mode"
  return 0
fi

service=false
if [[ $mode == service || $mode == prepare-service ]]; then
  service=true
fi
platform=$(uname -s)
case "$platform" in
  Linux) ;;
  Darwin) [[ $service == false ]] || die 'Service setup here is Linux-only. See the macOS setup in docs/quickstart.md.' ;;
  *) die 'This installer supports Linux and macOS.' ;;
esac
[[ $mode == demo || $EUID != 0 ]] || die 'Install Skillstore as your normal user, without sudo.'
version=${native_version:-0.3.0}
native_target() {
  case "$platform:$(uname -m)" in
    Linux:x86_64) target=linux-amd64 ;;
    Linux:aarch64|Linux:arm64) target=linux-arm64 ;;
    Darwin:x86_64) target=macos-x86_64 ;;
    Darwin:arm64) target=macos-arm64 ;;
    *) die 'Unsupported native Skillstore platform.' ;;
  esac
  if [[ $platform == Linux ]]; then
    minimum='^glibc ([0-9]{1,4})\.([0-9]{1,4})(\.[0-9]+)?$'
    libc=$(LC_ALL=C getconf GNU_LIBC_VERSION 2>/dev/null) || die 'Linux requires glibc 2.39 or later.'
    [[ $libc =~ $minimum ]] &&
      (( 10#${BASH_REMATCH[1]} > 2 || (10#${BASH_REMATCH[1]} == 2 && 10#${BASH_REMATCH[2]} >= 39) )) ||
      die 'Linux requires glibc 2.39 or later.'
  fi
}
if [[ -n $native_version && $mode != source ]]; then
  native_target
  case "$target" in
    linux-amd64) expected=$native_linux_amd64 ;;
    linux-arm64) expected=$native_linux_arm64 ;;
    macos-x86_64) expected=$native_macos_x86_64 ;;
    macos-arm64) expected=$native_macos_arm64 ;;
  esac
  [[ $expected =~ ^[0-9a-f]{64}$ ]] || die 'Missing native release checksum.'
fi
config_home=${XDG_CONFIG_HOME:-"$HOME/.config"}
suite="$HOME/.soulsteads"
bin="$suite/bin"
[[ $mode == demo || ( $HOME == /* && $config_home == /* ) ]] || die 'HOME and XDG_CONFIG_HOME must be absolute paths.'
# A shared config/bin directory may exist because another product was
# installed. Do not follow a link or create files in a shared writable path.
check_private_directory() {
  local path=$1 mode
  [[ ! -L $path ]] || die "Unsafe Skillstore directory: $path"
  if [[ -e $path ]]; then
    [[ -d $path && -O $path && $(cd -P -- "$path" && pwd -P) == "$path" ]] ||
      die "Unsafe Skillstore directory: $path"
    mode=$(stat -c '%a' "$path" 2>/dev/null || stat -f '%Lp' "$path") ||
      die "Could not inspect $path"
    [[ $mode =~ ^[0-7]{1,4}$ ]] && (( (8#$mode & 0077) == 0 )) ||
      die "Use a private Skillstore directory (0700): $path"
  fi
}
if [[ $mode != demo ]]; then
  [[ -d $HOME && -O $HOME && ! -L $HOME && $(cd -P -- "$HOME" && pwd -P) == "$HOME" ]] ||
    die 'Use a physical HOME directory owned by your account.'
  check_private_directory "$suite"
  check_private_directory "$bin"
fi
create_private_directory() {
  local path=$1
  check_private_directory "$path"
  if [[ ! -e $path ]]; then
    mkdir -m 700 -- "$path" || die "Could not create $path"
  fi
  check_private_directory "$path"
}
# A bare release update follows the stable channel, but must not silently
# replace an installed Python CLI with Rust (or the reverse). An explicit
# version remains the operator's deliberate release selection.
implicit_engine_change() {
  [[ -z $requested_version ]] || return 1
  case "$1" in
    */native/bin/soulsteads-skillstore) [[ $2 == */venv/bin/soulsteads-skillstore ]] ;;
    */venv/bin/soulsteads-skillstore) [[ $2 == */native/bin/soulsteads-skillstore ]] ;;
    *) return 1 ;;
  esac
}
engine_change_message='The default release uses a different Skillstore engine. Existing launchers were not changed. Select an explicit --version vX.Y.Z after reviewing release compatibility.'

# Only skip publication when the existing Python environment matches the
# already verified, freshly staged one. Never execute the old environment to
# decide whether it is intact; an incomplete package needs the verified new slot.
python_install_matches() (
  local previous=$1 selected=$2 old_site new_site site special name new_script selected_quoted previous_quoted plain quoted
  local -a sites
  shopt -s nullglob
  for site in "$previous/lib" "$selected/lib"; do
    [[ -d $site && ! -L $site ]] || return 1
  done
  sites=("$selected"/lib/python*/site-packages)
  [[ ${#sites[@]} == 1 ]] || return 1
  new_site=${sites[0]}
  old_site="$previous/${new_site#"$selected/"}"
  for site in "$old_site" "$new_site"; do
    [[ -d $site && ! -L $site && ! -L ${site%/*} ]] || return 1
    special=$(find "$site" ! -type f ! -type d -print -quit) || return 1
    [[ -z $special ]] || return 1
  done
  # Bytecode and installer receipt metadata are generated per installation;
  # all package and dependency source/binary bytes and remaining metadata match.
  diff -qr -x __pycache__ -x RECORD -x direct_url.json -x uv_cache.json \
    "$old_site" "$new_site" >/dev/null 2>&1 || return 1
  # Bytecode can be loaded despite intact source. Validate cache bytes using
  # only the trusted staged interpreter, never import or execute old modules.
  "$selected/bin/python" -I -S -B - "$old_site" <<'PY' || return 1
import importlib.util
import importlib._bootstrap_external as code_cache
from pathlib import Path
import re
import sys

site = Path(sys.argv[1])
for cached in site.rglob("__pycache__/*"):
    if not cached.is_file() or not cached.name.endswith(".pyc"):
        raise SystemExit(1)
    match = re.fullmatch(r".+\." + re.escape(sys.implementation.cache_tag)
                         + r"(?:\.opt-([12]))?\.pyc", cached.name)
    if not match or cached.stat().st_size > 16 * 1024 * 1024:
        raise SystemExit(1)
    source = Path(importlib.util.source_from_cache(str(cached)))
    metadata = source.stat()
    if not source.is_file() or metadata.st_size > 16 * 1024 * 1024:
        raise SystemExit(1)
    raw = cached.read_bytes()
    if len(raw) < 16 or raw[:4] != importlib.util.MAGIC_NUMBER:
        raise SystemExit(1)
    data = source.read_bytes()
    code = compile(data, str(source), "exec", dont_inherit=True,
                   optimize=int(match.group(1) or 0))
    flags = int.from_bytes(raw[4:8], "little")
    if flags == 0:
        expected = code_cache._code_to_timestamp_pyc(code, int(metadata.st_mtime), metadata.st_size)
    elif flags in (1, 3):
        expected = code_cache._code_to_hash_pyc(code, importlib.util.source_hash(data), flags == 3)
    else:
        raise SystemExit(1)
    if raw != expected:
        raise SystemExit(1)
PY
  [[ -f $previous/pyvenv.cfg && ! -L $previous/pyvenv.cfg ]] &&
    cmp -s -- "$previous/pyvenv.cfg" "$selected/pyvenv.cfg" || return 1
  selected_quoted=${selected//\'/\'\"\'\"\'}
  previous_quoted=${previous//\'/\'\"\'\"\'}
  for name in soulsteads-skillstore skillstore; do
    [[ -f $previous/bin/$name && ! -L $previous/bin/$name && -x $previous/bin/$name ]] || return 1
    # Preserve all trailing bytes and normalize only the fresh slot path.
    # Compare the old file as bytes, rather than executing or loading it.
    new_script=$(cat "$selected/bin/$name" && printf .) || return 1
    plain="#!$selected/bin/python"$'\n'
    quoted='#!/bin/sh'$'\n'"'''exec' '$selected_quoted/bin/python' \"\$0\" \"\$@\""$'\n'
    if [[ $new_script == "$plain"* ]]; then
      new_script="#!$previous/bin/python"$'\n'"${new_script#"$plain"}"
    elif [[ $new_script == "$quoted"* ]]; then
      new_script='#!/bin/sh'$'\n'"'''exec' '$previous_quoted/bin/python' \"\$0\" \"\$@\""$'\n'"${new_script#"$quoted"}"
    else
      return 1
    fi
    cmp -s -- "$previous/bin/$name" <(printf '%s' "${new_script%.}") || return 1
  done
)

publish_upgrade() (
  local product=$1 commands=$2 selected=$3 asset=$4 previous alias_target slot layout path owner mode scratch=
  local primary="$commands/soulsteads-skillstore" alias="$commands/skillstore"
  local lock="$product/.upgrade.lock"
  local -a rename_flags=(-fh)
  umask 077
  mkdir -m 700 -- "$lock" || die 'Another Skillstore upgrade may be in progress.'
  trap '[[ -z $scratch ]] || rm -rf -- "$scratch"; rmdir -- "$lock"' EXIT
  for path in "$primary" "$alias"; do
    [[ -L $path ]] || die "Existing Skillstore launcher is not an owned installation link: $path"
    owner=$(stat -c '%u' "$path" 2>/dev/null || stat -f '%u' "$path") || die "Could not inspect $path."
    [[ $owner == "$EUID" ]] || die "Existing Skillstore launcher is not owned: $path"
  done
  previous=$(readlink -- "$primary") || die "Could not inspect $primary."
  alias_target=$(readlink -- "$alias") || die "Could not inspect $alias."
  layout=${previous%/bin/soulsteads-skillstore}
  slot=${layout%/*}
  if [[ $slot != "$product" ]]; then
    [[ ${slot%/*} == "$product" && ${slot##*/} =~ ^release\.[A-Za-z0-9]{8}$ ]] ||
      die 'Existing launcher does not point to an owned Skillstore installation.'
    check_private_directory "$slot"
  fi
  [[ $previous == "$layout/bin/soulsteads-skillstore" && ( $layout == "$slot/venv" || $layout == "$slot/native" ) &&
     ( $alias_target == soulsteads-skillstore || $alias_target == "$layout/bin/skillstore" ) ]] ||
    die 'Existing launchers do not have the standard Skillstore layout.'
  for path in "$layout" "$layout/bin" "$previous"; do
    [[ -e $path && -O $path && ! -L $path ]] || die "Unsafe installed Skillstore path: $path"
    mode=$(stat -c '%a' "$path" 2>/dev/null || stat -f '%Lp' "$path") || die "Could not inspect $path."
    [[ $mode =~ ^[0-7]{1,4}$ ]] && (( (8#$mode & 0022) == 0 )) ||
      die "Unsafe installed Skillstore permissions: $path"
  done
  [[ -f $previous && -x $previous ]] || die "Invalid installed Skillstore executable: $previous"
  if implicit_engine_change "$previous" "$selected"; then
    printf '%s\n' engine-mismatch
    return
  fi
  if [[ $layout == "$slot/venv" && $selected == */venv/bin/soulsteads-skillstore &&
        -f $slot/$asset && ! -L $slot/$asset && -x $layout/bin/python &&
        "$layout/bin/python" -ef "${selected%/*}/python" ]] &&
     cmp -s -- "$slot/$asset" "${selected%/venv/bin/soulsteads-skillstore}/$asset" &&
     python_install_matches "$layout" "${selected%/bin/soulsteads-skillstore}"; then
    printf '%s\n' unchanged
    return
  fi
  if [[ $layout == "$slot/native" && $selected == */native/bin/soulsteads-skillstore ]] &&
     cmp -s -- "$previous" "$selected" &&
     cmp -s -- "$layout/bin/skillstore" "${selected%/*}/skillstore"; then
    printf '%s\n' unchanged
    return
  fi
  if mv --version >/dev/null 2>&1; then rename_flags=(-fT); fi
  scratch=$(mktemp -d "$commands/.skillstore-publish.XXXXXXXX") || die 'Could not stage the Skillstore launchers.'
  [[ $(readlink -- "$primary") == "$previous" && $(readlink -- "$alias") == "$alias_target" ]] ||
    die 'Skillstore launchers changed during upgrade.'
  # Switch the legacy alias to the canonical link while both still select the
  # current CLI. The final rename then selects the new release for both.
  if [[ $alias_target != soulsteads-skillstore ]]; then
    ln -s soulsteads-skillstore "$scratch/skillstore" || die 'Could not stage the Skillstore alias.'
    mv "${rename_flags[@]}" -- "$scratch/skillstore" "$alias" || die 'Could not update the Skillstore alias.'
  fi
  ln -s "$selected" "$scratch/soulsteads-skillstore" || die 'Could not stage the selected Skillstore CLI.'
  mv "${rename_flags[@]}" -- "$scratch/soulsteads-skillstore" "$primary" || die 'Could not publish the selected Skillstore CLI.'
  [[ $(readlink -- "$primary") == "$selected" && $(readlink -- "$alias") == soulsteads-skillstore ]] ||
    die 'Could not confirm the selected Skillstore launchers.'
  printf '%s\n' updated
)
unit="$config_home/systemd/user/soulsteads-agent-skillstore.service"
work="$suite/skillstore"
cli="$work/venv/bin/soulsteads-skillstore"
if [[ -n $native_version ]]; then cli="$work/native/bin/soulsteads-skillstore"; fi
registry="$work/registry"
token_file="$work/local-agent.token"
reviewer_token="$work/local-reviewer.token"

# Leave existing installations and explicit CLI selections on their usual path.
if [[ $# == 0 && $platform == Linux && -z $native_version &&
      ! -e $work && ! -L $work && ! -e $unit && ! -L $unit &&
      ! -e $bin/soulsteads-skillstore && ! -L $bin/soulsteads-skillstore &&
      ! -e $bin/skillstore && ! -L $bin/skillstore ]] &&
   command -v systemctl >/dev/null && systemctl --user show-environment >/dev/null 2>&1; then
  if ! systemctl --user cat soulsteads-agent-skillstore.service >/dev/null 2>&1; then
    selected_start=$(choose_linux_start)
    case "$selected_start" in
      service) mode=service; service=true ;;
      foreground) mode=foreground ;;
    esac
  fi
fi

# Check the path before initializing a registry that a retry cannot replace.
# The CLI still opens each directory without following links and creates the
# unit exclusively. This check does not create or remove any directories.
check_unit_destination() {
  local rest=${1#/} parent=/ part next
  [[ $1 != */../* ]] || die "Service unit path must not contain '..': $1"
  while [[ $rest == */* ]]; do
    part=${rest%%/*}
    rest=${rest#*/}
    [[ -n $part && $part != . ]] || continue
    next=${parent%/}/$part
    [[ ! -L $next ]] || die "Service unit path must not traverse a symbolic link: $next"
    [[ -e $next ]] || break
    [[ -d $next && -r $next && -x $next ]] || die "Cannot open service unit directory: $next"
    parent=$next
  done
  [[ -w $parent ]] || die "Cannot write service unit under $parent"
}

if [[ $service == true ]]; then
  check_unit_destination "$unit"
  for path in "$unit" "$registry" "$token_file" "$reviewer_token"; do
    [[ ! -e $path && ! -L $path ]] || die "Refusing to replace existing Skillstore setup: $path."
  done
  if [[ $mode == service ]]; then
    need systemctl
    systemctl --user show-environment >/dev/null 2>&1 ||
      die 'No usable systemd user manager. Run from a Linux login session, or use --prepare-service to install without starting.'
    if systemctl --user cat soulsteads-agent-skillstore.service >/dev/null 2>&1; then
      die 'A user unit is already loaded; refusing to make another.'
    fi
  fi
fi

reuse=false
upgrade=false
if [[ $mode == cli && ( -e $work || -L $work ) ]]; then
  check_private_directory "$work"
  upgrade=true
fi
if [[ $upgrade == false && $mode != demo && ( -n $installed_cli || -e $work || -L $work ) ]]; then
  [[ $service == true && ! -L $work ]] ||
    die "Refusing to reuse $work; existing files were not changed."
  if [[ -e $work ]]; then
    check_private_directory "$work"
  fi
  if [[ -n $installed_cli ]]; then
    [[ $installed_cli == /* ]] || die 'Supply an absolute --installed-cli path.'
    cli=$installed_cli
  elif [[ -L $bin/soulsteads-skillstore ]]; then
    active_cli=$(readlink -- "$bin/soulsteads-skillstore") || die 'Could not read the Skillstore CLI link.'
    active_slot=${active_cli%/venv/bin/soulsteads-skillstore}
    if [[ ${active_slot%/*} == "$work" && ${active_slot##*/} =~ ^release\.[A-Za-z0-9]{8}$ ]]; then
      check_private_directory "$active_slot"
      for path in "$active_slot/venv" "$active_slot/venv/bin"; do
        [[ -d $path && ! -L $path && -O $path ]] || die "Unsafe Skillstore release path: $path"
      done
      [[ -f $active_cli && ! -L $active_cli && -O $active_cli ]] || die 'Invalid installed Skillstore CLI.'
      cli=$active_cli
    fi
  fi
  # Resolve the trusted launcher before validating its version and, for
  # legacy wheel installs, its interpreter and package metadata.
  cli=$(readlink -f -- "$cli") ||
    die 'Could not resolve the installed Skillstore launcher.'
  # An explicit Linux source build can prepare its own service before
  # native release pins are published. Never infer this for an existing
  # installation, a script, or an installer with a selected release.
  native_launcher=false
  if [[ -n $native_version ]]; then
    native_launcher=true
    [[ ${cli##*/} == soulsteads-skillstore && -f $cli && -x $cli &&
       $("$cli" --version) == "skillstore-rust $version" ]] ||
      die 'Use the canonical soulsteads-skillstore launcher from the selected native release.'
  elif [[ -n $installed_cli && ${cli##*/} == soulsteads-skillstore && -f $cli && -x $cli ]] &&
       IFS= LC_ALL=C read -r -N 4 magic < "$cli" && [[ $magic == $'\x7fELF' ]]; then
    native_pattern='^skillstore-rust [0-9]+\.[0-9]+\.[0-9]+(-beta\.[0-9]+)?$'
    if ! reported=$("$cli" --version) || [[ ! $reported =~ $native_pattern ]] ||
       ! "$cli" service install --help >/dev/null; then
      die 'Use a trusted native source build with user service support.'
    fi
    native_launcher=true
  else
    python="${cli%/*}/python"
    [[ ${cli##*/} == soulsteads-skillstore && -f $cli && -x $cli && -x $python ]] ||
      die 'Use the canonical soulsteads-skillstore launcher from a trusted stable install.'
    if ! "$python" -I - "$cli" "$version" <<'CHECK'
import shlex
import sys
from importlib.metadata import distribution
from pathlib import Path

try:
    launcher = Path(sys.argv[1])
    with launcher.open(encoding="utf-8") as handle:
        raw = handle.read(8193)
    if len(raw) > 8192:
        raise ValueError("not a Python console script")
    lines = raw.splitlines()
    if lines[0] == "#!/bin/sh":
        # pip wraps its console script when the interpreter path needs quoting.
        prefix, suffix = chr(39) * 3 + "exec' ", ' "$0" "$@"'
        if not lines[1].startswith(prefix) or not lines[1].endswith(suffix):
            raise ValueError("unrecognized launcher")
        interpreter, = shlex.split(lines[1][len(prefix):-len(suffix)])
    elif lines[0].startswith("#!"):
        interpreter = lines[0][2:]
    else:
        raise ValueError("not a Python console script")
    interpreter = Path(interpreter)
    if (not interpreter.is_absolute()
            or interpreter.parent != launcher.parent
            or not interpreter.samefile(sys.executable)
            or "from skillstore.cli import main" not in lines):
        raise ValueError("unexpected launcher interpreter or entry point")

    installed = distribution("soulsteads-agent-skillstore")
    prefix_dir = launcher.parent.parent.resolve()
    if (sys.version_info < (3, 11)
            or Path(sys.prefix).resolve() != prefix_dir
            or not Path(installed.locate_file("")).resolve().is_relative_to(prefix_dir)
            or installed.version != sys.argv[2]
            or not any(ep.group == "console_scripts" and ep.name == "soulsteads-skillstore"
                       and ep.value == "skillstore.cli:main" for ep in installed.entry_points)):
        raise ValueError("not the expected installed release")
except (OSError, ValueError, ImportError, IndexError):
    sys.exit(1)
CHECK
    then
      die 'The installed launcher must belong to the stable Soulsteads Skillstore v0.3.0 environment.'
    fi
  fi
  reuse=true
elif [[ $mode == source ]]; then
  need git
  need cargo
  need python3
  need shasum
elif [[ -n $native_version ]]; then
  need curl
  need tar
  select_release_hash
else
  need curl
  select_release_hash
  if [[ $mode != demo && $upgrade == false ]]; then
    for path in "$bin/soulsteads-skillstore" "$bin/skillstore"; do
      [[ ! -e $path && ! -L $path ]] || die "Refusing to replace $path."
    done
  fi
  stage=$(mktemp -d "${TMPDIR:-/tmp}/skillstore-release.XXXXXXXX")
  trap 'rm -rf -- "$stage"' EXIT
  version=$requested_version
  resolve_tag
  version=${tag#v}
  fetch "$stage/SHA256SUMS" 65536 30 "$base/releases/download/$tag/SHA256SUMS"
  case "$tag" in
    v0.2.0|v0.3.0)
      asset="soulsteads_agent_skillstore-$version-py3-none-any.whl"
      names=("$asset" "soulsteads_agent_skillstore-$version.tar.gz")
      if [[ $tag == v0.3.0 ]]; then
        names+=("soulsteads-agent-skillstore-$version-linux-amd64.tar.gz"
          "soulsteads-agent-skillstore-$version-linux-arm64.tar.gz"
          "soulsteads-agent-skillstore-$version-macos-arm64.tar.gz"
          "soulsteads-agent-skillstore-$version-macos-x86_64.tar.gz"
          "soulsteads-agent-skillstore_${version}_all.deb" "soulsteads-agent-skillstore.rb")
      fi
      ;;
    *)
      # Numeric native releases after the historical wheel family must match
      # the native collector names. Only an explicitly requested official
      # prerelease can omit unrelated platform payloads; no wheel fallback.
      [[ $version =~ ^([0-9]{1,6})\.([0-9]{1,6})\.([0-9]{1,6})$ ]] || die 'Invalid native stable version.'
      (( 10#${BASH_REMATCH[1]} > 0 || 10#${BASH_REMATCH[2]} > 3 ||
         (10#${BASH_REMATCH[2]} == 3 && 10#${BASH_REMATCH[3]} > 0) )) ||
        die 'No supported native stable release at or before v0.3.0.'
      native_target
      bundle="soulsteads-agent-skillstore-$version-$target"
      asset="$bundle.tar.gz"
      names=("soulsteads-agent-skillstore-$version-linux-amd64.tar.gz"
        "soulsteads-agent-skillstore-$version-linux-arm64.tar.gz"
        "soulsteads-agent-skillstore-$version-macos-arm64.tar.gz"
        "soulsteads-agent-skillstore-$version-macos-x86_64.tar.gz"
        "soulsteads-agent-skillstore_${version}_amd64.deb"
        "soulsteads-agent-skillstore_${version}_arm64.deb"
        "install.sh" "install-prefix.sh" "soulsteads-agent-skillstore.rb")
      native_version=$version
      dynamic_native=true
      ;;
  esac
  expected_count=${#names[@]}
  expected_names=$'\n'
  for name in "${names[@]}"; do expected_names+="$name"$'\n'; done
  # The historical Python family always requires its complete manifest.
  if [[ $dynamic_native != true ]]; then explicit_release_tag=''; fi
  verify_checksum_manifest "$stage/SHA256SUMS"
  expected=$digest
  if [[ $upgrade == true && -L $bin/soulsteads-skillstore ]]; then
    existing=$(readlink -- "$bin/soulsteads-skillstore") || die 'Could not inspect the installed Skillstore launcher.'
    selected_layout=venv
    if [[ -n $native_version ]]; then selected_layout=native; fi
    if implicit_engine_change "$existing" "$work/$selected_layout/bin/soulsteads-skillstore"; then
      die "$engine_change_message"
    fi
  fi
  if [[ -n $native_version ]]; then
    need tar
  else
    need python3
    need uv
    python=$(command -v python3)
    "$python" -c 'import sys; sys.exit(sys.version_info < (3, 11))' ||
      die 'Python 3.11 or newer is required.'
  fi
fi

if [[ $mode == service || $mode == foreground ]]; then
    if [[ -n $native_version || ${native_launcher:-false} == true ]]; then
      # A failed bind check must not leave a new installation behind.
      need ss
      ports=$(ss -Hlt 'sport = :8765') || die 'Could not inspect the service port.'
      [[ -z $ports ]] || die 'Port 8765 is in use. Nothing installed.'
    else
      # Match the stable HTTP server's SO_REUSEADDR and listen check. A
      # stopped server can leave connections in TIME_WAIT on this port.
      "$python" -c 'import socket; socket.create_server(("127.0.0.1", 8765)).close()' 2>/dev/null ||
        die 'Port 8765 is in use or cannot be bound. Nothing installed.'
    fi
fi

if [[ $reuse == true ]]; then
  if [[ ! -d $work ]]; then
    create_private_directory "$suite"
    mkdir -- "$work" || die "Refusing to reuse $work; existing files were not changed."
  fi
else
  if [[ $mode != demo && $upgrade == false ]]; then
    for path in "$bin/soulsteads-skillstore" "$bin/skillstore"; do
      [[ ! -e $path && ! -L $path ]] || die "Refusing to replace $path."
    done
  fi
  if [[ -z ${stage:-} ]]; then
    stage=$(mktemp -d "${TMPDIR:-/tmp}/skillstore-release.XXXXXXXX")
    trap 'rm -rf -- "$stage"' EXIT
  fi
  if [[ $mode == source ]]; then
    (
      # Shared acquisition keeps its work private; the outer work is the
      # permanent product directory and is not claimed until build succeeds.
      work=$stage
      resolve_source
      checkout_source
      [[ -f "$source_dir/rust/Cargo.lock" && ! -L "$source_dir/rust/Cargo.lock" &&
         $(git_safe -C "$source_dir" ls-tree HEAD -- rust/Cargo.lock) == 100644\ blob\ *$'\trust/Cargo.lock' ]] || die 'Missing tracked native source lock.'
      verify_source_checkout
      mkdir -m700 "$stage/built"
      (
        cd "$source_dir"
        ./build.sh --install-dir "$stage/built"
        [[ -z $(git status --porcelain --untracked-files=no) ]] || die 'Source build changed tracked files.'
      )
      candidate="$stage/built/soulsteads-skillstore"
      [[ -f $candidate && ! -L $candidate && -x $candidate && -s $candidate ]] || die 'Source build did not produce the expected native executable.'
      shopt -s nullglob dotglob
      entries=("$stage/built"/*)
      [[ ${#entries[@]} == 1 ]] || die 'Source build produced unexpected install entries.'
      probe_version "$candidate" '' skillstore-rust || die "$version_probe_error"
      "$candidate" --help >/dev/null
      printf 'Source revision: %s (%s)\n' "$revision" "$verified_version"
    )
  elif [[ -n $native_version ]]; then
    bundle="soulsteads-agent-skillstore-$version-$target"
    asset="$bundle.tar.gz"
    if [[ $dynamic_native == true ]]; then
      fetch "$stage/$asset" 268435456 300 "$base/releases/download/v$version/$asset"
    else
      # Preserve the immutable generated-release download and smoke contract.
      curl -q --proto '=https' --proto-redir '=https' --fail --silent --show-error --location \
          --connect-timeout 15 --max-time 90 "$base/releases/download/v$version/$asset" \
          --output "$stage/$asset"
    fi
    actual=$("${hash_command[@]}" < "$stage/$asset")
    [[ ${actual%% *} == "$expected" ]] || die 'Native archive checksum mismatch.'
    tar -xzf "$stage/$asset" -C "$stage"
    candidate="$stage/$bundle/bin/soulsteads-skillstore"
    if [[ $dynamic_native == true ]]; then
      (
        work=$stage
        probe_version "$candidate" "$version" skillstore-rust || die "$version_probe_error"
        probe_version "$stage/$bundle/bin/skillstore" "$version" skillstore-rust || die "$version_probe_error"
      )
      chmod 755 "$candidate" "$stage/$bundle/bin/skillstore"
    else
      [[ $("$candidate" --version) == "skillstore-rust $version" &&
         $("$stage/$bundle/bin/skillstore" --version) == "skillstore-rust $version" ]] ||
        die 'Unexpected native Skillstore version.'
    fi
    "$candidate" --help >/dev/null
  else
    fetch "$stage/$asset" 268435456 90 "$base/releases/download/$tag/$asset"
    actual=$("${hash_command[@]}" < "$stage/$asset")
    [[ ${actual%% *} == "$digest" ]] || die 'Release wheel checksum mismatch; refusing to install.'
    # Resolve and fetch before claiming the permanent path. Keep uv's cache
    # private to this invocation, even when persistent caching is disabled.
    staged_uv() {
      UV_NO_CACHE=0 UV_CACHE_DIR="$stage/uv-cache" uv --no-config --no-python-downloads "$@"
    }
    staged_uv pip install --python "$python" --target "$stage/check" --link-mode copy "$stage/$asset" ||
      die 'Could not prepare stable Skillstore dependencies. Check package index access and constraints, then retry.'
  fi
  if [[ $mode == demo ]]; then
    work=$(mktemp -d "${TMPDIR:-/tmp}/soulsteads-agent-skillstore.XXXXXXXX")
  elif [[ $upgrade == false ]]; then
    create_private_directory "$suite"
    mkdir -- "$work" || die "Refusing to reuse $work; existing files were not changed."
    printf 'Private Skillstore directory: %s\n' "$work"
  fi
  work=$(cd "$work" && pwd -P)
  install_work=$work
  if [[ $upgrade == true ]]; then
    install_work=$(mktemp -d "$work/release.XXXXXXXX")
  fi
  if [[ $mode == source ]]; then
    mkdir -m700 "$work/native" "$work/native/bin"
    cli="$work/native/bin/soulsteads-skillstore"
    install -m755 "$stage/built/soulsteads-skillstore" "$cli"
    ln -s soulsteads-skillstore "$work/native/bin/skillstore"
  elif [[ -n $native_version ]]; then
    cli="$install_work/native/bin/soulsteads-skillstore"
    mv -- "$stage/$bundle" "$install_work/native"
    rm -- "$stage/$asset"
  else
    cli="$install_work/venv/bin/soulsteads-skillstore"
    # Console scripts embed their final interpreter path. Install there from
    # the staged cache, copying files so cleanup cannot invalidate a launcher.
    if ! mv -- "$stage/$asset" "$install_work/$asset" ||
       ! staged_uv --offline venv --python "$python" "$install_work/venv" ||
       ! staged_uv --offline pip install --python "$install_work/venv/bin/python" --link-mode copy "$install_work/$asset"; then
      die "Could not finish the local installation. No launcher was linked. Inspect $install_work and move this new directory aside before retrying."
    fi
    metadata=$(staged_uv --offline pip show --python "$install_work/venv/bin/python" soulsteads-agent-skillstore)
    [[ $(printf '%s\n' "$metadata" | grep '^Name: ') == 'Name: soulsteads-agent-skillstore' &&
       $(printf '%s\n' "$metadata" | grep '^Version: ') == "Version: $version" ]] || die 'Installed wheel identity does not match release.'
    "$cli" --help >/dev/null
    "$install_work/venv/bin/skillstore" --help >/dev/null
  fi
  if [[ $mode == demo ]]; then
    run_demo "$cli" "$work" "$mode"
    return 0
  fi
  create_private_directory "$bin"
  if [[ $upgrade == true ]]; then
    action=$(publish_upgrade "$work" "$bin" "$cli" "$asset") ||
      die 'Could not replace the current launcher. The selected release was staged in a private directory.'
    if [[ $action == unchanged || $action == engine-mismatch ]]; then
      rm -rf -- "$install_work"
    fi
    case "$action" in
      engine-mismatch) die "$engine_change_message" ;;
      updated) printf 'Updated Skillstore to v%s.\n' "$version" ;;
      unchanged) printf 'Skillstore v%s is already installed.\n' "$version" ;;
      *) die 'Unexpected Skillstore upgrade result.' ;;
    esac
    cli=$bin/soulsteads-skillstore
  else
    ln -s "$cli" "$bin/soulsteads-skillstore"
    ln -s "${cli%/*}/skillstore" "$bin/skillstore"
  fi
fi

if [[ $reuse == true ]]; then
  printf 'Reusing installed Skillstore CLI: %s\n' "$cli"
else
  printf 'Skillstore CLI: %s\n' "$bin/soulsteads-skillstore"
  case ":$PATH:" in
    *":$bin:"*) ;;
    *) printf 'To use the CLI by name in this shell: export PATH=%q:$PATH\n' "$bin" ;;
  esac
fi
if [[ $mode == cli || $mode == source ]]; then
  printf 'No registry or service was started. To set up your own registry: https://github.com/soulsteads/soulsteads-agent-skillstore/blob/main/docs/quickstart.md#start-your-own-registry\n'
  printf 'Installed in %s seconds (elapsed).\n' "$SECONDS"
  return 0
fi

url='http://127.0.0.1:8765'
"$cli" init "$registry" --reviewer local-reviewer >/dev/null
"$cli" --store "$registry" --kind agent token local-agent --token-file "$token_file" >/dev/null
"$cli" --store "$registry" --kind human token local-reviewer --token-file "$reviewer_token" >/dev/null
if [[ $mode != foreground ]]; then
  XDG_CONFIG_HOME="$config_home" "$cli" --store "$registry" service install --user >/dev/null
fi
printf 'Registry: %s\n' "$registry"
printf 'Browser catalog and API: %s/\n' "$url"
printf 'Agent token file (submit skills): %s\n' "$token_file"
printf 'Reviewer token file (approve skills): %s\n' "$reviewer_token"
if [[ $mode == service ]]; then
  systemctl --user daemon-reload
  systemctl --user enable --now soulsteads-agent-skillstore.service
  ready=false
  for ((i=0; i<20; i++)); do
    if systemctl --user is-active --quiet soulsteads-agent-skillstore.service &&
       SKILLSTORE_TOKEN="$(cat "$reviewer_token")" "$cli" --store "$url" search >/dev/null 2>&1; then
      ready=true
      break
    fi
    sleep 0.25
  done
  [[ $ready == true ]] || die 'The service did not answer the authenticated readiness check; inspect systemctl --user status soulsteads-agent-skillstore.service.'
  printf 'Open the catalog and enter the private token from the reviewer token file. The registry is ready for your skills.\n'
elif [[ $mode == foreground ]]; then
  printf 'Open the catalog and enter the private token from the reviewer token file. Press Ctrl+C to stop Skillstore.\n'
  printf 'To start the registry again: %q --store %q serve --host 127.0.0.1 --port 8765 --private-read\n' "$cli" "$registry"
  "$cli" --store "$registry" serve --host 127.0.0.1 --port 8765 --private-read
else
  printf 'Installed without starting. To start: systemctl --user daemon-reload && systemctl --user enable --now soulsteads-agent-skillstore.service\n'
fi
printf 'Installed in %s seconds (elapsed).\n' "$SECONDS"
}

{
  main "$@"
}
