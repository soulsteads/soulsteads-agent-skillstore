#!/usr/bin/env bash
set -euo pipefail
root=$(cd -P -- "$(dirname -- "$0")" && pwd)
(
    cd "$root/vendor"
    printf '%s  %s\n' '4b3dcabaee0ef58d5ce4a9ffea8c30dd4b685110c2cfbe6e6a458d7e176138b1' soulsteads-build.sha256 | shasum -a 256 -c - >/dev/null
    shasum -a 256 -c soulsteads-build.sha256 >/dev/null
)
source "$root/vendor/soulsteads-build/build-common.sh"
source "$root/vendor/soulsteads-build/build-python.sh"
channel=stable
selected=0
common=()
while [ "$#" -gt 0 ]; do
    case "$1" in
        --channel)
            if [ "$selected" = 1 ] || [ "$#" -lt 2 ]; then
                printf '%s\n' 'Specify --channel stable or rust once.' >&2
                exit 2
            fi
            case "$2" in stable|rust) channel=$2 ;; *) exit 2 ;; esac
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
Usage: ./build.sh [--channel stable|rust] [--install-dir PATH]
Default stable: build wheel and source distribution in dist/ (Python 3.11+ and uv).
uv retains its dependency cache; package artifacts are rebuilt on each invocation.
--channel rust builds the separate locked native preview, using Cargo's persistent target/cache.
--install-dir PATH optionally installs the stable soulsteads-skillstore launcher and private
Python environment, or the separate soulsteads-skillstore-rust executable directly in PATH.
No install, registry creation or service action by default. Existing installations are not replaced.
HELP
    exit 0
fi
cd "$root"
case "$channel" in
    stable) platform_build_python_package soulsteads_agent_skillstore soulsteads-skillstore ;;
    rust) PLATFORM_BUILD_INSTALL_NAME=soulsteads-skillstore-rust platform_build_cargo_binary skillstore-rust --manifest-path rust/Cargo.toml ;;
esac
