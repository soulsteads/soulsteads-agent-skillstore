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
[[ ! -e "$prefix" && ! -L "$prefix" ]]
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
work=$(mktemp -d)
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
    get SHA256SUMS
    expected=$(awk -v name="$archive" '$2 == name { print $1 }' "$work/SHA256SUMS")
fi
get "$archive"
[[ "$expected" =~ ^[[:xdigit:]]{64}$ ]]
actual=$("${hash_command[@]}" < "$work/$archive")
[[ "${actual%% *}" == "$expected" ]]
tar -xzf "$work/$archive" -C "$work"
if [[ "$channel" == stable ]]; then
    "${PYTHON:-python3.12}" --version >/dev/null
    PYTHON="${PYTHON:-python3.12}" bash "$work/$bundle/install.sh" "$prefix"
else
    # Smoke the verified payload before creating the user's prefix.
    preview="$work/$bundle/bin/soulsteads-skillstore-rust"
    if [[ "$channel" == native ]]; then
        preview="$work/$bundle/bin/soulsteads-skillstore"
        test "$("$work/$bundle/bin/skillstore" --version)" = "skillstore-rust $version"
    fi
    test "$("$preview" --version)" = "skillstore-rust $version"
    "$preview" --help >/dev/null
    mkdir "$prefix"
    # Roll back only the directory this process just created. Do not remove a
    # moved/replaced prefix, or walk through a user-controlled symlink.
    identity=$(ls -di -- "$prefix")
    cleanup_preview() {
        if [[ ! -L "$prefix" && -d "$prefix" && $(ls -di -- "$prefix") == "$identity" ]]; then
            rm -rf -- "$prefix"
        fi
        rm -rf -- "$work"
    }
    trap cleanup_preview EXIT
    cp -R "$work/$bundle/." "$prefix/"
    trap 'rm -rf -- "$work"' EXIT
fi
printf 'Default browser catalog URL after starting a registry: http://127.0.0.1:8765/ (use your configured port if different).\n'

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
without cloning or building. No registry is created and no service is started by default.
Requires curl and network access. The legacy Python release also requires
Python 3.11+ and uv. Release downloads require sha256sum or shasum;
native archives also require tar. Source builds still require shasum for the
pinned build verifier.

  --version vX.Y.Z   Select an exact supported release (CLI only).
                     An incomplete published native prerelease requires jq.
  --source           Build official main with its native headless build.sh (CLI only).
                     See gui/README.md for a separate explicit native desktop source build.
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
unit="$config_home/systemd/user/soulsteads-agent-skillstore.service"
work="$suite/skillstore"
cli="$work/venv/bin/soulsteads-skillstore"
if [[ -n $native_version ]]; then cli="$work/native/bin/soulsteads-skillstore"; fi
registry="$work/registry"
token_file="$work/local-agent.token"
reviewer_token="$work/local-reviewer.token"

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
if [[ $mode != demo && ( -n $installed_cli || -e $work || -L $work ) ]]; then
  [[ $service == true && ! -L $work ]] ||
    die "Refusing to reuse $work; existing files were not changed."
  if [[ -e $work ]]; then
    check_private_directory "$work"
  fi
  if [[ -n $installed_cli ]]; then
    [[ $installed_cli == /* ]] || die 'Supply an absolute --installed-cli path.'
    cli=$installed_cli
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
  if [[ $mode != demo ]]; then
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

if [[ $mode == service ]]; then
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
  if [[ $mode != demo ]]; then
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
  else
    create_private_directory "$suite"
    mkdir -- "$work" || die "Refusing to reuse $work; existing files were not changed."
    printf 'Private Skillstore directory: %s\n' "$work"
  fi
  work=$(cd "$work" && pwd -P)
  if [[ $mode == source ]]; then
    mkdir -m700 "$work/native" "$work/native/bin"
    cli="$work/native/bin/soulsteads-skillstore"
    install -m755 "$stage/built/soulsteads-skillstore" "$cli"
    ln -s soulsteads-skillstore "$work/native/bin/skillstore"
  elif [[ -n $native_version ]]; then
    cli="$work/native/bin/soulsteads-skillstore"
    mv -- "$stage/$bundle" "$work/native"
    rm -- "$stage/$asset"
  else
    cli="$work/venv/bin/soulsteads-skillstore"
    # Console scripts embed their final interpreter path. Install there from
    # the staged cache, copying files so cleanup cannot invalidate a launcher.
    if ! mv -- "$stage/$asset" "$work/$asset" ||
       ! staged_uv --offline venv --python "$python" "$work/venv" ||
       ! staged_uv --offline pip install --python "$work/venv/bin/python" --link-mode copy "$work/$asset"; then
      die "Could not finish the local installation. No launcher was linked. Inspect $work and move this new directory aside before retrying."
    fi
    metadata=$(staged_uv --offline pip show --python "$work/venv/bin/python" soulsteads-agent-skillstore)
    [[ $(printf '%s\n' "$metadata" | grep '^Name: ') == 'Name: soulsteads-agent-skillstore' &&
       $(printf '%s\n' "$metadata" | grep '^Version: ') == "Version: $version" ]] || die 'Installed wheel identity does not match release.'
    "$cli" --help >/dev/null
    "$work/venv/bin/skillstore" --help >/dev/null
  fi
  if [[ $mode == demo ]]; then
    run_demo "$cli" "$work" "$mode"
    return 0
  fi
  create_private_directory "$bin"
  ln -s "$cli" "$bin/soulsteads-skillstore"
  ln -s "${cli%/*}/skillstore" "$bin/skillstore"
fi

# Guidance only: this never opens a window or starts a listener.
print_native_app_next() {
  local launcher=$1 help desktop_mode
  [[ $platform == Linux &&
     ( -n $native_version || $mode == source || ${native_launcher:-false} == true ) ]] || return 0
  help=$("$launcher" --help 2>/dev/null) || return 0
  desktop_mode=$(grep '^Desktop mode:' <<< "$help" || :)
  if [[ $desktop_mode == 'Desktop mode: integrated' ]]; then
    printf 'Open the native Linux window after starting the registry:\n'
    printf '  %q app\n' "$launcher"
  elif [[ $desktop_mode == 'Desktop mode: headless' ]]; then
    printf 'Browser catalog guidance for this headless native CLI (uses the saved or installed port):\n'
    printf '  %q app\n' "$launcher"
  elif [[ -z $desktop_mode ]] &&
       grep -Fxq 'Operations: app, service, migrate-state, git-sources, submit-git, git-status, backup-hermes, restore-hermes, tracking.' <<< "$help" &&
       [[ $("$launcher" --version 2>/dev/null) == 'skillstore-rust 0.4.0' ]]; then
    # Verified historical published Rust CLI: separate helper, not combined.
    printf 'Optional Linux native window (after registry setup and desktop helper installation):\n'
    printf '  %q app\n' "$launcher"
  else
    return 0
  fi
  printf 'Desktop prerequisites: https://github.com/soulsteads/soulsteads-agent-skillstore/blob/main/docs/usage.md#open-the-linux-desktop-app\n'
}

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
  printf 'Default browser catalog URL after starting a registry: http://127.0.0.1:8765/ (use your configured port if different).\n'
  print_native_app_next "$bin/soulsteads-skillstore"
  printf 'Installed in %s seconds (elapsed).\n' "$SECONDS"
  return 0
fi

url='http://127.0.0.1:8765'
"$cli" init "$registry" --reviewer local-reviewer >/dev/null
"$cli" --store "$registry" --kind agent token local-agent --token-file "$token_file" >/dev/null
"$cli" --store "$registry" --kind human token local-reviewer --token-file "$reviewer_token" >/dev/null
XDG_CONFIG_HOME="$config_home" "$cli" --store "$registry" service install --user >/dev/null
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
else
  printf 'Installed without starting. To start: systemctl --user daemon-reload && systemctl --user enable --now soulsteads-agent-skillstore.service\n'
fi
if [[ $reuse == true ]]; then
  print_native_app_next "$cli"
else
  print_native_app_next "$bin/soulsteads-skillstore"
fi
printf 'Installed in %s seconds (elapsed).\n' "$SECONDS"
}

{
  main "$@"
}
