#!/usr/bin/env python3
"""Combine the exact hosted artifacts, reject unexpected names, and seal them."""
import hashlib
from pathlib import Path
import re
import shutil
import subprocess
import sys

channel, tag, staging, output = sys.argv[1:]
staging, output = Path(staging), Path(output)
platforms = ("linux-amd64", "linux-arm64", "macos-arm64", "macos-x86_64")
if channel == "stable":
    assert re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag)
    version = tag[1:]
    name = "soulsteads-agent-skillstore"
    tarballs = {
        f"soulsteads_agent_skillstore-{version}.tar.gz",
        f"soulsteads_agent_skillstore-{version}-py3-none-any.whl",
        f"{name}_{version}_all.deb",
    }
else:
    if channel == "native":
        # PR rehearsal may use the current beta. Only final versions can attach.
        assert re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+(?:-beta\.[0-9]+)?", tag)
        version = tag[1:]
        name = "soulsteads-agent-skillstore"
    else:
        assert channel == "rust" and re.fullmatch(r"rust-v[0-9]+\.[0-9]+\.[0-9]+(?:-beta\.[0-9]+)?", tag)
        version = tag.removeprefix("rust-v")
        name = "soulsteads-agent-skillstore-rust"
    deb_filename_version = version.replace("-", ".", 1)
    tarballs = {f"{name}_{deb_filename_version}_{arch}.deb" for arch in ("amd64", "arm64")}
expected = tarballs | {f"{name}-{version}-{platform}.tar.gz" for platform in platforms}
files = [entry for entry in staging.glob("*/*") if entry.is_file()]
# Some local Debian builders emit a sidecar. The release has one manifest.
files = [entry for entry in files if not entry.name.endswith(".sha256")]
assert len(files) == len(expected) and {entry.name for entry in files} == expected, sorted(entry.name for entry in files)
output.mkdir()
for entry in files:
    assert not entry.is_symlink()
    shutil.copyfile(entry, output / entry.name)

def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()

def manifest():
    members = sorted(path for path in output.iterdir() if path.name != "SHA256SUMS")
    (output / "SHA256SUMS").write_text("".join(f"{checksum(path)}  {path.name}\n" for path in members))

if channel == "native":
    # Pin the exact four hosted archives in standalone installers. Never query
    # latest or silently change the payload when a download or validation fails.
    repo = Path(__file__).resolve().parents[1]
    for source, target in (("install.sh", "install.sh"), ("scripts/install-release.sh", "install-prefix.sh")):
        installer = (repo / source).read_text()
        pins = {"native_version": version}
        for platform in platforms:
            pins["native_" + platform.replace("-", "_")] = checksum(output / f"{name}-{version}-{platform}.tar.gz")
        for key, value in pins.items():
            installer, count = re.subn(rf"(?m)^{key}='[^']*'$", f"{key}='{value}'", installer)
            if count != 1:
                raise SystemExit(f"missing or duplicate installer pin: {key}")
        (output / target).write_text(installer)
manifest()
subprocess.run([sys.executable, str(Path(__file__).with_name("release-formula.py")), channel, version, str(output)], check=True)
manifest()
