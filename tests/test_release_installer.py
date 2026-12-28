"""Controlled platform and root installer boundary checks without release network access."""
import hashlib
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest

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

    @unittest.skipIf(os.geteuid() == 0, "root installer correctly refuses sudo")
    def test_native_stable_platform_resolution_and_no_clobber(self):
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
                self.assertNotEqual(self.run_install(os_name, arch, args).returncode, 0)
                self.assertEqual(cli.readlink(), before)
                self.assertIn(f"/releases/download/v0.4.0/soulsteads-agent-skillstore-0.4.0-{target}.tar.gz",
                              (self.root / "downloads").read_text())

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
