import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which("sha256sum"), "requires coreutils sha256sum")
class BuildWrapperTest(unittest.TestCase):
    def test_coreutils_only_path_checks_vendor_before_sourcing(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = Path(directory)
            shutil.copy2(ROOT / "build.sh", fixture)
            shutil.copytree(ROOT / "vendor", fixture / "vendor")
            tools = fixture / "bin"
            tools.mkdir()
            for name in ("bash", "dirname", "cat", "sha256sum"):
                (tools / name).symlink_to(shutil.which(name))
            env = dict(os.environ, PATH=str(tools))
            command = [str(tools / "bash"), str(fixture / "build.sh"), "--help"]
            good = subprocess.run(command, env=env, capture_output=True, text=True, check=False)
            self.assertEqual(good.returncode, 0, good.stderr)
            self.assertIn("Usage:", good.stdout)
            library = fixture / "vendor/soulsteads-build/build-common.sh"
            with library.open("a") as file:
                file.write('\nprintf "unexpected sourced vendor\\n"\n')
            bad = subprocess.run(command, env=env, capture_output=True, text=True, check=False)
            self.assertNotEqual(bad.returncode, 0)
            self.assertNotIn("unexpected sourced vendor", bad.stdout)
            self.assertIn("checksum", bad.stderr.lower())


if __name__ == "__main__":
    unittest.main()
