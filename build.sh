#!/usr/bin/env bash
set -euo pipefail
root=$(cd -P -- "$(dirname -- "$0")" && pwd)
(
    cd "$root/vendor"
    if command -v sha256sum >/dev/null 2>&1; then
        checksum=(sha256sum)
    elif command -v shasum >/dev/null 2>&1; then
        checksum=(shasum -a 256)
    else
        printf '%s\n' 'Build verification requires sha256sum or shasum.' >&2
        exit 1
    fi
    printf '%s  %s\n' '4b3dcabaee0ef58d5ce4a9ffea8c30dd4b685110c2cfbe6e6a458d7e176138b1' soulsteads-build.sha256 | "${checksum[@]}" -c - >/dev/null
    "${checksum[@]}" -c soulsteads-build.sha256 >/dev/null
)
source "$root/vendor/soulsteads-build/build-common.sh"
source "$root/vendor/soulsteads-build/build-python.sh"
channel=native
selected=0
native_desktop=0
explicit_headless=0
common=()
while [ "$#" -gt 0 ]; do
    case "$1" in
        --native-desktop)
            [[ $native_desktop == 0 && $explicit_headless == 0 ]] || { echo 'Choose one --native-desktop or --headless.' >&2; exit 2; }
            native_desktop=1; shift;;
        --headless)
            [[ $native_desktop == 0 && $explicit_headless == 0 ]] || { echo 'Choose one --native-desktop or --headless.' >&2; exit 2; }
            explicit_headless=1; shift;;
        --channel)
            if [ "$selected" = 1 ] || [ "$#" -lt 2 ]; then
                printf '%s\n' 'Specify --channel native, stable or rust once.' >&2
                exit 2
            fi
            case "$2" in native|stable|rust) channel=$2 ;; *) exit 2 ;; esac
            selected=1
            shift 2
            ;;
        --install-dir)
            if [ "$#" -lt 2 ]; then exit 2; fi
            common+=("$1" "$2")
            shift 2
            ;;
        *) common+=("$1"); shift ;;
    esac
done
platform_build_parse ${common[@]+"${common[@]}"}
if [ "$PLATFORM_BUILD_HELP" = 1 ]; then
    cat <<'HELP'
Usage: ./build.sh [--channel native|stable|rust] [--install-dir PATH]
       ./build.sh [--native-desktop | --headless] [--install-dir PATH]
Default native: build the locked Rust executable and optionally install soulsteads-skillstore.
--channel stable builds the Python wheel and source distribution in dist/ (Python 3.11+ and uv).
uv retains its dependency cache; package artifacts are rebuilt on each invocation.
--channel rust builds the separate locked native preview, using Cargo's persistent target/cache.
--install-dir PATH uses the shared Python 3 installation helper for all channels.
--native-desktop explicitly builds the same canonical Linux CLI with GTK/WebKit.
--headless explicitly selects the ordinary native build. These flags apply only to channel native.
The native CLI runs independently after installation. See gui/README.md for the desktop preview.
No install, registry creation or service action by default. Existing installations are not replaced.
HELP
    exit 0
fi
if [[ $native_desktop == 1 || $explicit_headless == 1 ]]; then
    [[ $channel == native ]] || { echo 'Desktop build selection applies to --channel native only.' >&2; exit 2; }
fi
if [[ $native_desktop == 1 ]]; then
    [[ $(uname -s) == Linux ]] || { echo 'Native desktop preview currently requires Linux.' >&2; exit 1; }
    pkg-config --exists 'webkit2gtk-4.1 >= 2.40' gtk+-3.0 libsoup-3.0 ||
      { echo 'Native desktop requires GTK 3, WebKitGTK 4.1 (2.40+) and libsoup 3 development files.' >&2; exit 1; }
    command -v python3 >/dev/null
    export CARGO_TARGET_DIR="${CARGO_TARGET_DIR:-$root/rust/target/native-desktop}"
    case "$CARGO_TARGET_DIR" in /*) ;; *) export CARGO_TARGET_DIR="$(pwd -P)/$CARGO_TARGET_DIR";; esac
    (
      umask 077
      stage=$(mktemp -d)
      trap 'rm -rf -- "$stage"' EXIT
      bash "$root/gui/stage.sh" "$root" "$stage"
      cd "$stage/skillstore"
      PLATFORM_BUILD_INSTALL_NAME=soulsteads-skillstore platform_build_cargo_binary skillstore-rust --features native-desktop --manifest-path rust/Cargo.toml
    )
    exit
fi
cd "$root"
case "$channel" in
    native) PLATFORM_BUILD_INSTALL_NAME=soulsteads-skillstore platform_build_cargo_binary skillstore-rust --manifest-path rust/Cargo.toml ;;
    stable) platform_build_python_package soulsteads_agent_skillstore soulsteads-skillstore ;;
    rust) PLATFORM_BUILD_INSTALL_NAME=soulsteads-skillstore-rust platform_build_cargo_binary skillstore-rust --manifest-path rust/Cargo.toml ;;
esac
