#!/usr/bin/env bash
# GitHub-hosted disposable fixture only: sudo provisions the temporary manifest,
# never runs the application, writes a system unit, or activates any manager.
set -euo pipefail
[[ ${GITHUB_ACTIONS:-} == true && ${RUNNER_ENVIRONMENT:-} == github-hosted && $EUID != 0 ]]
native=${1:?Pass the built native CLI}
repo=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd -P)
scratch=$(mktemp -d "$(cd "$RUNNER_TEMP" && pwd -P)/skillstore-manifest.XXXXXXXX")
root=
cleanup() {
    if [[ -n $root ]]; then
        # root is only the fresh path returned by the hosted-only mktemp above.
        sudo -n rm -rf -- "$root"
    fi
    rm -rf -- "$scratch"
}
trap cleanup EXIT
case "$(uname -s)" in
    Linux) root=$(sudo -n mktemp -d /var/lib/skillstore-manifest-ci.XXXXXXXX) ;;
    Darwin) root=$(sudo -n mktemp -d /private/var/skillstore-manifest-ci.XXXXXXXX) ;;
    *) exit 2 ;;
esac
# Linux models the fresh shared Soulsteads system ancestor: search-only
# to this non-root runner. macOS retains the existing readable ancestor lane.
if [[ $(uname -s) == Linux ]]; then
    sudo -n chmod 0711 "$root"
else
    sudo -n chmod 0755 "$root"
fi
group=$(id -g)
product="$root/skillstore"
sudo -n install -d -o 0 -g "$group" -m 0750 "$product" "$root/blocked" "$root/writable-dir"
mkdir -m 700 "$scratch/registry"
python - "$scratch" <<'PYTHON'
import json
import pathlib
import sys

scratch = pathlib.Path(sys.argv[1])
(scratch / "valid.json").write_text(json.dumps({"version": 1, "registry": str(scratch / "registry")}))
(scratch / "malformed.json").write_text('{"version":2,"registry":"/invalid"}')
PYTHON
for name in valid malformed; do
    sudo -n install -o 0 -g "$group" -m 0640 "$scratch/$name.json" "$product/$name.json"
done
sudo -n install -m 0666 "$scratch/valid.json" "$product/writable.json"
sudo -n install -m 0644 "$scratch/valid.json" "$product/unowned.json"
sudo -n chown "$(id -u)" "$product/unowned.json"
sudo -n install -o 0 -g "$group" -m 0640 "$scratch/valid.json" "$product/hardlinked.json"
sudo -n ln "$product/hardlinked.json" "$product/hard-alias.json"
sudo -n ln -s "$product/valid.json" "$product/link.json"
sudo -n install -o 0 -g "$group" -m 0640 "$scratch/valid.json" "$root/blocked/valid.json"
sudo -n install -o 0 -g "$group" -m 0640 "$scratch/valid.json" "$root/writable-dir/valid.json"
sudo -n chmod 0700 "$root/blocked"
sudo -n chmod 1770 "$root/writable-dir"
sudo -n ln -s "$product" "$root/directory-link"

# Run both implementations unprivileged against identical on-disk fixtures.
# The installed Python entrypoint is represented by an executable local launcher.
cat > "$scratch/python-skillstore" <<'PYTHON'
#!/usr/bin/env python3
from skillstore.cli import main
raise SystemExit(main())
PYTHON
chmod 700 "$scratch/python-skillstore"
export PYTHONPATH="$repo/src"
unset SKILLSTORE_STORE
python - "$scratch" "$root" "$product" "$native" <<'PYTHON'
import json
import os
from pathlib import Path
import plistlib
import pwd
import shlex
import subprocess
import sys

scratch, shared, root, native = map(Path, sys.argv[1:])
registry = scratch / "registry"
account = pwd.getpwuid(os.getuid()).pw_name
assert os.getuid() != 0
assert shared.stat().st_uid == 0
assert root.stat().st_uid == 0 and root.stat().st_mode & 0o777 == 0o750
if sys.platform.startswith("linux"):
    assert shared.stat().st_mode & 0o777 == 0o711
    try:
        list(shared.iterdir())
    except PermissionError:
        pass
    else:
        raise AssertionError("shared ancestor unexpectedly listable")
manifest = root / "valid.json"
assert manifest.stat().st_uid == 0 and manifest.stat().st_mode & 0o777 == 0o640
original = manifest.read_bytes()
expected = ["--store", str(registry), "serve", "--host", "127.0.0.1", "--port", "8765", "--private-read"]
plans = []
for cli in (scratch / "python-skillstore", native):
    base = [str(cli), "service", "install", "--system", "--run-as", account, "--dry-run"]
    def invoke(args, *, ok):
        result = subprocess.run(args, text=True, capture_output=True, timeout=30)
        assert (result.returncode == 0) == ok, (args, result.stdout, result.stderr)
        return result

    result = invoke(base + ["--listener-config", str(manifest)], ok=True)
    plan = json.loads(result.stdout)
    assert plan["scope"] == "system" and plan["dry_run"] is True and plan["manager_activated"] is False
    if sys.platform == "darwin":
        unit = plistlib.loads(plan["unit"].encode())
        assert unit["UserName"] == account
        assert unit["ProgramArguments"][1:] == expected
        unit["ProgramArguments"][0] = "<launcher>"
    else:
        unit = plan["unit"]
        assert f"User={account}\n" in unit
        assert "NoNewPrivileges=true\n" in unit
        command = next(line.removeprefix("ExecStart=") for line in unit.splitlines() if line.startswith("ExecStart="))
        args = shlex.split(command)
        assert args[1:] == expected
        unit = unit.replace(command, "<launcher> " + " ".join(expected))
    plans.append((plan["path"], unit))
    for bad in ("malformed.json", "writable.json", "unowned.json", "link.json", "hardlinked.json", "missing.json"):
        invoke(base + ["--listener-config", str(root / bad)], ok=False)
    for bad in ("blocked/valid.json", "writable-dir/valid.json", "directory-link/valid.json"):
        invoke(base + ["--listener-config", str(shared / bad)], ok=False)
    try:
        with manifest.open("r+b"):
            raise AssertionError("root-owned manifest unexpectedly writable")
    except PermissionError:
        pass
    invoke([str(cli), "--store", str(registry), *base[1:], "--listener-config", str(manifest)], ok=False)
    override = invoke([str(cli), "--store", str(registry), *base[1:]], ok=True)
    assert json.loads(override.stdout)["unit"] == plan["unit"]
assert plans[0] == plans[1]
assert manifest.read_bytes() == original
assert not list(registry.iterdir())
print("Python/Rust actual root-owned manifest dry-run parity; Linux search-only shared ancestor, macOS readable ancestor; denied nontraversable, writable, link/alias, malformed, non-root, missing and conflicting manifests; empty registry unchanged.")
PYTHON
