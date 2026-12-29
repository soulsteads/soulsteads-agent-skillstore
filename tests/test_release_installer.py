"""Controlled platform and root installer boundary checks without release network access."""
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

    def prepare(self, target, version="0.4.0", *, app=None):
        asset = f"soulsteads-agent-skillstore-0.4.0-{target}.tar.gz"
        bundle = self.root / asset.removesuffix(".tar.gz")
        (bundle / "bin").mkdir(parents=True, exist_ok=True)
        for name in ("soulsteads-skillstore", "skillstore"):
            help_lines = {
                "legacy": "Operations: app, service, migrate-state, git-sources, submit-git, git-status, backup-hermes, restore-hermes, tracking.",
                "headless": "Desktop mode: headless",
                "combined": "Desktop mode: integrated",
                "unsupported": "Desktop mode: unsupported",
                "near": "Unrelated text Desktop mode: integrated",
                "conflicting": "Desktop mode: integrated\nDesktop mode: headless",
            }.get(app, "Skillstore CLI")
            app_help = f"""
if [[ ${{1:-}} == --help ]]; then
    printf '%s\n' '{help_lines}'
    exit 0
fi
if [[ ${{1:-}} == app ]]; then
    touch "$FIXTURE/unexpected-app-launch"
    exit 1
fi
"""
            InstallerTests.script(bundle / "bin" / name, app_help + f'echo "skillstore-rust {version}"')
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
    def test_native_install_guidance_uses_actual_cli_only_if_linux_app_help_is_supported(self):
        for os_name, arch, target, app in (
            ("Linux", "x86_64", "linux-amd64", "legacy"),
            ("Linux", "x86_64", "linux-amd64", "headless"),
            ("Linux", "x86_64", "linux-amd64", "combined"),
            ("Linux", "x86_64", "linux-amd64", None),
            ("Linux", "x86_64", "linux-amd64", "unsupported"),
            ("Linux", "x86_64", "linux-amd64", "near"),
            ("Linux", "x86_64", "linux-amd64", "conflicting"),
            ("Darwin", "arm64", "macos-arm64", "combined"),
        ):
            with self.subTest(target=target, app=app):
                self.home = self.root / f"home with spaces-{target}-{app}"
                self.home.mkdir(mode=0o700)
                self.env.update(HOME=str(self.home), XDG_CONFIG_HOME=str(self.home / ".config"))
                self.prepare(target, app=app)
                result = self.run_install(os_name, arch)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(b"No registry or service was started.", result.stdout)
                self.assertIn(b"Default browser catalog URL after starting a registry: http://127.0.0.1:8765/", result.stdout)
                expected = str(self.home / ".soulsteads/bin/soulsteads-skillstore").replace(" ", "\\ ")
                self.assertEqual((expected + " app").encode() in result.stdout, os_name == "Linux" and app in ("legacy", "headless", "combined"))
                self.assertEqual(b"desktop helper installation" in result.stdout, os_name == "Linux" and app == "legacy")
                self.assertEqual(b"headless native CLI" in result.stdout, os_name == "Linux" and app == "headless")
                self.assertEqual(b"Open the native Linux window" in result.stdout, os_name == "Linux" and app == "combined")
                self.assertFalse((self.root / "unexpected-app-launch").exists())
                self.assertFalse((self.home / ".soulsteads/skillstore/registry").exists())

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
        self.assertNotEqual(self.run_install(args=("--version", self.tag)).returncode, 0)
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
