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


def process_tree(pid):
    """Snapshot the owned native app and current descendant processes."""
    found, queue = {pid}, [pid]
    while queue:
        parent = queue.pop()
        for children in Path("/proc", str(parent), "task").glob("*/children"):
            try:
                for child in map(int, children.read_text().split()):
                    if child not in found:
                        found.add(child)
                        queue.append(child)
            except FileNotFoundError:
                continue
    return found


def find_visible(window, text, roles=None):
    desktop = Atspi.get_desktop(0)
    owned = process_tree(window.pid)
    # Only the accessibility application belonging to the actual owned app
    # or its renderer can supply a matching field.
    for index in range(desktop.get_child_count()):
        application = desktop.get_child_at_index(index)
        if application is not None and application.get_process_id() in owned:
            for node in nodes(application):
                if (node.get_name() == text and
                        (roles is None or node.get_role() in roles) and
                        node.get_state_set().contains(Atspi.StateType.SHOWING)):
                    return node
    return None


def visible(window, text):
    return find_visible(window, text) is not None


def activate_owned_window(window, env):
    # A disposable X11 window manager is present only in the hosted fixture.
    # Select the actual app's own window, never another desktop application.
    def candidate():
        result = subprocess.run(
            ["xdotool", "search", "--onlyvisible", "--pid", str(window.pid)],
            env=env, capture_output=True, text=True, timeout=6
        )
        matches = []
        for window_id in result.stdout.splitlines():
            title = subprocess.run(["xdotool", "getwindowname", window_id],
                                   env=env, capture_output=True, text=True, timeout=6)
            if title.returncode == 0 and title.stdout.strip() == "Soulsteads Skillstore":
                matches.append(window_id)
        return matches[0] if len(matches) == 1 else None
    owned = wait(candidate, "expected one owned native Skillstore window")
    subprocess.run(["xdotool", "windowactivate", "--sync", owned],
                   env=env, check=True, timeout=6)
    assert subprocess.check_output(["xdotool", "getactivewindow"],
                                   env=env, text=True, timeout=6).strip() == owned
    return owned


def close_owned_window(window, env):
    activate_owned_window(window, env)
    subprocess.run(["xdotool", "key", "alt+F4"], env=env, check=True, timeout=6)
    assert window.wait(timeout=15) == 0, "native app must close normally"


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
    # Both binaries were explicitly installed under the private fixture scratch.
    # Use that controlled parent rather than default /tmp's writable ancestry.
    fixture_parent = native.parent.parent
    assert fixture_parent == headless.parent.parent and fixture_parent.stat().st_uid == os.getuid()
    assert fixture_parent.stat().st_mode & 0o077 == 0
    with tempfile.TemporaryDirectory(prefix="skillstore-native-qa-", dir=fixture_parent) as temporary:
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
        assert "Desktop mode: headless" in subprocess.check_output([headless, "--help"], env=env, text=True).splitlines()
        assert "Desktop mode: integrated" in subprocess.check_output([native, "--help"], env=env, text=True).splitlines()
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
                wait(lambda: visible(window, "Connect to your registry"), "native WebKit rendered the actual registry token form")
                assert window.poll() is None and server.poll() is None
                assert Path(f"/proc/{window.pid}/exe").resolve() == native.resolve()
                assert Path(f"/proc/{server.pid}/exe").resolve() == native.resolve()
                assert not sentinel.exists()
                # The only credential is a short-lived fixture token written
                # privately by the actual native CLI. Type it into the local
                # window without putting token bytes into process arguments or logs.
                field = wait(lambda: find_visible(window, "Skillstore access token",
                                                  (Atspi.Role.ENTRY, Atspi.Role.TEXT, Atspi.Role.PASSWORD_TEXT)),
                             "actual token input")
                owned_window = activate_owned_window(window, env)
                assert field.get_component_iface().grab_focus()
                assert subprocess.check_output(["xdotool", "getactivewindow"], env=env, text=True, timeout=6).strip() == owned_window
                token_input = root / "token-input"
                with token_input.open("xb") as stream:
                    stream.write(token.read_bytes().strip())
                token_input.chmod(0o600)
                try:
                    subprocess.run(["xdotool", "type", "--clearmodifiers", "--file", str(token_input)],
                                   env=env, check=True, stdout=subprocess.DEVNULL, timeout=10)
                    subprocess.run(["xdotool", "key", "Return"], env=env, check=True, stdout=subprocess.DEVNULL, timeout=6)
                finally:
                    token_input.unlink()
                wait(lambda: visible(window, "Disconnect") and visible(window, "Catalog release review"),
                     "actual reviewer token sign-in and role-specific catalog")
                assert window.poll() is None
                close_owned_window(window, env)
            assert server.poll() is None and responding()
            # The WebKit profile persists the scoped session selector and the
            # separate server cookie for the same local product and port.
            # Reopening must not require the original reviewer token again.
            with child(native, ["app", "--port", str(port)], env, root / "reopen.log") as window:
                wait(lambda: visible(window, "Disconnect") and visible(window, "Catalog release review"),
                     "same native profile restored the connected reviewer")
                assert not visible(window, "Connect to your registry")
                assert Path(f"/proc/{window.pid}/exe").resolve() == native.resolve()
                disconnect = wait(lambda: find_visible(window, "Disconnect", (Atspi.Role.PUSH_BUTTON,)),
                                  "actual native Disconnect button")
                assert Atspi.Action.do_action(disconnect, 0)
                def disconnected(window):
                    connect = find_visible(window, "Connect", (Atspi.Role.PUSH_BUTTON,))
                    field = find_visible(window, "Skillstore access token",
                                         (Atspi.Role.ENTRY, Atspi.Role.TEXT, Atspi.Role.PASSWORD_TEXT))
                    return (field is not None and visible(window, "Connect to your registry")
                            and connect is not None and connect.get_state_set().contains(Atspi.StateType.ENABLED)
                            and not visible(window, "Disconnect")
                            and not visible(window, "Disconnected in this tab. The registry could not confirm the session ended."))
                wait(lambda: disconnected(window), "reviewer disconnected and registry logout completed")
                close_owned_window(window, env)
            assert server.poll() is None and responding()
            with child(native, ["app", "--port", str(port)], env, root / "signed-out.log") as window:
                wait(lambda: disconnected(window),
                     "same native profile returned to the enabled disconnected token form")
                assert not visible(window, "Disconnect")
                assert not visible(window, "Catalog release review")
                assert Path(f"/proc/{window.pid}/exe").resolve() == native.resolve()
                close_owned_window(window, env)
            assert server.poll() is None and responding() and not sentinel.exists()
            print("Native Skillstore connected one disposable reviewer, closed normally, restored the same profile, disconnected, and reopened signed out. The original private registry stayed running.", flush=True)


if __name__ == "__main__":
    qualify(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
