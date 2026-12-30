"""Open the separately installed Skillstore native desktop application."""

import os
import socket
import subprocess
import time
import stat
import sys
from pathlib import Path

from .errors import UsageError

EXECUTABLE = "soulsteads-skillstore-desktop"


def _trusted_executable(candidate, uid):
    try:
        path = candidate.resolve(strict=True)
        info = path.stat()
        if (
            path.name != EXECUTABLE
            or not stat.S_ISREG(info.st_mode)
            or not info.st_mode & 0o111
            or info.st_mode & 0o022
            or info.st_uid not in (0, uid)
        ):
            return None
        for parent in path.parents:
            info = parent.stat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid not in (0, uid):
                return None
            if info.st_mode & 0o022 and not (info.st_uid == 0 and info.st_mode & stat.S_ISVTX):
                return None
        return path
    except (OSError, RuntimeError):
        return None


def launch(port, open_setup):
    if port is not None and not 1 <= port <= 65535:
        raise UsageError("Choose a nonzero local port.")
    if open_setup is not None and (not open_setup.is_absolute() or open_setup.name != "open-setup.html"):
        raise UsageError("Choose the absolute path to the private open-setup.html file.")
    if sys.platform != "linux":
        raise UsageError("Soulsteads product desktop apps are currently available on Linux.")

    directories = []
    invocation = Path(sys.argv[0])
    if invocation.is_absolute():
        directories.append(invocation.resolve().parent)
    home = Path(os.environ.get("HOME", ""))
    user_root = None
    if home.is_absolute() and home.parent != home and ".." not in home.parts:
        user_root = home / ".soulsteads"
        directories.append(user_root / "bin")

    target = next(
        (candidate for directory in directories
         if (candidate := _trusted_executable(directory / EXECUTABLE, os.geteuid())) is not None),
        None,
    )
    graphical = any(os.environ.get(variable) for variable in ("DISPLAY", "WAYLAND_DISPLAY"))
    preferred = user_root / "skillstore" / "desktop.port" if user_root is not None else None
    if port is None and (preferred is None or not os.path.lexists(preferred)):
        from .service import installed_user_web_port

        if user_root is None and "HOME" in os.environ:
            raise UsageError("Choose an absolute user home.")
        port = installed_user_web_port()

    if target is not None and graphical:
        arguments = [str(target)]
        if port is not None:
            arguments.extend(("--port", str(port)))
        if open_setup is not None:
            arguments.extend(("--open-setup", str(open_setup)))
        try:
            if subprocess.run(arguments, check=False).returncode == 0:
                return
        except OSError:
            pass
        print("The desktop app could not start. Checking the local web console.", file=sys.stderr)

    if port is None and preferred is not None:
        port = _read_preference(preferred)
    port = port or 8765
    _probe(port)
    print(f"Open the local console: http://127.0.0.1:{port}/")
    if open_setup is not None:
        raise UsageError("The private setup launcher still needs validation. Follow the product's private setup instructions.")


def _read_preference(path):
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except FileNotFoundError:
        return None
    except OSError as error:
        raise UsageError("Use a regular desktop.port file containing one valid port, or pass --port.") from error
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_uid not in (0, os.geteuid()) or info.st_size > 64:
            raise ValueError
        data = os.read(descriptor, 65).decode("ascii").strip()
        if not data or len(data) > 64 or not data.isascii() or not data.isdigit():
            raise ValueError
        port = int(data)
        if not 1 <= port <= 65535:
            raise ValueError
        return port
    except (OSError, UnicodeError, ValueError) as error:
        raise UsageError("Use a regular desktop.port file containing one valid port, or pass --port.") from error
    finally:
        os.close(descriptor)


def _probe(port):
    deadline = time.monotonic() + 3
    path = "/"
    for _ in range(5):
        try:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            with socket.create_connection(("127.0.0.1", port), timeout=remaining) as connection:
                connection.settimeout(remaining)
                connection.sendall(f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n".encode("ascii"))
                data = bytearray()
                while b"\r\n\r\n" not in data:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError
                    connection.settimeout(remaining)
                    chunk = connection.recv(1024)
                    if not chunk or len(data) + len(chunk) > 16384:
                        raise ValueError
                    data.extend(chunk)
        except OSError as error:
            raise UsageError("The local service is not running or is not reachable. Start it before opening the app.") from error
        except ValueError as error:
            raise UsageError("The local listener did not identify itself as Skillstore.") from error
        try:
            lines = bytes(data).split(b"\r\n\r\n", 1)[0].decode("ascii").split("\r\n")
            version, code, *_ = lines[0].split()
            if version not in ("HTTP/1.0", "HTTP/1.1"):
                raise ValueError
            status = int(code)
            fields = [line.split(":", 1) for line in lines[1:] if ":" in line]
            identities = [value.strip() for name, value in fields if name.lower() == "x-soulsteads-product"]
            if 200 <= status < 300 and identities == ["skillstore"]:
                return
            locations = [value.strip() for name, value in fields if name.lower() == "location"]
            if not 300 <= status < 400 or len(locations) != 1:
                raise ValueError
            path = locations[0]
            if (not path.startswith("/") or path.startswith("//")
                    or any(ord(char) <= 32 or ord(char) >= 127 or char == "\\" for char in path)):
                raise ValueError
        except (UnicodeError, ValueError) as error:
            raise UsageError("The local listener did not identify itself as Skillstore.") from error
    raise UsageError("The local listener did not identify itself as Skillstore.")
