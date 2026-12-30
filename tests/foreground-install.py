"""Exercise the published Linux install through a terminal and a systemd fixture."""

import errno
import os
import pty
import select
import signal
import socket
import tempfile
import time
import urllib.request
from pathlib import Path

INSTALLER = Path(__file__).resolve().parents[1] / "install.sh"


def check_install(reply):
    with tempfile.TemporaryDirectory(prefix=".skillstore-start-", dir=Path.home()) as scratch:
        home = Path(scratch)
        manager = home / "systemctl"
        manager.write_text("""#!/bin/bash
set -eu
case "$*" in
  "--user show-environment"|"--user daemon-reload"|"--user is-active --quiet "*) exit 0 ;;
  "--user cat "*) exit 1 ;;
  "--user enable --now soulsteads-agent-skillstore.service")
    touch "$HOME/service-started"
    root="$HOME/.soulsteads/skillstore"
    "$root/venv/bin/soulsteads-skillstore" --store "$root/registry" serve \
      --host 127.0.0.1 --port 8765 --private-read </dev/null &
    ;;
  *) exit 2 ;;
esac
""")
        manager.chmod(0o700)
        with socket.create_server(("127.0.0.1", 8765)):
            pass
        pid, tty = pty.fork()
        if pid == 0:
            env = {
                **os.environ,
                "HOME": scratch,
                "PATH": f"{home}:{os.environ['PATH']}",
                "TMPDIR": scratch,
                "XDG_CONFIG_HOME": str(home / ".config"),
            }
            os.execve("/bin/bash", ["bash", "-c", 'cat "$1" | bash', "_", INSTALLER], env)
        output = b""
        answered = ready = False
        deadline = time.monotonic() + 90
        try:
            while time.monotonic() < deadline:
                if select.select([tty], [], [], 0.1)[0]:
                    try:
                        chunk = os.read(tty, 4096)
                    except OSError as error:
                        if error.errno != errno.EIO:
                            raise
                        break
                    if not chunk:
                        break
                    output += chunk
                    if not answered and b"[Y/n]" in output:
                        os.write(tty, reply + b"\n")
                        answered = True
                if answered:
                    try:
                        with urllib.request.urlopen("http://127.0.0.1:8765/", timeout=1) as response:
                            ready = response.status == 200 and bool(response.read())
                    except OSError:
                        continue
                    marker = b"registry is ready" if not reply else b"Press Ctrl+C"
                    if ready and marker in output:
                        break
            assert answered and ready and b"http://127.0.0.1:8765/" in output, "Catalog did not start"
            unit = home / ".config/systemd/user/soulsteads-agent-skillstore.service"
            assert unit.exists() == (not reply)
            assert (home / "service-started").exists() == (not reply)
            for token in ("local-agent.token", "local-reviewer.token"):
                assert (home / ".soulsteads/skillstore" / token).stat().st_mode & 0o777 == 0o600
        finally:
            try:
                os.killpg(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            os.close(tty)
            os.waitpid(pid, 0)


if __name__ == "__main__":
    check_install(b"n")
    check_install(b"")
    print("Published Skillstore catalog passed foreground and default-service startup.")
