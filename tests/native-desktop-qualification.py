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


def find_visible(window, text):
    desktop = Atspi.get_desktop(0)
    owned = process_tree(window.pid)
    # Only the accessibility application belonging to the actual owned app
    # or its renderer can supply a matching field.
    for index in range(desktop.get_child_count()):
        application = desktop.get_child_at_index(index)
        if application is not None and application.get_process_id() in owned:
            for node in nodes(application):
                if (node.get_name() == text and
                        node.get_state_set().contains(Atspi.StateType.SHOWING)):
                    return node
    return None


def visible(window, text):
    return find_visible(window, text) is not None


def report_memory(window):
    before = process_tree(window.pid)
    total = {"Rss": 0, "Pss": 0}
    missing = set()
    for pid in before:
        try:
            fields = {}
            for line in Path("/proc", str(pid), "smaps_rollup").read_text().splitlines():
                key, _, value = line.partition(":")
                if key in total:
                    fields[key] = int(value.split()[0])
            if fields.keys() != total.keys():
                missing.add(pid)
                continue
            for key in total:
                total[key] += fields[key]
        except (FileNotFoundError, PermissionError, ProcessLookupError):
            missing.add(pid)
    after = process_tree(window.pid)
    if missing or before != after:
        print(f"Idle native process-tree RSS/PSS unavailable: {len(before)} initial "
              f"processes, {len(missing)} unreadable, tree stability={before == after}.", flush=True)
    else:
        print(f"Measured idle native process tree ({len(before)} processes including renderer "
              f"descendants): RSS {total['Rss']} KiB, PSS {total['Pss']} KiB.", flush=True)


def activate_owned_window(window, env):
    # A disposable X11 window manager is present only in the hosted fixture.
    # Select the actual app's own window, never another desktop application.
    result = subprocess.check_output(
        ["xdotool", "search", "--onlyvisible", "--pid", str(window.pid)], env=env, text=True
    )
    ids = result.split()
    assert len(ids) == 1, "expected one owned native window"
    owned = ids[0]
    subprocess.run(["xdotool", "windowactivate", "--sync", owned], env=env, check=True)
    assert subprocess.check_output(["xdotool", "getactivewindow"], env=env, text=True).strip() == owned
    return owned


def close_owned_window(window, env):
    activate_owned_window(window, env)
    subprocess.run(["xdotool", "key", "alt+F4"], env=env, check=True)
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
                field = wait(lambda: find_visible(window, "Skillstore access token"), "actual token input")
                owned_window = activate_owned_window(window, env)
                assert field.get_component_iface().grab_focus()
                assert subprocess.check_output(["xdotool", "getactivewindow"], env=env, text=True).strip() == owned_window
                token_input = root / "token-input"
                with token_input.open("xb") as stream:
                    stream.write(token.read_bytes().strip())
                token_input.chmod(0o600)
                try:
                    subprocess.run(["xdotool", "type", "--clearmodifiers", "--file", str(token_input)],
                                   env=env, check=True, stdout=subprocess.DEVNULL)
                    subprocess.run(["xdotool", "key", "Return"], env=env, check=True, stdout=subprocess.DEVNULL)
                finally:
                    token_input.unlink()
                wait(lambda: visible(window, "Disconnect") and visible(window, "Catalog release review"),
                     "actual reviewer token sign-in and role-specific catalog")
                time.sleep(3)
                assert window.poll() is None
                report_memory(window)
                close_owned_window(window, env)
            assert server.poll() is None and responding()
            print("Actual Skillstore reviewer signed in through the same native executable; closing the window did not stop the existing registry.", flush=True)


if __name__ == "__main__":
    qualify(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
