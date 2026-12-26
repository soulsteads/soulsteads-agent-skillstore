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
        sudo -n rm -f -- "$root/valid.json" "$root/malformed.json" "$root/writable.json" "$root/unowned.json" "$root/link.json"
        sudo -n rmdir -- "$root"
    fi
    rm -rf -- "$scratch"
}
trap cleanup EXIT
case "$(uname -s)" in
    Linux) root=$(sudo -n mktemp -d /var/lib/skillstore-manifest-ci.XXXXXXXX) ;;
    Darwin) root=$(sudo -n mktemp -d /private/var/skillstore-manifest-ci.XXXXXXXX) ;;
    *) exit 2 ;;
esac
sudo -n chmod 755 "$root"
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
    sudo -n install -m 644 "$scratch/$name.json" "$root/$name.json"
done
sudo -n install -m 666 "$scratch/valid.json" "$root/writable.json"
sudo -n install -m 644 "$scratch/valid.json" "$root/unowned.json"
sudo -n chown "$(id -u)" "$root/unowned.json"
sudo -n ln -s "$root/valid.json" "$root/link.json"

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
python - "$scratch" "$root" "$native" <<'PYTHON'
import json
import os
from pathlib import Path
import plistlib
import pwd
import shlex
import subprocess
import sys

scratch, root, native = map(Path, sys.argv[1:])
registry = scratch / "registry"
account = pwd.getpwuid(os.getuid()).pw_name
assert os.getuid() != 0
assert root.stat().st_uid == 0 and root.stat().st_mode & 0o022 == 0
manifest = root / "valid.json"
assert manifest.stat().st_uid == 0 and manifest.stat().st_mode & 0o022 == 0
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
    for bad in ("malformed.json", "writable.json", "unowned.json", "link.json", "missing.json"):
        invoke(base + ["--listener-config", str(root / bad)], ok=False)
    invoke([str(cli), "--store", str(registry), *base[1:], "--listener-config", str(manifest)], ok=False)
    override = invoke([str(cli), "--store", str(registry), *base[1:]], ok=True)
    assert json.loads(override.stdout)["unit"] == plan["unit"]
assert plans[0] == plans[1]
assert manifest.read_bytes() == original
assert not list(registry.iterdir())
print("Python/Rust actual root-owned manifest dry-run parity; denied malformed, writable, non-root, link, missing and conflicting manifests; empty registry unchanged.")
PYTHON
