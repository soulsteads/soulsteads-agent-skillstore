import os
import socket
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

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        unused_port = sock.getsockname()[1]
    missing = run("app", "--port", str(unused_port), check=False)
    assert missing.returncode not in (0, 23)
    assert "not running or is not reachable" in missing.stderr

    launcher.write_text("#!/bin/sh\nprintf '%s\\n' \"$@\"\n")
    launcher.chmod(0o755)
    assert run("app").stdout.splitlines() == [""]

    registry = tmp_path / "registry"
    run("init", registry, "--reviewer", "fixture")
    settings = tmp_path / "listener % settings.json"
    settings.write_text('{"schema_version":1,"product":"skillstore","listen_port":8878}')
    run("--store", registry, "service", "install", "--user", "--web-settings", settings)
    assert run("app").stdout.splitlines() == ["--port", "8878"]

    preference = user_bin.parent / "skillstore" / "desktop.port"
    preference.parent.mkdir()
    preference.write_text("8879\n")
    # The Python entry point leaves the saved preference to the desktop app.
    assert run("app").stdout.splitlines() == (["--port", "8879"] if native else [""])

    setup = home / "private files" / "open-setup.html"
    preference.write_text("invalid\n")
    result = run("app", "--port", "8877", "--open-setup", setup)
    assert result.stdout.splitlines() == ["--port", "8877", "--open-setup", str(setup)]

    launcher.chmod(0o777)
    preference.unlink()
    unsafe = run("app", "--port", str(unused_port), check=False)
    assert unsafe.returncode not in (0, 23)
    assert "not running or is not reachable" in unsafe.stderr


def test_browser_fallback_requires_a_live_skillstore_and_keeps_setup_private(monkeypatch, capsys):
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from threading import Thread
    from skillstore import desktop
    from skillstore.errors import UsageError

    class Handler(BaseHTTPRequestHandler):
        product = "skillstore"

        def do_GET(self):
            self.send_response(200)
            self.send_header("X-Soulsteads-Product", self.product)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_port
    try:
        desktop._probe(port)
        Handler.product = "another-product"
        with pytest.raises(UsageError, match="did not identify"):
            desktop._probe(port)
        Handler.product = "skillstore"
        monkeypatch.setattr(desktop, "_trusted_executable", lambda *_: Path("/bin/false"))
        monkeypatch.setenv("DISPLAY", ":fixture")
        desktop.launch(port, None)
        output = capsys.readouterr()
        assert f"http://127.0.0.1:{port}/" in output.out
        assert "could not start" in output.err
        monkeypatch.delenv("DISPLAY", raising=False)
        monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
        private = Path("/private/open-setup.html")
        with pytest.raises(UsageError, match="still needs validation"):
            desktop.launch(port, private)
        output = capsys.readouterr()
        assert f"http://127.0.0.1:{port}/" in output.out
        assert str(private) not in output.out + output.err
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
