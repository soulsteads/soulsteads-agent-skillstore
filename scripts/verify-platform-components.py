#!/usr/bin/env python3
"""Consumer acceptance: verify pinned Platform Python and UI bundles and package payloads.

The canonical Platform exporter verifies the complete reviewed source bundle.
This product check is intentionally limited to the expected component names,
independent manifest pin, and exact source/build artifact bytes; never downloads
or executes a component to verify it.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import tarfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
SOURCE_PACKAGE = "src/skillstore"
WHEEL_PACKAGE = "skillstore"
COMPONENTS = {
    "python-json-pairs": "platform_json_pairs.py",
    "python-debian-version": "platform_debian_version.py",
}
WEB_ASSETS = ("app.css", "app.js", "library.js", "agents.js", "sync-issues.json", "favicon.svg", "index.html")
MAX_BYTES = 1024 * 1024


def check(condition):
    if not condition:
        raise ValueError("Platform component verification refused")


def source_bytes(path):
    # Consumer source roots are trusted checkout paths; refuse linked or
    # nonregular files and observe an unchanged bounded file while reading.
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as stream:
        before = os.fstat(stream.fileno())
        check(stat.S_ISREG(before.st_mode) and before.st_nlink == 1 and 0 < before.st_size <= MAX_BYTES)
        data = stream.read(MAX_BYTES + 1)
        after = os.fstat(stream.fileno())
    identity = lambda info: (info.st_dev, info.st_ino, info.st_mode, info.st_nlink, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
    check(len(data) == before.st_size and identity(before) == identity(after) == identity(path.lstat()))
    return data


def verify_source(root=ROOT):
    pin_bytes = source_bytes(root / "platform-components.pin.json")
    pin = json.loads(pin_bytes)
    check(set(pin) == {"schema_version", "repository", "source_commit", "manifest_sha256", "exporter_commit"}
          and type(pin["schema_version"]) is int and pin["schema_version"] == 1
          and pin["repository"] == "https://github.com/soulsteads/soulsteads-platform"
          and re.fullmatch("[0-9a-f]{40}", pin["source_commit"]) is not None
          and re.fullmatch("[0-9a-f]{40}", pin["exporter_commit"]) is not None
          and re.fullmatch("[0-9a-f]{64}", pin["manifest_sha256"]) is not None)
    directory = root / SOURCE_PACKAGE / "_platform"
    check(directory.is_dir() and not directory.is_symlink())
    expected = {"components.json", *COMPONENTS.values()}
    # Ignore interpreter caches, not other generated source or hidden files.
    # The canonical export itself never contains or permits extra entries.
    check({entry.name for entry in directory.iterdir() if entry.name != "__pycache__"} == expected)
    manifest_bytes = source_bytes(directory / "components.json")
    check(hashlib.sha256(manifest_bytes).hexdigest() == pin["manifest_sha256"])
    manifest = json.loads(manifest_bytes)
    check(manifest["schema_version"] == 1 and manifest["source_commit"] == pin["source_commit"]
          and manifest["repository"] == pin["repository"] and set(manifest["components"]) == set(COMPONENTS))
    payloads = {"components.json": manifest_bytes}
    for component, name in COMPONENTS.items():
        metadata = manifest["components"][component]
        check(metadata["file"] == name and metadata["source"] == f"tooling/{name}")
        payload = source_bytes(directory / name)
        check(len(payload) == metadata["bytes"] and hashlib.sha256(payload).hexdigest() == metadata["sha256"])
        payloads[name] = payload
    return payloads, pin_bytes


def verify_theme_source(pin_bytes, root=ROOT):
    directory = root / SOURCE_PACKAGE / "web_assets"
    bundle = directory / "platform-ui"
    check(directory.is_dir() and not directory.is_symlink()
          and {entry.name for entry in directory.iterdir()} == {*WEB_ASSETS, "platform-ui"}
          and bundle.is_dir() and not bundle.is_symlink()
          and {entry.name for entry in bundle.iterdir()} == {"components.json", "theme.css"})
    names = ("platform-ui/components.json", "platform-ui/theme.css")
    payloads = {name: source_bytes(directory / name) for name in names}
    check(hashlib.sha256(payloads[names[0]]).hexdigest() ==
          "43f24a7bc11b045c7190e79f631cfcae7b6d33412ba76313a85409e7abcc630a")
    manifest = json.loads(payloads[names[0]])
    pin = json.loads(pin_bytes)
    theme = payloads[names[1]]
    check(manifest == {
        "schema_version": 1, "repository": pin["repository"],
        "source_commit": pin["source_commit"],
        "components": {"ui-theme": {"file": "theme.css", "source": "ui/theme.css",
                                      "bytes": len(theme), "sha256": hashlib.sha256(theme).hexdigest()}},
    })
    return {**payloads, **{name: source_bytes(directory / name) for name in WEB_ASSETS}}


def sync_queries(root=ROOT):
    directory = root / SOURCE_PACKAGE / "sync_sql"
    names = ("confirmations.sql", "directory.sql", "offers.sql", "progress.sql", "schema.sql", "withdraw.sql")
    check(directory.is_dir() and not directory.is_symlink()
          and {entry.name for entry in directory.iterdir()} == set(names))
    return {name: source_bytes(directory / name) for name in names}


def plugin_paths(prefix):
    if prefix == WHEEL_PACKAGE:
        return (f"{prefix}/hermes_plugins/skillstore-sync", f"{prefix}/openclaw_plugins/skillstore-sync")
    return ("plugins/skillstore-sync", "integrations/openclaw/skillstore-sync")


def sync_plugins(prefix, root=ROOT):
    files = {}
    for source, target, names in zip(
        plugin_paths(SOURCE_PACKAGE), plugin_paths(prefix),
        (("__init__.py", "plugin.yaml", "sync.py"), ("index.js", "openclaw.plugin.json", "package.json")),
    ):
        folder = root / source
        check(folder.is_dir() and not folder.is_symlink())
        for name in names:
            files[f"{target}/{name}"] = source_bytes(folder / name)
    return files


def expected_package(prefix, payloads, theme):
    return {**{f"{prefix}/_platform/{name}": data for name, data in payloads.items()},
            **{f"{prefix}/web_assets/{name}": data for name, data in theme.items()},
            **{f"{prefix}/sync_sql/{name}": data for name, data in sync_queries().items()},
            **sync_plugins(prefix)}


def is_component_member(name, prefix):
    return (name.startswith(f"{prefix}/_platform/")
            or name.startswith(f"{prefix}/web_assets/")
            or name.startswith(f"{prefix}/sync_sql/")
            or any(name.startswith(folder + "/") for folder in plugin_paths(prefix)))


def verify_wheel(path, payloads, theme):
    with zipfile.ZipFile(path) as archive:
        check(not any(PurePosixPath(info.filename).parts[:1] in {("platform",), (".gitmodules",), (".git",)}
                      for info in archive.infolist()))
        expected = expected_package(WHEEL_PACKAGE, payloads, theme)
        members = [info for info in archive.infolist()
                   if is_component_member(info.filename, WHEEL_PACKAGE) and not info.is_dir()]
        check(len(members) == len(expected) and {info.filename for info in members} == set(expected))
        for info in members:
            data = expected[info.filename]
            check(stat.S_IFMT(info.external_attr >> 16) in (0, stat.S_IFREG) and info.file_size == len(data))
            check(archive.read(info) == data)


def verify_sdist(path, payloads, pin_bytes, theme):
    with tarfile.open(path, "r:gz") as archive:
        expected = expected_package(SOURCE_PACKAGE, payloads, theme)
        expected["platform-components.pin.json"] = pin_bytes
        found = {}
        for info in archive:
            parts = PurePosixPath(info.name).parts
            check(parts[1:2] not in {("platform",), (".gitmodules",), (".git",)})
            suffix = "/".join(parts[1:])
            if suffix not in expected:
                check(not is_component_member(suffix, SOURCE_PACKAGE))
                continue
            check(parts and parts[0] not in ("", ".", "..", "/") and suffix not in found and info.isfile() and info.size == len(expected[suffix]))
            stream = archive.extractfile(info)
            check(stream is not None and stream.read(len(expected[suffix]) + 1) == expected[suffix])
            found[suffix] = parts[0]
        check(set(found) == set(expected) and len(set(found.values())) == 1)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel", type=Path)
    parser.add_argument("--sdist", type=Path)
    args = parser.parse_args()
    try:
        payloads, pin = verify_source()
        theme = verify_theme_source(pin)
        sync_queries()
        sync_plugins(SOURCE_PACKAGE)
        if args.wheel is not None:
            verify_wheel(args.wheel, payloads, theme)
        if args.sdist is not None:
            verify_sdist(args.sdist, payloads, pin, theme)
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile, tarfile.TarError):
        raise SystemExit("Platform component verification refused.") from None
    print("Verified pinned Platform component source and requested artifacts.")


if __name__ == "__main__":
    main()
