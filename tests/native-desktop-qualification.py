"""Actual installed Skillstore native CLI/window against an isolated registry."""
from contextlib import contextmanager
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import urllib.request

import gi

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi, GLib


def wait(check, label, timeout=30):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            if result := check():
                return result
        except (RuntimeError, GLib.Error, OSError):
            pass
        time.sleep(0.15)
    raise AssertionError(label)


def nodes(node):
    yield node
    for index in range(node.get_child_count()):
        child = node.get_child_at_index(index)
        if child is not None:
            yield from nodes(child)


def find_visible(text):
    desktop = Atspi.get_desktop(0)
    return next((node for node in nodes(desktop)
                 if node.get_name() == text and node.get_state_set().contains(Atspi.StateType.SHOWING)), None)


def visible(text):
    return find_visible(text) is not None


@contextmanager
def child(binary, argv, env, log):
    with log.open("wb") as output:
        proc = subprocess.Popen([str(binary), *argv], env=env, stdout=output, stderr=output)
        try:
            yield proc
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=10)


def qualify(headless, native):
    Atspi.init()
    assert headless.name == native.name == "soulsteads-skillstore"
    with tempfile.TemporaryDirectory(prefix="skillstore-native-qa-") as temporary:
        root = Path(temporary)
        os.umask(0o077)
        keys = ("PATH", "LANG", "LC_ALL", "DISPLAY", "XAUTHORITY",
                "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR")
        env = {key: os.environ[key] for key in keys if key in os.environ}
        env["GDK_BACKEND"] = "x11"
        for key in ("HOME", "XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME"):
            target = root / key.lower()
            target.mkdir(mode=0o700)
            env[key] = str(target)
        home = Path(env["HOME"])
        helper = home / ".soulsteads/bin/soulsteads-skillstore-desktop"
        helper.parent.mkdir(mode=0o700, parents=True)
        sentinel = home / "legacy-app-executed"
        helper.write_text('#!/bin/sh\n/usr/bin/touch "$HOME/legacy-app-executed"\nexit 99\n')
        helper.chmod(0o700)
        headless_env = {k:v for k,v in env.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}
        output = subprocess.check_output([headless, "app", "--port", "9876"], env=headless_env, text=True)
        assert "http://127.0.0.1:9876/" in output and not sentinel.exists()
        assert not (home / ".soulsteads/skillstore").exists()
        assert subprocess.check_output([headless, "--version"], env=env) == subprocess.check_output([native, "--version"], env=env)
        assert "headless build" in subprocess.check_output([headless, "app", "--help"], env=env, text=True)
        assert "in this executable" in subprocess.check_output([native, "app", "--help"], env=env, text=True)
        # Explicit owner-operated setup; no service manager, network provider
        # or real credential. The registry is the actual native product.
        registry = root / "registry"
        subprocess.run([native, "init", registry, "--reviewer", "fixture-reviewer"],
                       env=env, check=True, stdout=subprocess.DEVNULL)
        token = root / "reviewer.token"
        subprocess.run([native, "--store", registry, "--kind", "human", "token",
                        "fixture-reviewer", "--token-file", token], env=env,
                       check=True, stdout=subprocess.DEVNULL)
        assert token.is_file() and token.stat().st_mode & 0o077 == 0
        log = root / "listener.log"
        with child(native, ["--store", str(registry), "serve", "--host", "127.0.0.1", "--port", "0", "--private-read"], env, log) as server:
            def listening_port():
                if server.poll() is not None:
                    raise AssertionError("registry listener stopped before readiness")
                with log.open("rb") as stream:
                    data = stream.read(65537)
                assert len(data) <= 65536
                match = re.search(rb"Skillstore Rust listening on http://127\.0\.0\.1:(\d+)", data)
                return int(match[1]) if match else None
            port = wait(listening_port, "actual private registry listener")
            url = f"http://127.0.0.1:{port}/"
            def responding():
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                with opener.open(url, timeout=2) as result:
                    return result.status == 200 and result.headers.get("X-Soulsteads-Product") == "skillstore"
            wait(responding, "actual Skillstore HTTP product witness")
            with child(native, ["app", "--port", str(port)], env, root / "app.log") as window:
                wait(lambda: visible("Connect to your registry"), "native WebKit rendered the actual registry token form")
                assert window.poll() is None and server.poll() is None
                assert Path(f"/proc/{window.pid}/exe").resolve() == native.resolve()
                assert Path(f"/proc/{server.pid}/exe").resolve() == native.resolve()
                assert not sentinel.exists()
                # The only credential is a short-lived fixture token written
                # privately by the actual native CLI. Type it into the local
                # window without putting token bytes into process arguments or logs.
                field = wait(lambda: find_visible("Skillstore access token"), "actual token input")
                assert field.get_component_iface().grab_focus()
                token_input = root / "token-input"
                with token_input.open("xb") as stream:
                    stream.write(token.read_bytes().strip())
                token_input.chmod(0o600)
                subprocess.run(["xdotool", "type", "--clearmodifiers", "--file", str(token_input)],
                               env=env, check=True, stdout=subprocess.DEVNULL)
                subprocess.run(["xdotool", "key", "Return"], env=env, check=True, stdout=subprocess.DEVNULL)
                token_input.unlink()
                wait(lambda: visible("Disconnect") and visible("Catalog release review"),
                     "actual reviewer token sign-in and role-specific catalog")
                status = Path(f"/proc/{window.pid}/status").read_text().splitlines()
                rss = next(line for line in status if line.startswith("VmRSS:"))
                print("Measured native GUI process (renderer subprocesses excluded)", rss, flush=True)
            assert server.poll() is None and responding()
            print("Actual Skillstore reviewer signed in through the same native executable; closing the window did not stop the existing registry.", flush=True)


if __name__ == "__main__":
    qualify(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
