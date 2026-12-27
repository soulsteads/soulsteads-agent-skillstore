"""Opt-in service definitions for a local Skillstore listener.

The installer writes a unit only.  It never initializes, opens, or starts the
registry, and leaves service manager actions to the operator.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
import json
from pathlib import Path
import plistlib
import pwd
import re
import shutil
import stat
import secrets
from sys import platform

from .errors import UsageError


UNIT_NAME = "soulsteads-agent-skillstore.service"
SYSTEM_UNIT_DIR = Path("/etc/systemd/system")
USER_UNIT_RELATIVE = Path("systemd/user")
LAUNCHD_LABEL = "org.soulsteads.skillstore"
LAUNCHD_SYSTEM_DIR = Path("/Library/LaunchDaemons")
_SERVICE_ACCOUNT = re.compile(r"[A-Za-z_][A-Za-z0-9_-]{0,31}\Z")


@dataclass(frozen=True)
class ServicePlan:
    """A rendered unit and the only path the installer may create."""

    path: Path
    unit: str


def _quoted(value: str) -> str:
    """Return one systemd ExecStart argument without invoking a shell."""
    if not value or any(ord(character) < 32 or ord(character) == 127 for character in value):
        raise UsageError("service arguments must be non-empty printable paths")
    return '"' + (value.replace("\\", "\\\\").replace('"', '\\"')
                   .replace("$", "$$").replace("%", "%%")) + '"'


SYSTEM_LISTENER_CONFIG = Path("/etc/soulsteads/skillstore/listener.json")
_MAX_MANIFEST_BYTES = 4096


def _manifest_registry(data: bytes) -> str:
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("duplicate key")
            result[key] = value
        return result

    try:
        value = json.loads(data.decode("utf-8"), object_pairs_hook=pairs)
        if (not isinstance(value, dict) or set(value) != {"version", "registry"}
                or type(value["version"]) is not int or value["version"] != 1
                or not isinstance(value["registry"], str)):
            raise ValueError("invalid manifest")
        registry = value["registry"]
        registry.encode("utf-8")
        if not Path(registry).is_absolute() or any(ord(c) < 32 or ord(c) == 127 for c in registry):
            raise ValueError("invalid registry")
        return registry
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise UsageError("listener manifest must be version 1 JSON with only an absolute registry path") from exc


def _manifest_dir_flags() -> int:
    # Linux O_PATH does not require read/list permission on a shared 0711
    # ancestor. Other systems keep the existing fail-closed read-only open.
    return getattr(os, "O_PATH", os.O_RDONLY) | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


def _open_manifest_directory(name: str, parent: int | None = None) -> int:
    flags = _manifest_dir_flags()
    fd = os.open(name, flags, dir_fd=parent)
    try:
        # O_PATH alone does not require target search permission. Relative
        # dot lookup does; compare retained identity without listing.
        searched = os.open(".", flags, dir_fd=fd)
        try:
            before, after = os.fstat(fd), os.fstat(searched)
            def identity(info):
                return (info.st_dev, info.st_ino, info.st_uid, info.st_gid, info.st_mode)
            if identity(before) != identity(after):
                raise UsageError("listener manifest directory changed during admission")
        finally:
            os.close(searched)
        return fd
    except BaseException:
        os.close(fd)
        raise


def _read_system_manifest(path: Path) -> str:
    """Read a small administrator-owned regular file through trusted descriptors."""
    # Darwin's standard /etc is a platform-owned alias, not a caller override.
    if platform == "darwin" and path == SYSTEM_LISTENER_CONFIG:
        path = Path("/private/etc/soulsteads/skillstore/listener.json")
    if not path.is_absolute() or ".." in path.parts or not path.name:
        raise UsageError("listener manifest must be an absolute path without '..'")
    fd = None
    try:
        fd = _open_manifest_directory("/")
        root_info = os.fstat(fd)
        if root_info.st_uid != 0 or root_info.st_mode & 0o022:
            raise UsageError("listener manifest directories must be root-owned and not group/world writable")
        for component in path.parts[1:-1]:
            child = _open_manifest_directory(component, fd)
            os.close(fd)
            fd = child
            info = os.fstat(fd)
            if info.st_uid != 0 or info.st_mode & 0o022:
                raise UsageError("listener manifest directories must be root-owned and not group/world writable")
        file_fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(file_fd, "rb") as manifest:
            info = os.fstat(manifest.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
                    or info.st_mode & 0o022 or info.st_size > _MAX_MANIFEST_BYTES):
                raise UsageError("listener manifest must be a small root-owned regular file, not group/world writable")
            data = manifest.read(_MAX_MANIFEST_BYTES + 1)
            if len(data) > _MAX_MANIFEST_BYTES:
                raise UsageError("listener manifest exceeds 4096 bytes")
            return _manifest_registry(data)
    except OSError as exc:
        raise UsageError("cannot open root-owned listener manifest; provision it first, use administrator dry-run if required, or use explicit --store") from exc
    finally:
        if fd is not None:
            os.close(fd)


def select_registry(store: str | None, scope: str, listener_config: str | None) -> str | None:
    if listener_config is not None:
        if scope != "system":
            raise UsageError("--listener-config requires --system")
        if store is not None:
            raise UsageError("--listener-config conflicts with --store or SKILLSTORE_STORE")
        return _read_system_manifest(Path(listener_config))
    if scope == "system" and store is None:
        return _read_system_manifest(SYSTEM_LISTENER_CONFIG)
    return store


def _store_path(raw: str | None) -> Path:
    if not raw:
        raise UsageError("service install requires an explicit absolute --store path")
    path = Path(raw)
    if not path.is_absolute():
        raise UsageError("service --store path must be absolute")
    try:
        metadata = path.lstat()
    except OSError as exc:
        raise UsageError("service --store path must be an existing directory") from exc
    if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISDIR(metadata.st_mode):
        raise UsageError("service --store path must be an existing directory, not a symlink")
    return path.resolve(strict=True)


def _launcher(raw: str) -> Path:
    path = Path(raw)
    if not path.is_absolute():
        raise UsageError("installed service launcher must be an absolute path")
    try:
        target = path.resolve(strict=True)
        metadata = target.stat()
    except OSError as exc:
        raise UsageError("installed service launcher is unavailable") from exc
    if not stat.S_ISREG(metadata.st_mode) or not os.access(target, os.X_OK):
        raise UsageError("installed service launcher must be an executable regular file")
    return target


def invoked_executable(argv0: str) -> Path:
    """Resolve the installed console script, including uv's symlinked shim."""
    candidate = Path(argv0)
    if not candidate.is_absolute():
        if candidate.parent != Path("."):
            raise UsageError("service install must not use a relative launcher path")
        located = shutil.which(argv0)
        if located is None:
            raise UsageError("installed service launcher is unavailable on PATH")
        candidate = Path(located)
    return _launcher(str(candidate))


def _service_account(account: str | None) -> str:
    if not account:
        raise UsageError("system service install requires --run-as NON_ROOT_USER")
    if not _SERVICE_ACCOUNT.fullmatch(account):
        raise UsageError("--run-as must be a local account name")
    try:
        entry = pwd.getpwnam(account)
    except KeyError as exc:
        raise UsageError("--run-as must name an existing local account") from exc
    if entry.pw_uid == 0:
        raise UsageError("system service install requires a non-root --run-as account")
    return account


def _user_unit_dir(config_home: str | None) -> Path:
    raw = config_home or os.environ.get("XDG_CONFIG_HOME")
    if raw is None:
        raw = str(Path.home() / ".config")
    path = Path(raw)
    if not path.is_absolute():
        raise UsageError("XDG_CONFIG_HOME must be absolute for service install")
    return path / USER_UNIT_RELATIVE


def _listener_args(store: Path, launcher: Path) -> list[str]:
    return [str(value) for value in (
        launcher, "--store", store, "serve", "--host", "127.0.0.1", "--port", "8765", "--private-read",
    )]


def _unit(store: Path, launcher: Path, scope: str, run_as: str | None) -> str:
    command = " ".join(_quoted(value) for value in _listener_args(store, launcher))
    lines = [
        "[Unit]",
        "Description=Soulsteads Agent Skillstore private registry listener",
        "After=network.target",
        "",
        "[Service]",
        "Type=simple",
    ]
    if scope == "system":
        lines.append(f"User={run_as}")
    lines.extend((
        f"ExecStart={command}",
        "Restart=on-failure",
        "RestartSec=5s",
        "NoNewPrivileges=true",
        "PrivateTmp=true",
        "",
        "[Install]",
        "WantedBy=" + ("multi-user.target" if scope == "system" else "default.target"),
        "",
    ))
    return "\n".join(lines)


def _launch_agent(store: Path, launcher: Path, run_as: str | None) -> str:
    arguments = _listener_args(store, launcher)
    if any(ord(ch) < 32 or ord(ch) == 127 for value in arguments for ch in value):
        raise UsageError("service arguments must be non-empty printable paths")
    job = {
        "Label": LAUNCHD_LABEL,
        "ProgramArguments": arguments,
        "Umask": 0o077,
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},
    }
    if run_as is not None:
        job["UserName"] = run_as
    try:
        return plistlib.dumps(job).decode("utf-8")
    except (ValueError, UnicodeError) as exc:
        raise UsageError("service arguments must be representable in a launchd plist") from exc


def plan_install(store: str | None, scope: str, run_as: str | None, executable: str,
                 config_home: str | None = None) -> ServicePlan:
    """Validate inert inputs and render the local service definition."""
    registry = _store_path(store)
    launcher = _launcher(executable)
    if scope == "user":
        if run_as is not None:
            raise UsageError("--run-as is only valid with --system")
        directory = Path.home() / "Library/LaunchAgents" if platform == "darwin" else _user_unit_dir(config_home)
    elif scope == "system":
        run_as = _service_account(run_as)
        directory = LAUNCHD_SYSTEM_DIR if platform == "darwin" else SYSTEM_UNIT_DIR
    else:
        raise UsageError("service scope must be user or system")
    if platform == "darwin":
        return ServicePlan(path=directory / f"{LAUNCHD_LABEL}.plist",
                           unit=_launch_agent(registry, launcher, run_as))
    return ServicePlan(path=directory / UNIT_NAME, unit=_unit(registry, launcher, scope, run_as))


def _open_destination_directory(path: Path) -> int:
    """Open or create an absolute directory one non-symlink component at a time."""
    path = Path(os.path.abspath(path))
    if not path.is_absolute():
        raise UsageError("service unit destination must be absolute")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    directory_fd = os.open(path.anchor, flags)
    try:
        for component in path.parts[1:]:
            try:
                child_fd = os.open(component, flags, dir_fd=directory_fd)
            except FileNotFoundError:
                try:
                    os.mkdir(component, mode=0o700, dir_fd=directory_fd)
                except FileExistsError:
                    pass
                child_fd = os.open(component, flags, dir_fd=directory_fd)
            except OSError as exc:
                raise UsageError("service unit destination must not traverse symlinks or non-directories") from exc
            os.close(directory_fd)
            directory_fd = child_fd
        return directory_fd
    except BaseException:
        os.close(directory_fd)
        raise


def _write_new(path: Path, content: str) -> None:
    """Publish a fully synced unit without replacing a file or following a path link."""
    parent_fd = _open_destination_directory(path.parent)
    temporary_name = f".{path.name}.{secrets.token_hex(16)}.tmp"
    temporary_created = False
    try:
        fd = os.open(temporary_name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent_fd)
        temporary_created = True
        try:
            before = os.fstat(fd)
            if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
                raise UsageError("refusing non-regular service unit destination")
            data = content.encode("utf-8")
            total = 0
            while total < len(data):
                total += os.write(fd, data[total:])
            os.fsync(fd)
        finally:
            os.close(fd)
        try:
            os.link(temporary_name, path.name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd,
                    follow_symlinks=False)
        except FileExistsError as exc:
            raise UsageError("service unit already exists; refusing to overwrite it") from exc
        os.unlink(temporary_name, dir_fd=parent_fd)
        temporary_created = False
        os.fsync(parent_fd)
    finally:
        if temporary_created:
            os.unlink(temporary_name, dir_fd=parent_fd)
        os.close(parent_fd)


def _require_write_privileges(scope: str) -> None:
    """Keep real system and user writes in the appropriate privilege domain."""
    euid = os.geteuid()
    if scope == "system" and euid != 0:
        raise UsageError("system service installation must be run as root")
    if scope == "user" and euid == 0:
        raise UsageError("user service installation must not run as root")


def install(store: str | None, scope: str, run_as: str | None, executable: str,
            config_home: str | None = None, dry_run: bool = False) -> ServicePlan:
    plan = plan_install(store, scope, run_as, executable, config_home)
    if not dry_run:
        _require_write_privileges(scope)
        _write_new(plan.path, plan.unit)
    return plan
