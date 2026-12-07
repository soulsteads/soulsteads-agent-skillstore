from __future__ import annotations

import io
import os
import shutil
import stat
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BUILD_SCRIPT = ROOT / "scripts" / "build-deb.sh"


@unittest.skipUnless(all(shutil.which(tool) for tool in ("uv", "dpkg-deb")),
                     "requires uv and dpkg-deb")
class DebianPackageModesTest(unittest.TestCase):
    def _build_and_modes(self, base: Path, umask: int) -> tuple[dict[str, int], dict[str, int]]:
        run_dir = base / f"umask-{umask:03o}"
        run_dir.mkdir()
        out_dir = run_dir / "out"
        tmp_dir = run_dir / "tmp"
        tmp_dir.mkdir()
        wrapper = run_dir / "dpkg-deb-wrapper"
        observed = run_dir / "staging-modes"
        real_dpkg_deb = shutil.which("dpkg-deb")
        if real_dpkg_deb is None:
            self.fail("dpkg-deb is required to inspect Debian packages")
        wrapper.write_text(
            "#!/bin/sh\n"
            "if [ \"$1\" = --build ]; then\n"
            "  stage=$3\n"
            "  work=${stage%/stage}\n"
            "  stat -c '%a' \"$work\" >> \"$MODE_FILE\"\n"
            "  find \"$stage\" -type d -printf '%m %P\\n' >> \"$MODE_FILE\"\n"
            "fi\n"
            "exec \"$REAL_DPKG_DEB\" \"$@\"\n"
        )
        wrapper.chmod(0o755)
        env = os.environ.copy()
        env.update(
            {
                "TMPDIR": str(tmp_dir),
                "DPKG_DEB": str(wrapper),
                "MODE_FILE": str(observed),
                "REAL_DPKG_DEB": real_dpkg_deb,
            }
        )
        result = subprocess.run(
            ["bash", str(BUILD_SCRIPT), "--out-dir", str(out_dir)],
            cwd=ROOT,
            env=env,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=90,
            preexec_fn=lambda: os.umask(umask),
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        package_files = list(out_dir.glob("*.deb"))
        self.assertEqual(len(package_files), 1, result.stdout)
        observations = observed.read_text().splitlines()
        self.assertGreaterEqual(len(observations), 2, observations)
        self.assertEqual(int(observations[0], 8), 0o700, "outer build temp must stay private")
        staged_dirs = [line.split(" ", 1) for line in observations[1:]]
        self.assertTrue(staged_dirs, observations)
        self.assertTrue(
            all(int(mode, 8) == 0o755 for mode, _path in staged_dirs),
            f"staging directories must be normalized: {observations}",
        )

        def directory_modes(archive_args: list[str]) -> dict[str, int]:
            payload = subprocess.check_output([real_dpkg_deb, *archive_args, str(package_files[0])])
            with tarfile.open(fileobj=io.BytesIO(payload), mode="r:*") as archive:
                return {
                    member.name.rstrip("/"): stat.S_IMODE(member.mode)
                    for member in archive.getmembers()
                    if member.isdir()
                }

        return directory_modes(["--ctrl-tarfile"]), directory_modes(["--fsys-tarfile"])

    def test_build_directories_are_umask_independent_and_private(self) -> None:
        with tempfile.TemporaryDirectory(prefix="skillstore-deb-modes-") as temp:
            base = Path(temp)
            modes_022 = self._build_and_modes(base, 0o022)
            modes_077 = self._build_and_modes(base, 0o077)
        self.assertEqual(modes_022, modes_077)
        for archive_name, dirs in zip(("control", "data"), modes_022):
            self.assertTrue(dirs, f"{archive_name} archive has no directory entries")
            self.assertTrue(
                all(mode == 0o755 for mode in dirs.values()),
                f"unexpected {archive_name} directory modes: {dirs}",
            )


if __name__ == "__main__":
    unittest.main()
