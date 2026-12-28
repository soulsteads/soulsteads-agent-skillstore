#!/usr/bin/env python3
"""Combine the exact hosted artifacts, reject unexpected names, and seal them."""
import hashlib
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile


def open_executable(archive, path, executable):
    members = [member for member in archive if member.name == executable]
    if len(members) != 1 or not members[0].isfile() or not members[0].mode & 0o100:
        raise SystemExit(f"{path.name}: expected one executable file at {executable}")
    return archive.extractfile(members[0])


def check_macos_executable(path, command, expected_cpu):
    # Our two macOS builds each ship a thin, little-endian mach_header_64.
    # A version check alone can succeed under Rosetta on an ARM runner.
    executable = f"{path.name.removesuffix('.tar.gz')}/bin/{command}"
    with tarfile.open(path, "r:gz") as archive:
        with open_executable(archive, path, executable) as binary:
            header = binary.read(32)
    if len(header) != 32:
        raise SystemExit(f"{path.name}: incomplete Mach-O header")
    magic, cpu, _, filetype = struct.unpack_from("<4I", header)
    if magic != 0xFEEDFACF or cpu != expected_cpu or filetype != 2:  # MH_MAGIC_64, MH_EXECUTE
        raise SystemExit(f"{path.name}: expected a matching 64-bit Mach-O executable")


def check_linux_pair(path, deb, package, command, arch, expected_cpu):
    executable = f"{path.name.removesuffix('.tar.gz')}/bin/{command}"
    with tarfile.open(path, "r:gz") as archive, open_executable(archive, path, executable) as binary:
        header = binary.read(64)
        if len(header) != 64 or not header.startswith(b"\x7fELF\x02\x01\x01"):
            raise SystemExit(f"{path.name}: expected a little-endian ELF64 header")
        filetype, cpu, version = struct.unpack_from("<HHI", header, 16)
        # Rust ships position-independent executables (ET_DYN) as well as ET_EXEC.
        if filetype not in (2, 3) or cpu != expected_cpu or version != 1:
            raise SystemExit(f"{path.name}: expected a matching {arch} ELF executable")
        binary.seek(0)
        expected = hashlib.file_digest(binary, "sha256").digest()

    if subprocess.check_output(["dpkg-deb", "-f", deb, "Architecture"], text=True).strip() != arch:
        raise SystemExit(f"{deb.name}: expected Debian architecture {arch}")
    # Inspect the package data without installing or executing anything.
    with tempfile.TemporaryFile() as data:
        subprocess.run(["dpkg-deb", "--fsys-tarfile", deb], stdout=data, check=True)
        data.seek(0)
        with tarfile.open(fileobj=data) as archive:
            with open_executable(archive, deb, f"./usr/lib/{package}/bin/{command}") as binary:
                if hashlib.file_digest(binary, "sha256").digest() != expected:
                    raise SystemExit(f"{deb.name}: executable differs from {path.name}")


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
for entry in files:
    assert not entry.is_symlink()
if channel in ("native", "rust"):
    command = "soulsteads-skillstore" if channel == "native" else "soulsteads-skillstore-rust"
    by_name = {entry.name: entry for entry in files}
    for arch, cpu in (("arm64", 0x0100000C), ("x86_64", 0x01000007)):
        check_macos_executable(by_name[f"{name}-{version}-macos-{arch}.tar.gz"], command, cpu)
    for arch, cpu in (("amd64", 62), ("arm64", 183)):  # EM_X86_64, EM_AARCH64
        archive = by_name[f"{name}-{version}-linux-{arch}.tar.gz"]
        deb = by_name[f"{name}_{deb_filename_version}_{arch}.deb"]
        check_linux_pair(archive, deb, name, command, arch, cpu)
output.mkdir()
for entry in files:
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
    installer = (repo / "install.sh").read_text()
    pins = {"native_version": version}
    for platform in platforms:
        pins["native_" + platform.replace("-", "_")] = checksum(output / f"{name}-{version}-{platform}.tar.gz")
    for key, value in pins.items():
        installer, count = re.subn(rf"(?m)^{key}='[^']*'$", f"{key}='{value}'", installer)
        if count != 1:
            raise SystemExit(f"missing or duplicate installer pin: {key}")
    # Preserve the artifact inventory, with byte-identical compatibility
    # names derived from the one reviewed root installer.
    for target in ("install.sh", "install-prefix.sh"):
        (output / target).write_text(installer)
manifest()
subprocess.run([sys.executable, str(Path(__file__).with_name("release-formula.py")), channel, version, str(output)], check=True)
manifest()
