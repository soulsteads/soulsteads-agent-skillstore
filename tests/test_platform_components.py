"""Product-local acceptance checks for generated Platform source and archive integrity."""
import io
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
VERIFY = runpy.run_path(str(ROOT / "scripts/verify-platform-components.py"))
PACKAGE = VERIFY["SOURCE_PACKAGE"]
WHEEL_PACKAGE = VERIFY["WHEEL_PACKAGE"]


class PlatformComponentsTests(unittest.TestCase):
    def test_exact_source_and_tamper_refusal(self):
        expected, pin = VERIFY["verify_source"](ROOT)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / PACKAGE).mkdir(parents=True)
            shutil.copytree(ROOT / PACKAGE / "_platform", root / PACKAGE / "_platform", ignore=shutil.ignore_patterns("__pycache__"))
            (root / "platform-components.pin.json").write_bytes(pin)
            self.assertEqual(VERIFY["verify_source"](root)[0], expected)
            component = root / PACKAGE / "_platform/platform_json_pairs.py"
            component.write_bytes(expected[component.name] + b"# changed\n")
            with self.assertRaises(ValueError):
                VERIFY["verify_source"](root)
            component.write_bytes(expected[component.name])
            manifest = root / PACKAGE / "_platform/components.json"
            manifest.write_bytes(expected[manifest.name] + b" ")
            with self.assertRaises(ValueError):
                VERIFY["verify_source"](root)
            manifest.write_bytes(expected[manifest.name])
            component.unlink()
            component.symlink_to(ROOT / PACKAGE / "_platform" / component.name)
            with self.assertRaises(OSError):
                VERIFY["verify_source"](root)

    def test_theme_source_tamper_refusal(self):
        _, pin = VERIFY["verify_source"](ROOT)
        theme = VERIFY["verify_theme_source"](pin, ROOT)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name, data in theme.items():
                path = root / PACKAGE / "web_assets" / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            self.assertEqual(VERIFY["verify_theme_source"](pin, root), theme)
            css = root / PACKAGE / "web_assets/platform-ui/theme.css"
            css.write_bytes(theme["platform-ui/theme.css"] + b"x")
            with self.assertRaises(ValueError):
                VERIFY["verify_theme_source"](pin, root)

    def test_archive_tamper_refusal(self):
        expected, pin = VERIFY["verify_source"](ROOT)
        theme = VERIFY["verify_theme_source"](pin, ROOT)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            wheel = root / "test.whl"
            sdist = root / "test.tar.gz"
            extras = {"submodule": "platform/LICENSE", "gitmodules": ".gitmodules", "git-metadata": ".git/config"}
            queries = VERIFY["sync_queries"]()
            for bad in (None, "tamper", "theme-tamper", "missing-asset", "missing-query", "missing-adapter", *extras):
                with zipfile.ZipFile(wheel, "w") as archive:
                    for name, content in expected.items():
                        archive.writestr(f"{WHEEL_PACKAGE}/_platform/{name}", content + (b"x" if bad == "tamper" and name == "platform_json_pairs.py" else b""))
                    for name, data in theme.items():
                        if bad == "missing-asset" and name == "app.js":
                            continue
                        archive.writestr(f"{WHEEL_PACKAGE}/web_assets/{name}", data + (b"x" if bad == "theme-tamper" and name.endswith("theme.css") else b""))
                    if bad != "missing-query":
                        for name, data in queries.items():
                            archive.writestr(f"{WHEEL_PACKAGE}/sync_sql/{name}", data)
                    if bad != "missing-adapter":
                        for name, data in VERIFY["sync_plugins"](WHEEL_PACKAGE).items():
                            archive.writestr(name, data)
                    if bad in extras:
                        archive.writestr(extras[bad], b"unexpected")
                with tarfile.open(sdist, "w:gz") as archive:
                    files = {f"{PACKAGE}/_platform/{name}": content for name, content in expected.items()}
                    files["platform-components.pin.json"] = pin
                    files.update({f"{PACKAGE}/web_assets/{name}": data for name, data in theme.items()})
                    if bad != "missing-query":
                        files.update({f"{PACKAGE}/sync_sql/{name}": data for name, data in queries.items()})
                    if bad != "missing-adapter":
                        files.update(VERIFY["sync_plugins"](PACKAGE))
                    if bad == "missing-asset":
                        del files[f"{PACKAGE}/web_assets/app.js"]
                    if bad in extras:
                        files[extras[bad]] = b"unexpected"
                    for name, content in files.items():
                        if (bad == "tamper" and name.endswith("platform_json_pairs.py")) or (bad == "theme-tamper" and name.endswith("theme.css")):
                            content += b"x"
                        info = tarfile.TarInfo(f"fixture/{name}")
                        info.size = len(content)
                        archive.addfile(info, io.BytesIO(content))
                if bad:
                    with self.assertRaises(ValueError):
                        VERIFY["verify_wheel"](wheel, expected, theme)
                    with self.assertRaises(ValueError):
                        VERIFY["verify_sdist"](sdist, expected, pin, theme)
                else:
                    VERIFY["verify_wheel"](wheel, expected, theme)
                    VERIFY["verify_sdist"](sdist, expected, pin, theme)

    def test_stable_packager_refuses_changed_source_or_exact_built_artifacts(self):
        expected, pin = VERIFY["verify_source"](ROOT)
        theme = VERIFY["verify_theme_source"](pin, ROOT)
        for case in ("source", "wheel", "sdist", "extra-wheel", "theme-source", "theme-wheel", "theme-sdist"):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as temp:
                work = Path(temp)
                root = work / "source"
                scripts = root / "scripts"
                scripts.mkdir(parents=True)
                for name in ("package-release.sh", "verify-platform-components.py"):
                    shutil.copyfile(ROOT / "scripts" / name, scripts / name)
                for name in ("LICENSE", "NOTICE", "pyproject.toml", "platform-components.pin.json"):
                    shutil.copyfile(ROOT / name, root / name)
                (root / PACKAGE).mkdir(parents=True)
                shutil.copytree(ROOT / PACKAGE / "_platform", root / PACKAGE / "_platform", ignore=shutil.ignore_patterns("__pycache__"))
                queries = VERIFY["sync_queries"]()
                shutil.copytree(ROOT / PACKAGE / "sync_sql", root / PACKAGE / "sync_sql")
                for name, data in VERIFY["sync_plugins"](PACKAGE).items():
                    path = root / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(data)
                for name, data in theme.items():
                    path = root / PACKAGE / "web_assets" / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(data)
                if case == "source":
                    (root / PACKAGE / "_platform/platform_json_pairs.py").write_bytes(b"changed")
                if case == "theme-source":
                    (root / PACKAGE / "web_assets/platform-ui/theme.css").write_bytes(b"changed")
                artifacts = work / "artifacts"
                artifacts.mkdir()
                wheel = artifacts / "fixture.whl"
                sdist = artifacts / "fixture.tar.gz"
                with zipfile.ZipFile(wheel, "w") as archive:
                    for name, data in expected.items():
                        if case == "wheel" and name == "platform_json_pairs.py":
                            data += b"changed"
                        archive.writestr(f"{WHEEL_PACKAGE}/_platform/{name}", data)
                    for name, data in theme.items():
                        if case == "theme-wheel" and name.endswith("theme.css"):
                            data += b"changed"
                        archive.writestr(f"{WHEEL_PACKAGE}/web_assets/{name}", data)
                    for name, data in queries.items():
                        archive.writestr(f"{WHEEL_PACKAGE}/sync_sql/{name}", data)
                    for name, data in VERIFY["sync_plugins"](WHEEL_PACKAGE).items():
                        archive.writestr(name, data)
                with tarfile.open(sdist, "w:gz") as archive:
                    files = {f"{PACKAGE}/_platform/{name}": data for name, data in expected.items()}
                    files.update({f"{PACKAGE}/sync_sql/{name}": data for name, data in queries.items()})
                    files.update(VERIFY["sync_plugins"](PACKAGE))
                    files["platform-components.pin.json"] = pin
                    files.update({f"{PACKAGE}/web_assets/{name}": data for name, data in theme.items()})
                    for name, data in files.items():
                        if (case == "sdist" and name.endswith("platform_json_pairs.py")) or (case == "theme-sdist" and name.endswith("theme.css")):
                            data += b"changed"
                        info = tarfile.TarInfo(f"fixture/{name}")
                        info.size = len(data)
                        archive.addfile(info, io.BytesIO(data))
                if case == "extra-wheel":
                    shutil.copyfile(wheel, artifacts / "extra.whl")
                # The actual stable script must inspect the same emitted artifacts,
                # not build a second wheel. Refuse any dependency download in this
                # local failure fixture and make accidental progress observable.
                bin_dir = work / "bin"
                bin_dir.mkdir()
                uv = bin_dir / "uv"
                uv.write_text('''#!/bin/sh
set -eu
: > "$BUILD_MARKER"
while [ "$#" -gt 0 ]; do
  if [ "$1" = --out-dir ]; then shift; mkdir -p "$1"; cp "$FIXTURE_ARTIFACTS/"* "$1/"; exit 0; fi
  shift
done
exit 99
''')
                uv.chmod(0o700)
                python = bin_dir / "python"
                python.write_text('''#!/bin/sh
set -eu
if [ "$#" -ge 2 ] && [ "$1" = -m ] && [ "$2" = pip ]; then
  : > "$DOWNLOAD_MARKER"
  exit 98
fi
exec "$REAL_PYTHON" "$@"
''')
                python.chmod(0o700)
                env = dict(os.environ, PATH=str(bin_dir) + os.pathsep + os.environ["PATH"],
                           PYTHON=str(python), REAL_PYTHON=sys.executable,
                           FIXTURE_ARTIFACTS=str(artifacts), BUILD_MARKER=str(work / "build"),
                           DOWNLOAD_MARKER=str(work / "download"))
                out = work / "out"
                result = subprocess.run(["bash", str(scripts / "package-release.sh"), "stable", str(out)],
                                        cwd=root, env=env, capture_output=True, text=True, timeout=30)
                self.assertNotEqual(result.returncode, 0)
                diagnostic = ("Expected exactly one regular stable wheel and source distribution"
                              if case == "extra-wheel" else "Platform component verification refused")
                self.assertIn(diagnostic, result.stderr)
                self.assertEqual((work / "build").exists(), case not in ("source", "theme-source"))
                self.assertFalse((work / "download").exists())
                self.assertEqual(list(out.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
