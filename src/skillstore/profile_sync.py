"""One-pass Skillstore profile backup and reviewed updates.

Reuse the portable client's private journal and the installer's transaction
journal. Never need a running agent process, shell or plugin manager here.
"""
from __future__ import annotations

import base64
from collections import Counter
import importlib.util
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import sys

from . import package
from ._platform.platform_json_pairs import unique_object_pairs
from ._submit import rename_noreplace
from .errors import SkillstoreError, UsageError
from .install import Installation
from .sync_registry import ISSUES


def _adapter(runtime):
    here = Path(__file__).resolve().parent
    plugins = here / f"{runtime}_plugins"
    if here.parent.name == "src" and not plugins.is_dir():
        plugins = here.parents[1] / ("plugins" if runtime == "hermes" else "integrations/openclaw")
    return plugins / "skillstore-sync"


def _portable_client():
    # Only the portable helper is needed to run the CLI, without the host SDK.
    spec = importlib.util.spec_from_file_location("_skillstore_sync", _adapter("hermes") / "sync.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


sync = _portable_client()
SyncError = sync.SyncError
INVALID = "invalid-registry-receipt"
LOCAL = "local-check-failed"
MAX_BUNDLE_REPLY = 40 * 1024 * 1024
MAX_ENTRIES = 8192
MAX_SKILLS = 1024
SECRET = re.compile(rb"sks_[A-Za-z0-9_-]{32}")
SENSITIVE_NAMES = {"credentials.json", "secrets.json", "auth.json", "id_rsa", "id_ed25519"}


def _private(info):
    return info.st_uid == os.geteuid() and info.st_mode & 0o077 == 0


def _safe(info, private=False):
    # A group-friendly umask under an owner-only profile does not grant
    # traversal. Still reject writable-by-everyone entries and foreign owners.
    return info.st_uid == os.geteuid() and info.st_mode & (0o002 if private else 0o022) == 0


def _private_directory(path):
    with sync.open_directory(path) as directory:
        return _private(os.fstat(directory))


def export_plugin(runtime, destination):
    """Stage only the shipped adapter files. Never merge into a live plugin."""
    files = {
        "hermes": ["__init__.py", "plugin.yaml", "sync.py"],
        "openclaw": ["index.js", "openclaw.plugin.json", "package.json"],
    }[runtime]
    try:
        target = sync.absolute(destination)
    except SyncError:
        raise UsageError("choose an absolute destination without dot segments") from None
    with sync.open_directory(target.parent) as parent:
        if not _safe(os.fstat(parent), _private_directory(target.parent.parent)):
            raise UsageError("choose an owned parent directory without shared write access")
        stage = ".skillstore-plugin-" + secrets.token_hex(12)
        os.mkdir(stage, mode=0o700, dir_fd=parent)
        try:
            fd = os.open(stage, sync.DIRECTORY, dir_fd=parent)
            try:
                for name in files:
                    data = (_adapter(runtime) / name).read_bytes()
                    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
                    with os.fdopen(os.open(name, flags, 0o600, dir_fd=fd), "wb") as stream:
                        stream.write(data)
                        stream.flush()
                        os.fsync(stream.fileno())
                os.fsync(fd)
            finally:
                os.close(fd)
            rename_noreplace(parent, stage + "/", parent, target.name)
        except BaseException:
            shutil.rmtree(stage, dir_fd=parent)
            raise
        os.fsync(parent)
    return dict(runtime=runtime, directory=destination, files=files)


class Inventory:
    """Walk categories beneath one explicit skills root, without following links."""

    def __init__(self, config):
        self.entries = self.skipped = 0
        self.paths = {}
        self.bundled = set()
        skills = config["root"] / "skills"
        try:
            with sync.open_directory(config["root"]) as root:
                info = os.fstat(root)
                if not _safe(info, _private_directory(config["root"].parent)):
                    raise SyncError("unsafe-file")
                self.private = _private(info)
        except OSError:
            raise SyncError("unsafe-file") from None
        try:
            with sync.open_directory(skills) as directory:
                self.private = self.private or _private(os.fstat(directory))
                if config["scope"] == "hermes-profile":
                    try:
                        manifest, _ = sync.short_read(directory, ".bundled_manifest", sync.MAX_METADATA)
                    except FileNotFoundError:
                        pass
                    else:
                        self.bundled = {line.partition(":")[0].strip() for line in manifest.decode().splitlines()}
                try:
                    self._walk(directory, "")
                except OSError:
                    raise SyncError("unstable-file") from None
        except FileNotFoundError:
            pass
        except (OSError, UnicodeError):
            raise SyncError("unsafe-file") from None

    def safe_file(self, info):
        return _safe(info, self.private)

    def _walk(self, directory, prefix):
        before = os.fstat(directory)
        if not _safe(before, self.private):
            raise SyncError("unsafe-file")
        with os.scandir(directory) as entries:
            for entry in entries:
                self.entries += 1
                if self.entries > MAX_ENTRIES:
                    raise SyncError("inventory-limit")
                name = entry.name
                if name.startswith(".") or name == "__pycache__":
                    continue
                info = entry.stat(follow_symlinks=False)
                if stat.S_ISLNK(info.st_mode):
                    if sync.valid_name(name):
                        self.paths[name] = None
                    else:
                        self.skipped += 1
                elif stat.S_ISDIR(info.st_mode):
                    path = prefix + name
                    if not sync.valid_relative(path, 8):
                        self.skipped += 1
                        continue
                    child = os.open(name, sync.DIRECTORY, dir_fd=directory)
                    try:
                        if sync.file_stamp(os.fstat(child)) != sync.file_stamp(info):
                            raise SyncError("unstable-file")
                        try:
                            marker = os.stat("SKILL.md", dir_fd=child, follow_symlinks=False)
                        except FileNotFoundError:
                            self._walk(child, path + "/")
                        else:
                            if not sync.valid_name(name):
                                self.skipped += 1
                            else:
                                safe = stat.S_ISREG(marker.st_mode) and _safe(info, self.private) and name not in self.paths
                                self.paths[name] = path if safe else None
                    finally:
                        os.close(child)
                if len(self.paths) > MAX_SKILLS:
                    raise SyncError("inventory-limit")
        if sync.file_stamp(before) != sync.file_stamp(os.fstat(directory)):
            raise SyncError("unstable-file")


def _check_backup(relative, files, token=None):
    def sensitive(content):
        return (token is not None and token in content) or SECRET.search(content)

    if sensitive(relative.encode()) or any(
            sensitive(name.encode()) or sensitive(data) or name.split("/")[-1].lower() in SENSITIVE_NAMES
            for name, (data, _) in files.items()):
        raise SyncError("sensitive-content")


class ProfileClient(sync.Registry):
    """The same no-redirect credential handling for private and catalog RPCs."""

    def __init__(self, config):
        super().__init__(config)
        # Several hosts can queue writes together when a gateway starts.
        self.request_timeout = config["profile_sync"].get("request_timeout_secs", 10)
        self.location = config["registry"]
        self.config = config
        self.heads = {}

    def safe_file(self, info):
        return _safe(info, self.private)

    def load_heads(self):
        after = None
        while True:
            rows = self.call("list", owner=self.owner, **({"after_name": after} if after else {}))
            if not isinstance(rows, list) or len(rows) > 200 or len(self.heads) + len(rows) > MAX_ENTRIES:
                raise SyncError(INVALID)
            for row in rows:
                if (not isinstance(row, dict) or row.get("owner") != self.owner or not sync.valid_name(row.get("name"))
                        or (after and after >= row["name"]) or not sync.valid_revision(row.get("revision"))
                        or not row["revision"] or not sync.text_matches(sync.DIGEST, row.get("digest"))):
                    raise SyncError(INVALID)
                after = row["name"]
                self.heads[after] = row
            if len(rows) < 200:
                return

    def history(self, name, *, before_revision=None):
        if before_revision is not None or "resume" in self.config:
            return super().history(name, before_revision=before_revision)
        return [self.heads[name]] if name in self.heads else []

    def resume_path(self, name, ledger):
        if ledger and name in ledger["baseline"]:
            raise SyncError("discovery-baseline")
        inventory = Inventory(self.config)
        self.private = inventory.private
        if name in inventory.bundled or not inventory.paths.get(name):
            raise SyncError("resume-local-mismatch")
        return inventory.paths[name]

    def check_backup(self, relative, files):
        _check_backup(relative, files, self.headers["Authorization"].removeprefix("Bearer ").encode())

    @staticmethod
    def installed(_config, target, name):
        return Installation(target).is_installed(name)

    @staticmethod
    def validate_and_pack(name, files):
        try:
            package.require_valid(files, name)
            return base64.b64encode(package.pack(files)).decode("ascii")
        except SkillstoreError:
            raise SyncError("invalid-skill") from None

    def release(self, name, version=None):
        return self.request("release", sync.MAX_METADATA, name=name, **({"version": version} if version else {}))

    def package(self, name, version):
        result = self.request("package", MAX_BUNDLE_REPLY, name=name, version=version)
        return base64.b64decode(result["package_b64"], validate=True)

    def assigned(self, method, **params):
        return self.request(method, MAX_BUNDLE_REPLY, **params)

    def exchange(self, groups, heads):
        result = self.call("sync_exchange", owner=self.owner, groups=groups, heads=heads)
        limit = len(groups) * 32
        if (not isinstance(result, dict) or result.keys() != {"matched", "offers", "pending", "rejected"}
                or any(type(result[k]) is not int or not 0 <= result[k] <= limit for k in ("pending", "rejected"))
                or not isinstance(result["offers"], list) or len(result["offers"]) > limit
                or not isinstance(result["matched"], list) or any(g not in groups for g in result["matched"])
                or len(set(result["matched"])) != len(result["matched"])):
            raise SyncError(INVALID)
        seen = set()
        for offer in result["offers"]:
            if (not isinstance(offer, dict) or offer.keys() != {
                    "group", "id", "name", "revision", "digest", "version", "publisher", "generation"}
                    or offer["group"] not in result["matched"] or not sync.valid_name(offer["name"])
                    or offer["name"] in seen or not sync.text_matches(sync.DIGEST, offer["digest"])
                    or not sync.valid_revision(offer["revision"]) or not offer["revision"]
                    or not sync.text_matches(re.compile("selected-[0-9a-f]{32}"), offer["id"])
                    or not sync.text_matches(sync.OWNER, offer["publisher"]) or not offer["publisher"][0].isalnum()
                    or offer["publisher"] == self.owner
                    or not sync.text_matches(re.compile(r"[0-9a-f]{32}"), offer["generation"])
                    or offer["version"] != f'0.0.{offer["revision"]}-sync.g{offer["generation"]}'):
                raise SyncError(INVALID)
            seen.add(offer["name"])
        return result


def _backup(client, state, commit, state_fd, name, path):
    ledger = state.get("discovery")
    if ledger:
        if name in ledger["baseline"]:
            raise SyncError("discovery-baseline")
        if name in ledger["enrolled"]:
            if path != f"{ledger['directory']}/{name}":
                raise SyncError("discovery-path-mismatch")
            sync.verify_discovery_directory(client.config, ledger)
    initial = client.heads.get(name, {}).get("revision", 0)
    entry = state["skills"].get(name, dict(initial_revision=initial, revision=initial, digest=None, save=None, reviews={}))
    policy = {"expected_revision": entry["initial_revision"], "path": path}

    def save():
        state["skills"][name] = entry
        commit()

    try:
        return sync.reconcile_skill(client.config, client, name, policy, entry, save, state_fd, profile=client)
    except OSError:
        raise SyncError("invalid-skill") from None


def _previously_installed(previous, version, digest):
    return any(h["receipt"]["version"] == version and h["receipt"]["digest"] == digest for h in previous["history"])


def _commit_update(target, name, files, receipt, previous):
    try:
        target.sync_install(name, files, receipt, previous)
    except (SkillstoreError, OSError):
        raise SyncError("install-conflict") from None


def _catalog_update(client, target, name, previous, pinned):
    latest = client.release(name)
    version, digest = latest["version"], latest["digest"]
    if (latest["name"] != name or not sync.text_matches(sync.DIGEST, digest) or latest["status"] != "reviewed"
            or latest["review"]["digest_reviewed"] != digest or not sync.valid_version(version)):
        raise SyncError(INVALID)
    current = package.parse_version(previous["version"])
    candidate = package.parse_version(version)
    if candidate == current and digest != previous["digest"]:
        raise SyncError("remote-drift")
    if candidate <= current:
        return {"status": "unchanged"}
    if _previously_installed(previous, version, digest):
        raise SyncError("rollback-held")
    if pinned:
        raise SyncError("session-active")
    try:
        receipt, files = target.reviewed_package(client, name, version)
    except (SyncError, SkillstoreError, KeyError, ValueError, TypeError):
        raise SyncError("update-unconfirmed") from None
    if receipt["digest"] != digest or receipt["provenance"].get("type") == "assignment":
        raise SyncError(INVALID)
    _commit_update(target, name, files, receipt, previous)
    return {"status": "updated", "version": version}


def _group_source(receipt):
    """A revision is comparable only within its independently named publisher."""
    origin = receipt["provenance"]
    publisher, generation, revision = (origin.get(key) for key in ("publisher", "generation", "revision"))
    if (not sync.text_matches(sync.OWNER, publisher) or not publisher[0].isalnum()
            or not sync.text_matches(re.compile(r"[0-9a-f]{32}"), generation)
            or not sync.valid_revision(revision) or not revision
            or receipt["version"] != f"0.0.{revision}-sync.g{generation}"):
        raise SyncError("assignment-source-unknown")
    return publisher, revision


def _group_update(client, target, offer, previous, pinned):
    name, group = offer["name"], offer["group"]
    if previous:
        origin = previous["provenance"]
        if (previous["store"] != client.location or origin.get("type") != "assignment"
                or origin.get("group") != group or origin.get("recipient") != client.owner):
            raise SyncError("install-conflict")
        publisher, _ = _group_source(previous)
        if origin["generation"] == offer["generation"] and publisher != offer["publisher"]:
            raise SyncError(INVALID)
        if origin["id"] == offer["id"]:
            if (previous["version"] != offer["version"] or previous["digest"] != offer["digest"]
                    or publisher != offer["publisher"] or origin["generation"] != offer["generation"]):
                raise SyncError(INVALID)
            return {"status": "unchanged"}
        for record in [previous, *(item["receipt"] for item in previous["history"])]:
            source = record["provenance"]
            if (record["store"] != client.location or source.get("type") != "assignment"
                    or source.get("group") != group or source.get("recipient") != client.owner):
                continue
            retained_publisher, revision = _group_source(record)
            if (retained_publisher == offer["publisher"]
                    and (offer["revision"] < revision or (offer["revision"] == revision
                         and record["digest"] != offer["digest"]))):
                raise SyncError("rollback-held")
        if _previously_installed(previous, offer["version"], offer["digest"]):
            raise SyncError("rollback-held")
    if pinned:
        raise SyncError("session-active")
    try:
        receipt, files = target.assigned_package(client.assigned, client.location, name, offer["id"])
    except (SyncError, SkillstoreError, KeyError, ValueError, TypeError):
        raise SyncError("update-unconfirmed") from None
    if receipt["digest"] != offer["digest"] or receipt["version"] != offer["version"]:
        raise SyncError(INVALID)
    if offer not in client.exchange([group], {})["offers"]:
        raise SyncError("update-unconfirmed")
    receipt["provenance"].update(group=group, recipient=client.owner, revision=offer["revision"],
                                 publisher=offer["publisher"], generation=offer["generation"])
    _commit_update(target, name, files, receipt, previous)
    return {"status": "updated", "group": group, "version": offer["version"]}


def _outcome(fn, *args):
    try:
        return fn(*args)
    except sync.JournalWriteError:
        raise
    except SyncError as error:
        return {"status": str(error)}
    except (SkillstoreError, OSError, ValueError, TypeError, KeyError, AttributeError):
        return {"status": LOCAL}


def preview_backups(config):
    """Check local candidate files without a credential, journal, or registry."""
    policy = config.get("profile_sync", {})
    if not policy.get("backup") or "resume" in config:
        raise SyncError("invalid-config")
    inventory = Inventory(config)

    def inspect(name, relative):
        if not relative:
            raise SyncError("ambiguous-source")
        parent = sync.skill_parent(config, relative, installed=ProfileClient.installed)
        try:
            files = sync.capture(parent, name, profile=inventory)
            _check_backup(relative, files)
            package.require_valid(files, name)
        except (SkillstoreError, OSError):
            raise SyncError("invalid-skill") from None
        return dict(status="eligible", files=len(files), bytes=sum(len(data) for data, _ in files.values()))

    skills = {}
    skipped = inventory.skipped
    for name, relative in sorted(inventory.paths.items()):
        if not sync.profile_selects(policy, name) or name in inventory.bundled:
            skipped += 1
            continue
        result = _outcome(inspect, name, relative)
        if result["status"] == "managed-install":
            skipped += 1
        else:
            skills[name] = result
    eligible = sum(row["status"] == "eligible" for row in skills.values())
    return dict(status="preview", skills=skills,
                summary=dict(eligible=eligible, blocked=len(skills) - eligible, skipped=skipped))


def run_profile(config, state, commit, state_fd):
    mode = config["profile_sync"]
    backup, updates = mode.get("backup", False), mode.get("catalog_updates", False)
    groups = mode.get("groups", [])
    client = ProfileClient(config)
    if "resume" in config:
        # Adopt only the specified restore. Do not run a backup, exchange or report.
        return sync.resume_skill(config, state, commit, state_fd, profile=client)
    client.require_agent()
    if client.call("profile", owner=client.owner).get("owner") != client.owner:
        raise SyncError("permission-denied")
    # Bind the journal even when a new profile has no skills yet.
    if not os.path.lexists(config["state_dir"] / sync.STATE_FILENAME):
        commit()
    inventory = Inventory(config)
    client.private = inventory.private
    target = Installation(config["root"] / "skills")
    status = target.status(recover=False)
    pinned = bool(status["sessions"])
    removed = {item["name"] for item in status.get("removed", [])}
    installed, edited = {}, set()
    for row in status["installed"]:
        name = row["name"]
        if not sync.valid_name(name):
            raise SyncError(LOCAL)
        if row.pop("local") != "clean":
            edited.add(name)
        installed[name] = row
    skills, heads = {}, {}
    skipped = inventory.skipped
    filtered = set()

    def excluded(name):
        if sync.profile_selects(mode, name):
            return False
        filtered.add(name)
        return True

    if backup:
        client.load_heads()
        for name, path in sorted(inventory.paths.items()):
            if excluded(name):
                continue
            if name in inventory.bundled or name in installed:
                skipped += 1
                continue
            if path is None:
                skills[name] = {"status": "ambiguous-source"}
                continue
            result = _outcome(_backup, client, state, commit, state_fd, name, path)
            if result["status"] == "managed-install":
                skipped += 1
                continue
            if "revision" in result:
                heads[name] = result["revision"]
            skills[name] = result
    if updates:
        for name, previous in sorted(installed.items()):
            if previous["store"] != client.location or previous["provenance"].get("type") == "assignment":
                continue
            if excluded(name):
                continue
            skills[name] = ({"status": "local-edits"} if name in edited
                            else _outcome(_catalog_update, client, target, name, previous, pinned))
    plan = {"matched": [], "offers": [], "rejected": 0, "pending": 0}
    exchange = "checked"
    if groups:
        try:
            plan = client.exchange(groups, heads)
        except SyncError as error:
            exchange = str(error)
    confirmed = []
    for offer in plan["offers"]:
        name = offer["name"]
        if excluded(name):
            continue
        previous = installed.get(name)
        if name in edited:
            result = {"status": "local-edits"}
        elif name in removed:
            result = {"status": "uninstalled"}
        elif (name in inventory.bundled
              or (name in inventory.paths and (not previous or inventory.paths[name] != name))
              or sync.hermes_hub_install(config, name)):
            result = {"status": "install-conflict"}
        else:
            result = _outcome(_group_update, client, target, offer, previous, pinned)
        if result["status"] in ("updated", "unchanged"):
            confirmed.append(offer["id"])
        if name in skills:
            skills[name]["group_status"] = result["status"]
        else:
            skills[name] = result
    counts = {key: sum(item["status"] == key for item in skills.values())
              for key in ("saved", "updated", "unchanged")}
    # The host retains skill names and full results. Only recognized issue
    # codes with positive counts reach the directory.
    issues = Counter()
    for item in skills.values():
        for key in ("status", "group_status"):
            if key in item and item[key] not in counts:
                reason = item[key]
                issues[reason if reason in ISSUES else "other"] += 1
    unmatched = len(groups) - len(plan["matched"])
    if unmatched:
        issues["group-missing" if exchange == "checked" else "group-unavailable"] += unmatched
    if plan["rejected"]:
        issues["group-rejected"] += plan["rejected"]
    summary = dict(runtime=config["scope"], backup=backup, catalog_updates=updates, groups=groups,
                   **counts, blocked=sum(issues.values()), pending=plan["pending"])
    skipped += len(filtered)
    for selection in ("include", "exclude"):
        if selection in mode:
            summary["selection"] = selection
    if issues:
        summary["issues"] = dict(issues)
    if skipped:
        summary["skipped"] = skipped
    try:
        report = client.call("sync_report", owner=client.owner,
                             summary=dict(summary, confirmed=confirmed) if confirmed else summary)
        reported = isinstance(report, dict) and isinstance(report.get("reported_at"), str)
    except SyncError:
        reported = False
    return dict(skills=skills, summary=summary, skipped=skipped, reported=reported,
                groups=dict(matched=plan["matched"], rejected=plan["rejected"], status=exchange))


def main(*, preview=False):
    """Read one bounded request. Diagnostics must never include paths, file contents or credentials."""
    try:
        data = sys.stdin.buffer.read(sync.MAX_METADATA + 1)
        if len(data) > sync.MAX_METADATA:
            raise SyncError("invalid-config")
        try:
            request = json.loads(data, object_pairs_hook=unique_object_pairs)
            if isinstance(request, dict) and "preview" in request:
                if request.pop("preview") is not True:
                    raise SyncError("invalid-config")
                preview = True
            config = sync.parse_config(request, allow_profile=True)
        except (ValueError, TypeError, RecursionError):
            raise SyncError("invalid-config") from None
        print(json.dumps(preview_backups(config) if preview else sync.run(config, profile_handler=run_profile)))
        return 0
    except SyncError as error:
        if str(error) == "busy":
            print(json.dumps({"status": "busy"}))
            return 0
        print(str(error), file=sys.stderr)
    except (SkillstoreError, OSError, RecursionError, TypeError, ValueError, KeyError, AttributeError):
        print(LOCAL, file=sys.stderr)
    return 1
