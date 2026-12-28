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


if __name__ == "__main__":
    unittest.main()
