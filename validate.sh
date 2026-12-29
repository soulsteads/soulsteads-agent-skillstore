#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

git diff --check
git diff --cached --check
bash -n validate.sh
bash -n build.sh
bash -n install.sh
(cd vendor && shasum -a 256 -c soulsteads-build.sha256)
(cd rust && cargo metadata --locked --no-deps --format-version 1 >/dev/null)

if [[ $# == 1 && $1 == --quick ]]; then exit 0; fi
if [[ $# != 0 ]]; then echo "Usage: $0 [--quick]" >&2; exit 2; fi

PYTHONPATH="$PWD/src" python3 -B -m pytest -q --import-mode=importlib tests
(cd rust && cargo test --locked)
