"""Controlled platform and root installer boundary checks without release network access."""
import base64
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest
import zipfile

INSTALLER = Path(__file__).parents[1] / "install.sh"
BUNDLE = "soulsteads-agent-skillstore-rust-0.2.0-beta.1-linux-amd64"


class InstallerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.shims = self.root / "bin"
        self.shims.mkdir()
        self.prefix = self.root / "install"
        self.env = dict(os.environ, PATH=f"{self.shims}:/usr/bin:/bin", TMPDIR=tmp.name, FIXTURE=tmp.name)
        self.script(self.shims / "uname", '[[ "$1" == -s ]] && echo "${FIXTURE_OS:-Linux}" || echo "${FIXTURE_ARCH:-x86_64}"')
        self.script(self.shims / "getconf", 'printf "%s\\n" "${FIXTURE_GLIBC?}"; exit "${FIXTURE_GLIBC_STATUS:-0}"')
        self.script(self.shims / "curl", """
touch "$FIXTURE/fetched"
while [[ "$1" != https://* ]]; do shift; done
printf "%s\n" "$1" >> "$FIXTURE/downloads"
asset=${1##*/}
test "$2" = -o
cp "$FIXTURE/$asset" "$3"
""")
        self.archive('echo "skillstore-rust 0.2.0-beta.1"')

    @staticmethod
    def script(path, text):
        path.write_text("#!/bin/bash\nset -eu\n" + text + "\n")
        path.chmod(0o700)

    def archive(self, action, bundle_name=BUNDLE):
        executable = self.root / bundle_name / "bin" / "soulsteads-skillstore-rust"
        executable.parent.mkdir(parents=True, exist_ok=True)
        self.script(executable, action)
        archive = self.root / (bundle_name + ".tar.gz")
        with tarfile.open(archive, "w:gz") as bundle:
            bundle.add(self.root / bundle_name, arcname=bundle_name)
        (self.root / "SHA256SUMS").write_text(f"{hashlib.sha256(archive.read_bytes()).hexdigest()}  {archive.name}\n")

    def install(self, glibc, status="0", *, os_name="Linux", arch="x86_64", channel="rust", stream=None):
        command = ["/bin/bash", INSTALLER, "--channel", channel, "--prefix", self.prefix]
        if stream is not None:
            command = ["/bin/bash", "-s", "--", "--channel", channel, "--prefix", self.prefix]
        return subprocess.run(command, check=False, input=stream,
                              env=dict(self.env, FIXTURE_GLIBC=glibc, FIXTURE_GLIBC_STATUS=status,
                                       FIXTURE_OS=os_name, FIXTURE_ARCH=arch), capture_output=True)

    def native_prefix_source(self, digest):
        source = INSTALLER.read_bytes().replace(b"native_version=''", b"native_version='0.4.0'")
        return source.replace(b"native_macos_x86_64=''", f"native_macos_x86_64='{digest}'".encode())

    def test_pinned_native_prefix_checksum_failure_is_explicit(self):
        # Inert bytes only: the tar shim records whether verification stops
        # before extraction, and cannot unpack or execute anything.
        asset = self.root / "soulsteads-agent-skillstore-0.4.0-macos-x86_64.tar.gz"
        digest = hashlib.sha256(b"expected synthetic bytes").hexdigest()
        asset.write_bytes(b"different synthetic bytes")
        source = self.native_prefix_source(digest)
        self.script(self.shims / "tar", 'touch "$FIXTURE/unexpected-extraction"; exit 97')
        conditional = source.replace(b'{\n  main "$@"\n}\n',
                                     b'if main "$@"; then exit 0; else exit $?; fi\n')
        self.assertNotEqual(conditional, source)
        for invocation in (source, conditional):
            with self.subTest(conditional=invocation != source):
                result = self.install("", "127", os_name="Darwin", channel="stable", stream=invocation)
                self.assertNotEqual(result.returncode, 0, result.stderr)
                self.assertFalse((self.root / "unexpected-extraction").exists())
                self.assertFalse(self.prefix.exists())
                self.assertIn(b"Release archive checksum mismatch", result.stderr)

    def test_pinned_native_prefix_pre_extraction_failures(self):
        asset = self.root / "soulsteads-agent-skillstore-0.4.0-macos-x86_64.tar.gz"
        digest = hashlib.sha256(b"inert fixture").hexdigest()
        self.script(self.shims / "tar", 'touch "$FIXTURE/unexpected-extraction"; exit 97')
        # Missing archive must not advance to verification or extraction.
        result = self.install("", "127", os_name="Darwin", channel="stable",
                              stream=self.native_prefix_source(digest))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"Could not download release archive", result.stderr)
        asset.write_bytes(b"inert fixture")
        result = self.install("", "127", os_name="Darwin", channel="stable",
                              stream=self.native_prefix_source("bad-pin"))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"Missing or invalid release archive checksum", result.stderr)
        # Explicitly exercise both supported hash tools' shared error handling.
        for tool in ("sha256sum", "shasum"):
            self.script(self.shims / tool, "exit 97")
        result = self.install("", "127", os_name="Darwin", channel="stable",
                              stream=self.native_prefix_source(digest))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"Could not hash release archive", result.stderr)
        self.assertFalse((self.root / "unexpected-extraction").exists())
        self.assertFalse(self.prefix.exists())
        for tool in ("sha256sum", "shasum"):
            (self.shims / tool).unlink()
        result = self.install("", "127", os_name="Darwin", channel="stable",
                              stream=self.native_prefix_source(digest))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"Could not extract verified release archive", result.stderr)
        self.assertTrue((self.root / "unexpected-extraction").exists())
        self.assertFalse(self.prefix.exists())

    def test_pinned_native_prefix_verified_archive_and_conflict(self):
        bundle = "soulsteads-agent-skillstore-0.4.0-macos-x86_64"
        bin_dir = self.root / bundle / "bin"
        bin_dir.mkdir(parents=True)
        for name in ("skillstore", "soulsteads-skillstore"):
            self.script(bin_dir / name, 'echo "skillstore-rust 0.4.0"')
        asset = self.root / (bundle + ".tar.gz")
        with tarfile.open(asset, "w:gz") as archive:
            archive.add(bin_dir.parent, arcname=bundle)
        source = self.native_prefix_source(hashlib.sha256(asset.read_bytes()).hexdigest())
        result = self.install("", "127", os_name="Darwin", channel="stable", stream=source)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.prefix / "bin/skillstore").read_bytes(), (bin_dir / "skillstore").read_bytes())
        witness = self.prefix / "existing"
        witness.write_text("preserve")
        result = self.install("", "127", os_name="Darwin", channel="stable", stream=source)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"Installation prefix already exists", result.stderr)
        self.assertEqual(witness.read_text(), "preserve")

    def test_four_platform_archives_and_explicit_preview_alias(self):
        for os_name, arch, target in (
            ("Linux", "x86_64", "linux-amd64"), ("Linux", "aarch64", "linux-arm64"),
            ("Linux", "arm64", "linux-arm64"), ("Darwin", "arm64", "macos-arm64"),
            ("Darwin", "x86_64", "macos-x86_64"),
        ):
            with self.subTest(os_name=os_name, arch=arch):
                self.prefix = self.root / f"install-{os_name}-{arch}"
                bundle = f"soulsteads-agent-skillstore-rust-0.2.0-beta.1-{target}"
                self.archive('echo "skillstore-rust 0.2.0-beta.1"', bundle)
                result = self.install("glibc 2.39", "127" if os_name == "Darwin" else "0",
                                      os_name=os_name, arch=arch, stream=INSTALLER.read_bytes())
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue((self.prefix / "bin/soulsteads-skillstore-rust").is_file())
                self.assertFalse((self.prefix / "bin/soulsteads-skillstore").exists())
                self.assertEqual((self.root / "downloads").read_text().splitlines()[-1],
                                 f"https://github.com/soulsteads/soulsteads-agent-skillstore/releases/download/rust-v0.2.0-beta.1/{bundle}.tar.gz")

    def test_unpinned_native_and_partial_stream_refuse_before_fetch(self):
        self.assertNotEqual(self.install("glibc 2.39", channel="native").returncode, 0)
        self.assertFalse((self.root / "fetched").exists())
        self.assertFalse(self.prefix.exists())
        truncated = INSTALLER.read_bytes().split(b"install_prefix() (", 1)[0] + b"install_prefix() (\n"
        self.assertNotEqual(self.install("glibc 2.39", stream=truncated).returncode, 0)
        self.assertFalse((self.root / "fetched").exists())
        self.assertFalse(self.prefix.exists())

    def test_old_unsupported_and_absent_glibc_stop_before_fetch(self):
        for glibc, status in (("glibc 2.35", "0"), ("musl 1.2.5", "0"), ("glibc 2.39", "1"), ("", "127")):
            with self.subTest(glibc=glibc, status=status):
                self.assertEqual(self.install(glibc, status).returncode, 2)
                self.assertFalse((self.root / "fetched").exists())
                self.assertFalse(self.prefix.exists())

    def test_bad_smoke_leaves_prefix_available_for_retry(self):
        self.archive("exit 1")
        self.assertNotEqual(self.install("glibc 2.39").returncode, 0)
        self.assertFalse(self.prefix.exists())
        self.archive('echo "skillstore-rust 0.2.0-beta.1"')
        self.assertEqual(self.install("glibc 2.39").returncode, 0)
        self.assertTrue((self.prefix / "bin" / "soulsteads-skillstore-rust").is_file())

    def test_failed_copy_removes_new_prefix_and_retry_preserves_existing(self):
        self.script(self.shims / "cp", 'if [[ "$1" == -R ]]; then touch "$3/partial"; exit 1; fi; exec /usr/bin/cp "$@"')
        self.assertNotEqual(self.install("glibc 2.39").returncode, 0)
        self.assertFalse(self.prefix.exists())
        (self.shims / "cp").unlink()
        self.assertEqual(self.install("glibc 2.39").returncode, 0)
        existing = self.prefix / "user-data"
        existing.write_text("untouched")
        self.assertNotEqual(self.install("glibc 2.39").returncode, 0)
        self.assertEqual(existing.read_text(), "untouched")


class DynamicNativeTests(unittest.TestCase):
    """Future native stable manifest shape; no unpublished release claim."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.shims = self.root / "bin"
        self.shims.mkdir()
        self.home = self.root / "home"
        self.home.mkdir(mode=0o700)
        self.env = dict(os.environ, HOME=str(self.home),
                        XDG_CONFIG_HOME=str(self.home / ".config"),
                        TMPDIR=tmp.name, FIXTURE=tmp.name,
                        PATH=f"{self.shims}:/usr/bin:/bin")
        self.tag = "v0.4.0"
        InstallerTests.script(self.shims / "uname",
                              '[[ "$1" == -s ]] && echo "$FIXTURE_OS" || echo "$FIXTURE_ARCH"')
        InstallerTests.script(self.shims / "getconf", 'echo "glibc 2.39"')
        # No Python or uv is required for the native stable binary.
        for exe in ("python3", "uv"):
            InstallerTests.script(self.shims / exe, 'touch "$FIXTURE/unexpected-python"; exit 1')
        InstallerTests.script(self.shims / "curl", r"""
head=0
output=
url=
while [[ $# -gt 0 ]]; do
  case "$1" in
    --head) head=1 ;;
    --output) shift; output=$1 ;;
    https://*) url=$1 ;;
  esac
  shift
done
base=https://github.com/soulsteads/soulsteads-agent-skillstore
printf '%s\n' "$url" >> "$FIXTURE/downloads"
if [[ $head == 1 ]]; then
  [[ $url == "$base/releases/latest" || $url == "$base/releases/tag/$FIXTURE_TAG" ]]
  printf '200\t%s/releases/tag/%s' "$base" "$FIXTURE_TAG"
elif [[ $url == "https://api.github.com/repos/soulsteads/soulsteads-agent-skillstore/releases/tags/$FIXTURE_TAG" ]]; then
  [[ -n $output ]]
  cp "$FIXTURE/release.json" "$output"
  printf '200\t%s' "$url"
else
  [[ $url == "$base/releases/download/$FIXTURE_TAG/"* && -n $output ]]
  cp "$FIXTURE/${url##*/}" "$output"
  printf '200\t%s' "$url"
fi
""")
        self.targets = ("linux-amd64", "linux-arm64", "macos-arm64", "macos-x86_64")
        self.names = [
            f"soulsteads-agent-skillstore-0.4.0-{target}.tar.gz"
            for target in self.targets
        ] + [
            "soulsteads-agent-skillstore_0.4.0_amd64.deb",
            "soulsteads-agent-skillstore_0.4.0_arm64.deb",
            "install.sh", "install-prefix.sh", "soulsteads-agent-skillstore.rb",
        ]

    def prepare(self, target, version="0.4.0"):
        asset = f"soulsteads-agent-skillstore-0.4.0-{target}.tar.gz"
        bundle = self.root / asset.removesuffix(".tar.gz")
        (bundle / "bin").mkdir(parents=True, exist_ok=True)
        for name in ("soulsteads-skillstore", "skillstore"):
            InstallerTests.script(bundle / "bin" / name, f'echo "skillstore-rust {version}"')
        with tarfile.open(self.root / asset, "w:gz") as archive:
            archive.add(bundle, arcname=bundle.name)
        digest = hashlib.sha256((self.root / asset).read_bytes()).hexdigest()
        manifest = "".join(f"{digest if name == asset else '0' * 64}  {name}\n"
                           for name in self.names)
        (self.root / "SHA256SUMS").write_text(manifest)

    def run_install(self, os_name="Linux", arch="x86_64", args=()):
        return subprocess.run(
            ["/bin/bash", "-s", "--", *args], input=INSTALLER.read_bytes(),
            env=dict(self.env, FIXTURE_OS=os_name, FIXTURE_ARCH=arch, FIXTURE_TAG=self.tag),
            capture_output=True, check=False,
        )

    def prepare_python(self, version="0.3.0"):
        """A local, dependency-free wheel exercising real uv and installer logic."""
        self.tag = "v" + version
        asset = f"soulsteads_agent_skillstore-{version}-py3-none-any.whl"
        dist = f"soulsteads_agent_skillstore-{version}.dist-info"
        files = {
            "skillstore/__init__.py": b"",
            "skillstore/cli.py": b"def main():\n    print('Skillstore test fixture')\n",
            f"{dist}/METADATA": (
                f"Metadata-Version: 2.1\nName: soulsteads-agent-skillstore\nVersion: {version}\n"
            ).encode(),
            f"{dist}/WHEEL": b"Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
            f"{dist}/entry_points.txt": b"[console_scripts]\nsoulsteads-skillstore = skillstore.cli:main\nskillstore = skillstore.cli:main\n",
        }
        record = "".join(f"{name},sha256={base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip('=')},{len(data)}\n"
                         for name, data in files.items())
        files[f"{dist}/RECORD"] = (record + f"{dist}/RECORD,,\n").encode()
        with zipfile.ZipFile(self.root / asset, "w") as archive:
            for name, data in files.items():
                archive.writestr(name, data)
        digest = hashlib.sha256((self.root / asset).read_bytes()).hexdigest()
        names = [asset, f"soulsteads_agent_skillstore-{version}.tar.gz"]
        if version == "0.3.0":
            names += [f"soulsteads-agent-skillstore-{version}-{target}.tar.gz" for target in self.targets]
            names += [f"soulsteads-agent-skillstore_{version}_all.deb", "soulsteads-agent-skillstore.rb"]
        (self.root / "SHA256SUMS").write_text("".join(
            f"{digest if name == asset else '0' * 64}  {name}\n" for name in names))
        return asset

    def real_python_tools(self):
        uv = shutil.which("uv")
        if not uv:
            self.skipTest("requires uv for local wheel installation")
        for name, executable in (("python3", sys.executable), ("uv", uv)):
            (self.shims / name).unlink()
            (self.shims / name).symlink_to(executable)
        self.env["UV_OFFLINE"] = "1"
        # A service prompt is unrelated to these bare CLI-only installer checks.
        InstallerTests.script(self.shims / "systemctl", 'exit 1')

    @unittest.skipIf(os.geteuid() == 0, "root installer correctly refuses sudo")
    def test_bare_release_does_not_switch_from_native_to_python(self):
        self.prepare("linux-amd64")
        installed = self.run_install(args=("--version", self.tag))
        self.assertEqual(installed.returncode, 0, installed.stderr)
        product = self.home / ".soulsteads/skillstore"
        cli = self.home / ".soulsteads/bin/soulsteads-skillstore"
        alias = cli.with_name("skillstore")
        marker = product / "ordinary-data"
        marker.write_text("preserve")
        previous = (cli.readlink(), alias.readlink())
        self.prepare_python()
        self.real_python_tools()
        downloads = self.root / "downloads"
        downloads.write_text("")
        refused = self.run_install()
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn(b"different Skillstore engine", refused.stderr)
        self.assertEqual((cli.readlink(), alias.readlink()), previous)
        self.assertEqual(marker.read_text(), "preserve")
        self.assertFalse(list(product.glob("release.*")))
        self.assertFalse((self.root / "unexpected-python").exists())
        self.assertNotIn(".whl", downloads.read_text())
        explicit = self.run_install(args=("--version", self.tag))
        self.assertEqual(explicit.returncode, 0, explicit.stderr)
        self.assertNotEqual(cli.readlink(), previous[0])
        self.assertEqual(marker.read_text(), "preserve")
        self.assertEqual(subprocess.run([cli, "--help"], env=self.env, capture_output=True).returncode, 0)

    @unittest.skipIf(os.geteuid() == 0, "root installer correctly refuses sudo")
    def test_python_upgrade_repeat_and_damaged_package_repair(self):
        self.real_python_tools()
        self.prepare_python("0.2.0")
        initial = self.run_install(args=("--version", self.tag))
        self.assertEqual(initial.returncode, 0, initial.stderr)
        cli = self.home / ".soulsteads/bin/soulsteads-skillstore"
        alias = cli.with_name("skillstore")
        old = cli.readlink()
        marker = self.home / ".soulsteads/skillstore/ordinary-data"
        marker.write_text("preserve")
        self.prepare_python()
        upgraded = self.run_install()
        self.assertEqual(upgraded.returncode, 0, upgraded.stderr)
        self.assertIn(b"Updated Skillstore to v0.3.0", upgraded.stdout)
        current = cli.readlink()
        self.assertNotEqual(current, old)
        repeated = self.run_install()
        self.assertEqual(repeated.returncode, 0, repeated.stderr)
        self.assertIn(b"already installed", repeated.stdout)
        self.assertEqual(cli.readlink(), current)
        slot = current.parents[2]
        module, = slot.glob("venv/lib/python*/site-packages/skillstore/cli.py")
        wheel, = slot.glob("*.whl")
        saved_wheel = wheel.read_bytes()
        module.unlink()
        self.assertNotEqual(subprocess.run([cli, "--help"], env=self.env, capture_output=True).returncode, 0)
        repaired = self.run_install()
        self.assertEqual(repaired.returncode, 0, repaired.stderr)
        self.assertIn(b"Updated Skillstore to v0.3.0", repaired.stdout)
        self.assertNotEqual(cli.readlink(), current)
        self.assertEqual(wheel.read_bytes(), saved_wheel)
        self.assertEqual(marker.read_text(), "preserve")
        for launcher in (cli, alias):
            self.assertEqual(subprocess.run([launcher, "--help"], env=self.env, capture_output=True).returncode, 0)
        new_target = cli.readlink()
        self.prepare("linux-amd64")
        self.tag = "v0.4.0"
        refused = self.run_install()
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn(b"different Skillstore engine", refused.stderr)
        self.assertEqual(cli.readlink(), new_target)
        explicit = self.run_install(args=("--version", self.tag))
        self.assertEqual(explicit.returncode, 0, explicit.stderr)
        self.assertNotEqual(cli.readlink(), new_target)
        self.assertEqual(marker.read_text(), "preserve")
        self.assertFalse((marker.parent / "registry").exists())

    @unittest.skipIf(os.geteuid() == 0, "root installer correctly refuses sudo")
    def test_python_damaged_cache(self):
        self.check_python_cache_repair()

    @unittest.skipIf(os.geteuid() == 0, "root installer correctly refuses sudo")
    def test_python_quoted_home_and_damaged_cache(self):
        self.home = self.root / "owner's home"
        self.home.mkdir(mode=0o700)
        self.env.update(HOME=str(self.home), XDG_CONFIG_HOME=str(self.home / ".config"))
        self.check_python_cache_repair()

    def check_python_cache_repair(self):
        self.real_python_tools()
        self.prepare_python()
        initial = self.run_install()
        self.assertEqual(initial.returncode, 0, initial.stderr)
        cli = self.home / ".soulsteads/bin/soulsteads-skillstore"
        alias = cli.with_name("skillstore")
        current = cli.readlink()
        site, = current.parents[2].glob("venv/lib/python*/site-packages")
        for old in (site / "skillstore/__pycache__").glob("*.pyc"):
            old.unlink()
        warm_env = dict(self.env)
        warm_env.pop("PYTHONDONTWRITEBYTECODE", None)
        warm_env.pop("PYTHONPYCACHEPREFIX", None)
        for launcher in (cli, alias):
            self.assertEqual(subprocess.run([launcher, "--help"], env=warm_env, capture_output=True).returncode, 0)
        cache, = (site / "skillstore/__pycache__").glob("cli.*.pyc")
        self.assertGreater(cache.stat().st_size, 20)
        previous_cache = cache.read_bytes()
        repeated = self.run_install()
        self.assertEqual(repeated.returncode, 0, repeated.stderr)
        self.assertIn(b"already installed", repeated.stdout)
        self.assertEqual(cli.readlink(), current)
        self.assertEqual(cache.read_bytes(), previous_cache)
        cache.write_bytes(previous_cache[:20])
        self.assertNotEqual(subprocess.run([cli, "--help"], env=self.env, capture_output=True).returncode, 0)
        repaired = self.run_install()
        self.assertEqual(repaired.returncode, 0, repaired.stderr)
        self.assertIn(b"Updated Skillstore", repaired.stdout)
        self.assertNotEqual(cli.readlink(), current)
        for launcher in (cli, alias):
            self.assertEqual(subprocess.run([launcher, "--help"], env=self.env, capture_output=True).returncode, 0)

    @unittest.skipIf(os.geteuid() == 0, "root installer correctly refuses sudo")
    def test_native_stable_platform_resolution_and_repeat(self):
        for os_name, arch, target in (
            ("Linux", "x86_64", "linux-amd64"), ("Linux", "aarch64", "linux-arm64"),
            ("Darwin", "arm64", "macos-arm64"), ("Darwin", "x86_64", "macos-x86_64"),
        ):
            with self.subTest(target=target):
                self.home = self.root / target
                self.home.mkdir(mode=0o700)
                self.env.update(HOME=str(self.home), XDG_CONFIG_HOME=str(self.home / ".config"))
                self.prepare(target)
                args = () if target == "linux-amd64" else ("--version", "v0.4.0")
                result = self.run_install(os_name, arch, args)
                self.assertEqual(result.returncode, 0, result.stderr)
                cli = self.home / ".soulsteads/bin/soulsteads-skillstore"
                alias = self.home / ".soulsteads/bin/skillstore"
                self.assertTrue(cli.is_symlink() and alias.is_symlink())
                self.assertFalse((self.home / ".soulsteads/skillstore/registry").exists())
                self.assertFalse((self.root / "unexpected-python").exists())
                before = cli.readlink()
                self.assertEqual(self.run_install(os_name, arch, args).returncode, 0)
                self.assertFalse((self.root / "unexpected-python").exists())
                self.assertEqual(cli.readlink(), before)
                self.assertIn(f"/releases/download/v0.4.0/soulsteads-agent-skillstore-0.4.0-{target}.tar.gz",
                              (self.root / "downloads").read_text())

    def partial_release(self, target="linux-amd64"):
        self.prepare(target)
        asset = f"soulsteads-agent-skillstore-0.4.0-{target}.tar.gz"
        manifest = self.root / "SHA256SUMS"
        selected = next(row for row in manifest.read_text().splitlines() if row.endswith("  " + asset))
        manifest.write_text(selected + "\n")
        metadata = {
            "tag_name": self.tag, "draft": False, "prerelease": True,
            "assets": [
                {"name": asset, "state": "uploaded", "digest": "sha256:" + selected.split()[0]},
                {"name": "SHA256SUMS", "state": "uploaded",
                 "digest": "sha256:" + hashlib.sha256(manifest.read_bytes()).hexdigest()},
            ],
        }
        (self.root / "release.json").write_text(json.dumps(metadata))
        jq = shutil.which("jq")
        if not jq:
            self.skipTest("explicit partial release verification requires jq")
        link = self.shims / "jq"
        if not link.exists():
            link.symlink_to(jq)
        return asset, selected, metadata

    @unittest.skipIf(os.geteuid() == 0, "root installer correctly refuses sudo")
    def test_explicit_partial_native_prerelease_installs_selected_only(self):
        asset, _, _ = self.partial_release()
        result = self.run_install(args=("--version", self.tag))
        self.assertEqual(result.returncode, 0, result.stderr)
        public_cli = self.home / ".soulsteads/bin/soulsteads-skillstore"
        alias = self.home / ".soulsteads/bin/skillstore"
        self.assertTrue(public_cli.is_symlink() and alias.is_symlink())
        self.assertFalse((self.home / ".soulsteads/skillstore/registry").exists())
        self.assertFalse((self.root / "unexpected-python").exists())
        requests = (self.root / "downloads").read_text().splitlines()
        self.assertEqual(requests[-1], f"https://github.com/soulsteads/soulsteads-agent-skillstore/releases/download/{self.tag}/{asset}")
        self.assertEqual(sum(url.endswith(".tar.gz") for url in requests), 1)
        before = public_cli.readlink()
        self.assertEqual(self.run_install(args=("--version", self.tag)).returncode, 0)
        self.assertEqual(public_cli.readlink(), before)

    @unittest.skipIf(os.geteuid() == 0, "root installer correctly refuses sudo")
    def test_partial_manifest_default_stable_or_invalid_evidence_refuses(self):
        asset, selected, metadata = self.partial_release()
        manifest = self.root / "SHA256SUMS"
        metadata_path = self.root / "release.json"
        self.assertNotEqual(self.run_install().returncode, 0)
        self.assertFalse((self.home / ".soulsteads").exists())
        self.assertFalse(any("api.github.com" in url for url in (self.root / "downloads").read_text().splitlines()))
        original = manifest.read_text()
        for value in ("", selected + "\n" + selected + "\n", selected.replace(asset, "unknown.tar.gz") + "\n",
                      "0" * 64 + "  " + asset + "\n"):
            with self.subTest(manifest=value[:80]):
                manifest.write_text(value)
                self.assertNotEqual(self.run_install(args=("--version", self.tag)).returncode, 0)
                self.assertFalse((self.home / ".soulsteads").exists())
        manifest.write_text(original)
        for changed in ({**metadata, "prerelease": False}, {**metadata, "draft": True},
                        {**metadata, "tag_name": "v0.4.1"}, {**metadata, "assets": []},
                        {**metadata, "assets": metadata["assets"] + metadata["assets"][:1]},
                        {**metadata, "assets": [{**metadata["assets"][0], "digest": "sha256:" + "0" * 64}, metadata["assets"][1]]}):
            with self.subTest(metadata=changed):
                metadata_path.write_text(json.dumps(changed))
                self.assertNotEqual(self.run_install(args=("--version", self.tag)).returncode, 0)
                self.assertFalse((self.home / ".soulsteads").exists())
        metadata_path.write_text(json.dumps(metadata))
        (self.root / asset).write_bytes(b"wrong downloaded archive")
        result = self.run_install(args=("--version", self.tag))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"Native archive checksum mismatch", result.stderr)
        self.assertFalse((self.home / ".soulsteads").exists())

    @unittest.skipIf(os.geteuid() == 0, "root installer correctly refuses sudo")
    def test_historical_python_explicit_version_still_requires_complete_manifest(self):
        self.tag = "v0.3.0"
        wheel = "soulsteads_agent_skillstore-0.3.0-py3-none-any.whl"
        (self.root / "SHA256SUMS").write_text("0" * 64 + "  " + wheel + "\n")
        (self.root / "release.json").write_text(json.dumps({
            "tag_name": self.tag, "draft": False, "prerelease": True,
            "assets": [{"name": wheel, "state": "uploaded", "digest": "sha256:" + "0" * 64}],
        }))
        result = self.run_install(args=("--version", self.tag))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"SHA256SUMS is missing the required release payloads", result.stderr)
        self.assertFalse((self.home / ".soulsteads").exists())
        self.assertFalse(any("api.github.com" in url for url in (self.root / "downloads").read_text().splitlines()))
        self.assertFalse((self.root / "unexpected-python").exists())

    def use_only_checksum_tool(self, utility):
        if not shutil.which(utility):
            self.skipTest(f"requires {utility}")
        for cmd in ("wc", "tr", "cp", "mktemp", "rm", "mkdir", "chmod", "tar", "gzip",
                    "mv", "ln", "stat", "env", utility):
            path = self.shims / cmd
            if not path.exists():
                path.symlink_to(shutil.which(cmd))
        if utility == "shasum" and shutil.which("perl"):
            (self.shims / "perl").symlink_to(shutil.which("perl"))
        self.env["PATH"] = str(self.shims)

    @unittest.skipIf(os.geteuid() == 0, "root installer correctly refuses sudo")
    def test_native_checksum_uses_sha256sum_without_shasum(self):
        self.use_only_checksum_tool("sha256sum")
        self.prepare("linux-amd64")
        result = self.run_install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.home / ".soulsteads/bin/soulsteads-skillstore").is_symlink())
        self.assertFalse((self.home / ".soulsteads/skillstore/registry").exists())

    @unittest.skipIf(os.geteuid() == 0, "root installer correctly refuses sudo")
    def test_partial_prerelease_sha256sum_only_and_tamper_refusal(self):
        asset, _, _ = self.partial_release()
        self.use_only_checksum_tool("sha256sum")
        archive = self.root / asset
        original = archive.read_bytes()
        archive.write_bytes(b"tampered archive")
        result = self.run_install(args=("--version", self.tag))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"Native archive checksum mismatch", result.stderr)
        self.assertFalse((self.home / ".soulsteads").exists())
        archive.write_bytes(original)
        result = self.run_install(args=("--version", self.tag))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.home / ".soulsteads/bin/soulsteads-skillstore").is_symlink())
        self.assertFalse((self.home / ".soulsteads/skillstore/registry").exists())

    @unittest.skipIf(os.geteuid() == 0, "root installer correctly refuses sudo")
    def test_native_checksum_shasum_fallback(self):
        self.use_only_checksum_tool("shasum")
        self.prepare("linux-amd64")
        result = self.run_install()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.home / ".soulsteads/bin/soulsteads-skillstore").is_symlink())
        self.assertFalse((self.home / ".soulsteads/skillstore/registry").exists())

    @unittest.skipIf(os.geteuid() == 0, "root installer correctly refuses sudo")
    def test_legacy_wheel_with_only_sha256sum_refuses_wrong_digest(self):
        self.use_only_checksum_tool("sha256sum")
        self.tag = "v0.3.0"
        python = self.shims / "python3"
        python.unlink()
        python.symlink_to(sys.executable)
        wheel = "soulsteads_agent_skillstore-0.3.0-py3-none-any.whl"
        names = [wheel, "soulsteads_agent_skillstore-0.3.0.tar.gz",
                 *[f"soulsteads-agent-skillstore-0.3.0-{target}.tar.gz" for target in self.targets],
                 "soulsteads-agent-skillstore_0.3.0_all.deb", "soulsteads-agent-skillstore.rb"]
        (self.root / wheel).write_bytes(b"deliberately mismatched synthetic wheel")
        (self.root / "SHA256SUMS").write_text("".join(f"{'0' * 64}  {name}\n" for name in names))
        result = self.run_install()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"Release wheel checksum mismatch", result.stderr)
        self.assertFalse((self.root / "unexpected-python").exists())
        self.assertFalse((self.home / ".soulsteads").exists())

    @unittest.skipIf(os.geteuid() == 0, "root installer correctly refuses sudo")
    def test_wrong_manifest_and_version_refuse_without_state(self):
        self.prepare("linux-amd64")
        manifest = self.root / "SHA256SUMS"
        original = manifest.read_text()
        for value in (original.split("\n", 1)[1], original + original.splitlines()[0] + "\n",
                      original.replace("install-prefix.sh", "unexpected.tar.gz")):
            with self.subTest(manifest=value[:64]):
                manifest.write_text(value)
                self.assertNotEqual(self.run_install().returncode, 0)
                self.assertFalse((self.home / ".soulsteads").exists())
        self.prepare("linux-amd64", version="0.3.0")
        self.assertNotEqual(self.run_install().returncode, 0)
        self.assertFalse((self.home / ".soulsteads").exists())
        self.prepare("linux-amd64")
        self.tag = "rust-v0.2.0-beta.1"
        self.assertNotEqual(self.run_install().returncode, 0)
        self.assertFalse((self.home / ".soulsteads").exists())


if __name__ == "__main__":
    unittest.main()
