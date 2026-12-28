"""Check Debian version naming and cross-platform release collection."""
import hashlib
import io
import os
from pathlib import Path
import platform
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
STABLE = "soulsteads-agent-skillstore"
RUST = f"{STABLE}-rust"
PLATFORMS = ("linux-amd64", "linux-arm64", "macos-arm64", "macos-x86_64")


def macos_archive(path, command, cpu, *, magic=0xFEEDFACF, filetype=2, size=32, mode=0o755):
    header = struct.pack("<8I", magic, cpu, 0, filetype, 0, 0, 0, 0)[:size]
    write_archive(path, command, header, mode)


def write_archive(path, command, header, mode=0o755):
    member = tarfile.TarInfo(f"{path.name.removesuffix('.tar.gz')}/bin/{command}")
    member.mode = mode
    member.size = len(header)
    with tarfile.open(path, "w:gz") as archive:
        archive.addfile(member, io.BytesIO(header))


def elf(cpu):
    # Little-endian ELF64 PIE, like the native Rust release builds.
    return struct.pack("<16sHHI40x", b"\x7fELF\x02\x01\x01", 3, cpu, 1)


def linux_pair(staging, package, version, command, arch, data, *, control_arch=None, deb_data=None):
    archive = staging / f"{package}-{version}-linux-{arch}.tar.gz"
    deb = staging / f"{package}_{version.replace('-', '.', 1)}_{arch}.deb"
    write_archive(archive, command, data)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "DEBIAN").mkdir()
        (root / "DEBIAN").chmod(0o755)
        (root / "DEBIAN/control").write_text(
            f"Package: {package}\nVersion: {version.replace('-', '~', 1)}\nArchitecture: {control_arch or arch}\n"
            "Maintainer: Test <test@example.org>\nDescription: Collector fixture\n"
        )
        binary = root / "usr/lib" / package / "bin" / command
        binary.parent.mkdir(parents=True)
        binary.write_bytes(data if deb_data is None else deb_data)
        binary.chmod(0o755)
        subprocess.run(["dpkg-deb", "--build", root, deb], stdout=subprocess.DEVNULL, check=True, timeout=15)
    return archive, deb


class ReleaseDebianFilenameTests(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory()))

    @unittest.skipUnless(
        platform.system() == "Linux"
        and platform.machine() in {"x86_64", "aarch64", "arm64"}
        and all(shutil.which(tool) for tool in ("cc", "dpkg", "dpkg-deb", "readelf")),
        "requires a supported Linux build host and Debian tools",
    )
    def test_rust_package_has_portable_filename_and_prerelease_control_version(self):
        fixture = self.work / "fixture"
        scripts = fixture / "scripts"
        scripts.mkdir(parents=True)
        shutil.copy2(ROOT / "scripts/package-release.sh", scripts)
        shutil.copy2(ROOT / "scripts/rust-release-notices.py", scripts)
        for name in ("LICENSE", "NOTICE"):
            shutil.copy2(ROOT / name, fixture)
        for directory in ("plugins", "integrations", "rust"):
            (fixture / directory).mkdir()
        (fixture / "rust/Cargo.toml").write_text('[package]\nversion = "0.2.0-beta.1"\n')

        # Supply a tiny ELF executable and an empty dependency graph. The
        # actual release script and dpkg-deb write the package.
        target = fixture / "target"
        (target / "release").mkdir(parents=True)
        binary = target / "release/skillstore-rust"
        subprocess.run(
            ["cc", "-x", "c", "-o", binary, "-"],
            input='#include <stdio.h>\nint main(void) { puts("skillstore-rust 0.2.0-beta.1"); }\n',
            text=True, check=True, timeout=30,
        )
        tools = self.work / "bin"
        tools.mkdir()
        cargo = tools / "cargo"
        cargo.write_text("""#!/bin/sh
case "$1" in
    build) exit 0 ;;
    metadata) echo '{"resolve":{"root":"fixture","nodes":[{"id":"fixture","deps":[]}]},"packages":[]}' ;;
    *) exit 1 ;;
esac
""")
        rustc = tools / "rustc"
        rustc.write_text("#!/bin/sh\nprintf '%s\\n' 'host: linux-fixture'\n")
        for tool in (cargo, rustc):
            tool.chmod(0o700)
        output = self.work / "output"
        subprocess.run(
            ["bash", scripts / "package-release.sh", "rust", output],
            env={**os.environ, "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}",
                 "PYTHON": sys.executable, "CARGO_TARGET_DIR": str(target)},
            check=True, timeout=45,
        )

        arch = "amd64" if platform.machine() == "x86_64" else "arm64"
        deb = output / f"{RUST}_0.2.0.beta.1_{arch}.deb"
        self.assertEqual(list(output.glob("*.deb")), [deb])
        self.assertTrue((output / f"{RUST}-0.2.0-beta.1-linux-{arch}.tar.gz").is_file())
        control = subprocess.check_output(["dpkg-deb", "-f", deb, "Version"], text=True, timeout=15).strip()
        self.assertEqual(control, "0.2.0~beta.1")
        subprocess.run(["dpkg", "--compare-versions", "0.1.9", "lt", control], check=True, timeout=15)
        subprocess.run(["dpkg", "--compare-versions", control, "lt", "0.2.0"], check=True, timeout=15)

    def test_native_draft_rejects_prereleases_and_old_versions_before_network(self):
        for tag in ("v0.2.0-beta.1", "v0.2.0", "v0.3.0", "rust-v0.4.0-beta.1"):
            with self.subTest(tag=tag):
                result = subprocess.run(
                    [sys.executable, ROOT / "scripts/attach-release.py", "native", tag, self.work],
                    env={}, capture_output=True, text=True, timeout=10,
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertRegex(result.stderr, "invalid channel tag|native stable must supersede")

    def test_collector_rejects_invalid_macos_executables_before_writing_pins(self):
        for channel, package, tag, cli in (
            ("rust", RUST, "rust-v1.2.3", "soulsteads-skillstore-rust"),
            ("native", STABLE, "v1.2.3", "soulsteads-skillstore"),
        ):
            staging = self.work / channel / "artifacts"
            staging.mkdir(parents=True)
            for arch in ("amd64", "arm64"):
                (staging / f"{package}-1.2.3-linux-{arch}.tar.gz").touch()
                (staging / f"{package}_1.2.3_{arch}.deb").touch()
            arm = staging / f"{package}-1.2.3-macos-arm64.tar.gz"
            intel = staging / f"{package}-1.2.3-macos-x86_64.tar.gz"
            for index, (target, cpu, options) in enumerate((
                (arm, 0x01000007, {}), (intel, 0x0100000C, {}),
                (arm, 0x0100000C, {"magic": 0x464C457F}),
                (arm, 0x0100000C, {"filetype": 6}),  # MH_DYLIB
                (arm, 0x0100000C, {"size": 16}),
                (arm, 0x0100000C, {"mode": 0o644}),
            )):
                with self.subTest(channel=channel, archive=target.name, options=options):
                    macos_archive(arm, cli, 0x0100000C)
                    macos_archive(intel, cli, 0x01000007)
                    macos_archive(target, cli, cpu, **options)
                    output = self.work / f"{channel}-invalid-{index}"
                    result = subprocess.run(
                        [sys.executable, ROOT / "scripts/collect-release.py", channel, tag, staging.parent, output],
                        capture_output=True, text=True, timeout=15,
                    )
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(target.name, result.stderr)
                    self.assertFalse(output.exists())

    @unittest.skipUnless(shutil.which("dpkg-deb"), "Linux release collection requires dpkg-deb")
    def test_reject_linux_archive_and_debian_mismatches_before_writing_pins(self):
        for channel, package, tag, cli in (
            ("rust", RUST, "rust-v1.2.3", "soulsteads-skillstore-rust"),
            ("native", STABLE, "v1.2.3", "soulsteads-skillstore"),
        ):
            staging = self.work / channel / "artifacts"
            staging.mkdir(parents=True)
            macos_archive(staging / f"{package}-1.2.3-macos-arm64.tar.gz", cli, 0x0100000C)
            macos_archive(staging / f"{package}-1.2.3-macos-x86_64.tar.gz", cli, 0x01000007)
            for arch, cpu, other, other_cpu in (("amd64", 62, "arm64", 183), ("arm64", 183, "amd64", 62)):
                linux_pair(staging, package, "1.2.3", cli, other, elf(other_cpu))
                valid = elf(cpu)
                for case, data, options in (
                    ("wrong-cpu", elf(other_cpu), {}),
                    ("wrong-format", bytes(64), {}),
                    ("truncated", valid[:20], {}),
                    ("not-executable", valid[:16] + b"\x01" + valid[17:], {}),
                    ("wrong-control", valid, {"control_arch": other}),
                    ("different-command", valid, {"deb_data": valid + b"extra"}),
                ):
                    with self.subTest(channel=channel, arch=arch, case=case):
                        archive, deb = linux_pair(staging, package, "1.2.3", cli, arch, data, **options)
                        output = self.work / f"{channel}-{arch}-{case}"
                        result = subprocess.run(
                            [sys.executable, ROOT / "scripts/collect-release.py", channel, tag, staging.parent, output],
                            capture_output=True, text=True, timeout=15,
                        )
                        self.assertNotEqual(result.returncode, 0)
                        self.assertIn((deb if options else archive).name, result.stderr)
                        self.assertFalse(output.exists())

    def test_collector_manifest_uses_portable_debian_names(self):
        channels = (
            ("stable", "v0.3.0", STABLE, "0.3.0", {
                f"{STABLE}_0.3.0_all.deb", "soulsteads_agent_skillstore-0.3.0.tar.gz",
                "soulsteads_agent_skillstore-0.3.0-py3-none-any.whl",
            }),
            ("native", "v1.2.3", STABLE, "1.2.3", {
                f"{STABLE}_1.2.3_amd64.deb", f"{STABLE}_1.2.3_arm64.deb",
            }),
            ("rust", "rust-v0.2.0-beta.1", RUST, "0.2.0-beta.1", {
                f"{RUST}_0.2.0.beta.1_amd64.deb", f"{RUST}_0.2.0.beta.1_arm64.deb",
            }),
        )
        for channel, tag, name, version, extras in channels:
            with self.subTest(channel=channel):
                staging = self.work / channel / "native"
                staging.mkdir(parents=True)
                names = extras | {f"{name}-{version}-{target}.tar.gz" for target in PLATFORMS}
                for filename in names:
                    (staging / filename).write_text(f"Fixture payload for {filename}\n")
                if channel != "stable":
                    if not shutil.which("dpkg-deb"):
                        self.skipTest("Linux release collection requires dpkg-deb")
                    cli = "soulsteads-skillstore-rust" if channel == "rust" else "soulsteads-skillstore"
                    linux_pair(staging, name, version, cli, "amd64", elf(62))
                    linux_pair(staging, name, version, cli, "arm64", elf(183))
                    macos_archive(staging / f"{name}-{version}-macos-arm64.tar.gz", cli, 0x0100000C)
                    macos_archive(staging / f"{name}-{version}-macos-x86_64.tar.gz", cli, 0x01000007)
                output = self.work / f"{channel}-collected"
                command = [sys.executable, ROOT / "scripts/collect-release.py", channel, tag, staging.parent]
                subprocess.run([*command, output], check=True, timeout=15)

                manifest = {filename: digest for digest, filename in (
                    line.split() for line in (output / "SHA256SUMS").read_text().splitlines()
                )}
                generated = {"install.sh", "install-prefix.sh"} if channel == "native" else set()
                self.assertEqual(set(manifest), names | {f"{name}.rb"} | generated)
                if channel == "native":
                    formula = (output / f"{name}.rb").read_text()
                    self.assertNotIn("python@3.12", formula)
                    self.assertIn('libexec/"bin/soulsteads-skillstore"', formula)
                    self.assertEqual((output / "install.sh").read_bytes(),
                                     (output / "install-prefix.sh").read_bytes())
                    for filename in generated:
                        script = (output / filename).read_text()
                        self.assertIn("native_version='1.2.3'", script)
                        for platform in PLATFORMS:
                            pin = "native_" + platform.replace("-", "_")
                            digest = manifest[f"{name}-{version}-{platform}.tar.gz"]
                            self.assertIn(f"{pin}='{digest}'", script)
                            self.assertIn(digest, formula)
                for filename, digest in manifest.items():
                    data = (output / filename).read_bytes()
                    self.assertEqual(hashlib.sha256(data).hexdigest(), digest)
                    if filename in names:
                        self.assertEqual(data, (staging / filename).read_bytes())

                if channel == "rust":
                    deb = staging / f"{RUST}_0.2.0.beta.1_amd64.deb"
                    deb.rename(staging / f"{RUST}_0.2.0~beta.1_amd64.deb")
                    rejected = self.work / "rust-obsolete"
                    result = subprocess.run([*command, rejected], capture_output=True, timeout=15)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertFalse(rejected.exists())


if __name__ == "__main__":
    unittest.main()
