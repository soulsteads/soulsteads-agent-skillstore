import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.skipif(sys.platform != "linux", reason="Linux desktop launcher")
@pytest.mark.parametrize("native", [False, True], ids=["python", "rust"])
def test_app_uses_the_fixed_installed_executable_and_port_order(tmp_path, native):
    home = tmp_path / "home"
    user_bin = home / ".soulsteads" / "bin"
    home.mkdir(mode=0o700)
    user_bin.parent.mkdir(mode=0o700)
    user_bin.mkdir(mode=0o755)
    private_bin = tmp_path / "private" / "bin"
    private_bin.mkdir(parents=True)
    if native:
        binary = os.environ.get("SKILLSTORE_TEST_NATIVE")
        if not binary:
            pytest.skip("set SKILLSTORE_TEST_NATIVE to the candidate CLI")
        executable = private_bin / "skillstore-rust"
        shutil.copy(binary, executable)
    else:
        executable = private_bin / "soulsteads-skillstore"
        executable.write_text(
            f"#!{sys.executable}\nfrom skillstore.cli import main\nraise SystemExit(main())\n"
        )
        executable.chmod(0o755)
    cli = user_bin / executable.name
    cli.symlink_to(executable)

    launcher = user_bin / "soulsteads-skillstore-desktop"
    old_bin = home / ".local" / "bin"
    path_bin = tmp_path / "path"
    for directory in (old_bin, path_bin):
        directory.mkdir(parents=True)
        impostor = directory / launcher.name
        impostor.write_text("#!/bin/sh\nexit 23\n")
        impostor.chmod(0o755)
    source = Path(__file__).resolve().parents[1] / "src"
    config = tmp_path / "config"
    legacy_preference = config / "soulsteads" / "desktop" / "skillstore.port"
    legacy_preference.parent.mkdir(parents=True)
    legacy_preference.write_text("8999\n")
    env = os.environ | {
        "HOME": str(home), "DISPLAY": ":fixture", "PATH": str(path_bin),
        "PYTHONPATH": str(source), "XDG_CONFIG_HOME": str(config),
    }

    def run(*args, check=True):
        return subprocess.run([cli, *args], env=env, capture_output=True, text=True,
                              check=check, timeout=15)

    if native:
        assert "http://127.0.0.1:8765/" in run("app").stdout
        launcher.write_text('#!/bin/sh\nexit 99\n')
        launcher.chmod(0o700)
        assert "http://127.0.0.1:8765/" in run("app").stdout
    else:
        missing = run("app", check=False)
        assert missing.returncode not in (0, 23)
        assert "~/.soulsteads/bin" in missing.stderr
        launcher.write_text("#!/bin/sh\nprintf '%s\\n' \"$@\"\n")
        launcher.chmod(0o755)
        assert run("app").stdout.splitlines() == [""]

    registry = tmp_path / "registry"
    run("init", registry, "--reviewer", "fixture")
    settings = tmp_path / "listener % settings.json"
    settings.write_text('{"schema_version":1,"product":"skillstore","listen_port":8878}')
    run("--store", registry, "service", "install", "--user", "--web-settings", settings)
    if native:
        assert "http://127.0.0.1:8878/" in run("app").stdout
    else:
        assert run("app").stdout.splitlines() == ["--port", "8878"]

    preference = user_bin.parent / "skillstore" / "desktop.port"
    preference.parent.mkdir()
    preference.write_text("8879\n")
    # The Python entry point leaves the saved preference to the desktop app.
    if native:
        assert "http://127.0.0.1:8879/" in run("app").stdout
    else:
        assert run("app").stdout.splitlines() == [""]

    setup = home / "private files" / "open-setup.html"
    preference.write_text("invalid\n")
    result = run("app", "--port", "8877", "--open-setup", setup)
    if native:
        assert "http://127.0.0.1:8877/" in result.stdout
        assert "No setup was opened." in result.stdout
        assert str(setup) not in result.stdout and not setup.exists()
        assert run("app", "--port", "0", check=False).returncode != 0
        assert run("app", "--port", "8877", "--open-setup", "relative", check=False).returncode != 0
    else:
        assert result.stdout.splitlines() == ["--port", "8877", "--open-setup", str(setup)]

    launcher.chmod(0o777)
    preference.unlink()
    if native:
        assert "http://127.0.0.1:8878/" in run("app").stdout
    else:
        unsafe = run("app", check=False)
        assert unsafe.returncode not in (0, 23)
        assert "~/.soulsteads/bin" in unsafe.stderr
