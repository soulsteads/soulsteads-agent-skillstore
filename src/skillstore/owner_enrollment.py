"""Opt-in local browser enrollment bound to one existing human registry grant."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import stat
import tempfile
import threading
import time
from dataclasses import asdict
from pathlib import Path

from .agent_library import actor_id
from .errors import SkillstoreError, UsageError
from .manager_launch import (
    Access,
    BrowserRejection,
    BrowserSession,
    RegistryBrowserSessions,
    CONNECT_PATH,
    RPC_PATH,
    LOGOUT_PATH,
    SECRET,
    SESSION_LIMIT,
    SESSION_TTL,
    _trusted_parent,
    exact_header,
    read_body,
    signed_out,
)
from .server import HTTP_STATUS, MAX_BODY, _hash, load_tokens

PREFIX = "/login/owner/"
ENROLL = PREFIX + "enroll"
LOGIN = PREFIX + "login"
REVIEWERS = PREFIX + "session/reviewers"
SESSION_PATHS = {
    PREFIX + "session/connect": CONNECT_PATH,
    PREFIX + "session/rpc": RPC_PATH,
    PREFIX + "session/logout": LOGOUT_PATH,
}
CODE_TTL = 30 * 60
KDF_ITERATIONS = 600_000


def _path(directory):
    parent = Path(directory)
    if (
        not parent.is_absolute()
        or str(parent) != str(directory)
        or ".." in parent.parts
    ):
        raise UsageError(
            "Browser owner directory must be an explicit canonical absolute path"
        )
    path = parent / "owner.json"
    try:
        _trusted_parent(path)
    except (OSError, ValueError) as exc:
        raise UsageError(
            "Browser owner directory must be private and owned by the service user"
        ) from exc
    return path


def _owner_access(**fields):
    # Owner records bind human grants only, for which review equals membership.
    return Access(**fields, reviewer=fields['review'])


def _owner_grant(access):
    fields = asdict(access)
    del fields['reviewer']
    return fields


def _read(path):
    _trusted_parent(path)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or stat.S_IMODE(info.st_mode) != 0o600
            or info.st_uid != os.geteuid()
            or info.st_nlink != 1
        ):
            raise ValueError("Invalid private owner record")
        data = stream.read(4097)
    if len(data) > 4096:
        raise ValueError("Invalid private owner record")
    record = json.loads(data)
    if (
        not isinstance(record, dict)
        or record.get("version") != 1
        or record.get("mode") not in ("pending", "account")
        or not isinstance(record.get("store_id"), str)
    ):
        raise ValueError("Invalid private owner record")
    access = _owner_access(**record["access"])
    if (
        access.kind != "human"
        or not re.fullmatch(r"[a-f0-9]{64}", access.key_digest)
        or not isinstance(access.actor, str)
        or not access.actor
        or any(
            type(a) is not bool
            for a in (access.tracked_operator, access.review, access.self_review)
        )
    ):
        raise ValueError("Invalid private owner record")
    keys = set(record)
    if "operator" in record:
        if record["operator"] is not True or not _operator_access(access):
            raise ValueError("Invalid private owner record")
        keys.remove("operator")
    if record["mode"] == "pending":
        if (
            keys
            != {"version", "mode", "store_id", "access", "digest", "issued", "expires"}
            or not re.fullmatch(r"[a-f0-9]{64}", record["digest"])
            or type(record["issued"]) is not int
            or type(record["expires"]) is not int
            or record["expires"] - record["issued"] != CODE_TTL
        ):
            raise ValueError("Invalid private owner record")
    else:
        if (
            keys
            != {"version", "mode", "store_id", "access", "username", "salt", "verifier"}
            or not _username(record["username"])
            or (record.get("operator") and record["username"] != access.actor)
            or not re.fullmatch(r"[a-f0-9]{32}", record["salt"])
            or not re.fullmatch(r"[a-f0-9]{64}", record["verifier"])
        ):
            raise ValueError("Invalid private owner record")
    return record


def _write(path, previous, record):
    if _read(path) != previous:
        raise ValueError("Private owner record changed")
    fd, temporary = tempfile.mkstemp(prefix=".owner-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as out:
            os.fchmod(out.fileno(), 0o600)
            out.write(json.dumps(record, separators=(",", ":")).encode())
            out.flush()
            os.fsync(out.fileno())
        if previous is None:
            os.link(temporary, path)  # no-clobber publication
            os.unlink(temporary)
        else:
            os.replace(temporary, path)
        fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        if _read(path) != record:
            raise ValueError("Private owner record publication not confirmed")
    finally:
        Path(temporary).unlink(missing_ok=True)


def _username(value):
    return isinstance(value, str) and bool(
        re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", value)
    )


def _operator_access(access):
    return access.kind == "human" and access.tracked_operator and access.review and _username(access.actor)


def _password(value):
    return (
        isinstance(value, str)
        and 15 <= len(value)
        and len(value.encode()) <= 512
        and not any(ord(c) < 32 or ord(c) == 127 for c in value)
    )


def _verifier(password, salt):
    return hashlib.pbkdf2_hmac(
        "sha256", password.encode(), bytes.fromhex(salt), KDF_ITERATIONS
    ).hex()


def _unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate field")
    return fields


def _reviewer_snapshot(reviewers):
    return {"reviewers": reviewers, "expected": _hash(json.dumps(reviewers, separators=(",", ":")))}


class OwnerBrowser(RegistryBrowserSessions):
    browser_paths = frozenset({ENROLL, LOGIN, REVIEWERS, *SESSION_PATHS})

    def __init__(self, store, directory, authority):
        self.store, self.path, self.authority = store, _path(directory), authority
        self.dashboard_origin = "http://" + authority
        self.cookie_name = "soulsteads_skillstore_owner_" + authority.split(":")[1]
        self.sessions = {}
        self.workers = threading.BoundedSemaphore(2)
        self.rate_lock = threading.Lock()
        self.attempts, self.last_refill = 8, time.monotonic()
        initial = self.state()
        if initial is None:
            raise UsageError(
                "Prepare browser owner enrollment locally before starting the listener"
            )
        self.account_record = initial if initial["mode"] == "account" else None

    def state(self):
        state = _read(self.path)
        if state is not None and state["store_id"] != self.store.config()["store_id"]:
            raise UsageError("Browser owner enrollment belongs to another registry")
        return state

    def available(self):
        # Shared browser authority calls this while holding the registry lock.
        # Once a bound record/grant is observed invalid, discard all existing
        # owner sessions rather than allowing them to resume on later restore.
        valid = False
        try:
            state = self.state()
            if (
                state is not None
                and state["mode"] == "account"
                and state == self.account_record
            ):
                access = _owner_access(**state["access"])
                valid = self.current_access(access.key_digest) == access
        except (ValueError, OSError, TypeError, KeyError, SkillstoreError):
            pass
        if not valid:
            self.sessions.clear()
        return valid

    def advertised(self, request):
        if not exact_header(request.headers, "Host", self.authority):
            return None
        try:
            state = self.state()
            return None if state is None else state["mode"]
        except (ValueError, OSError, TypeError, KeyError, SkillstoreError):
            return None

    def admit(self):
        with self.rate_lock:
            now = time.monotonic()
            refill = int((now - self.last_refill) // 2)
            if refill:
                self.attempts = min(8, self.attempts + refill)
                self.last_refill = now
            if self.attempts == 0:
                return False
            self.attempts -= 1
            return True

    def authenticate(self, path, data, request):
        fields = json.loads(data)
        expected = (
            {"username", "password", "code"}
            if path == ENROLL
            else {"username", "password"}
        )
        if (
            not isinstance(fields, dict)
            or set(fields) != expected
            or not _username(fields["username"])
            or not _password(fields["password"])
        ):
            raise BrowserRejection(400, "Check the username and password requirements.")
        if not self.workers.acquire(blocking=False):
            raise BrowserRejection(429, "Try again shortly.")
        try:
            if not self.admit():
                raise BrowserRejection(429, "Try again shortly.")
            with self.store._lock():
                state = self.state()
                if state is None:
                    self.sessions.clear()
                    raise signed_out()
                access = _owner_access(**state["access"])
                if self.current_access(access.key_digest) != access:
                    self.sessions.clear()
                    raise signed_out()
            password = fields["password"]
            if path == ENROLL:
                code = fields["code"]
                at = int(time.time())
                if (
                    state["mode"] != "pending"
                    or (state.get("operator") and fields["username"] != access.actor)
                    or not isinstance(code, str)
                    or not SECRET.fullmatch(code)
                    or not state["issued"] <= at < state["expires"]
                    or not hmac.compare_digest(state["digest"], _hash(code))
                ):
                    raise BrowserRejection(
                        401, "Enrollment code is invalid or expired."
                    )
                salt = secrets.token_hex(16)
                account = {k: state[k] for k in ("version", "store_id", "access")}
                if state.get("operator"):
                    account["operator"] = True
                account.update(
                    mode="account",
                    username=fields["username"],
                    salt=salt,
                    verifier=_verifier(password, salt),
                )
                with self.store._lock():
                    at = int(time.time())
                    if (
                        self.state() != state
                        or not state["issued"] <= at < state["expires"]
                        or self.current_access(access.key_digest) != access
                    ):
                        raise BrowserRejection(
                            401, "Enrollment code is invalid or expired."
                        )
                    _write(self.path, state, account)
                    self.account_record = account
                return 201, {"created": True}, []
            # Never authenticate against pending state; exact bound access is
            # checked again after the bounded password verification.
            if (
                state["mode"] != "account"
                or not hmac.compare_digest(
                    _verifier(password, state["salt"]), state["verifier"]
                )
                or fields["username"] != state["username"]
            ):
                raise signed_out()
            with self.store._lock():
                if (
                    self.state() != state
                    or self.current_access(access.key_digest) != access
                    or (
                        self.account_record is not None and self.account_record != state
                    )
                ):
                    self.sessions.clear()
                    raise signed_out()
                self.account_record = state
                at = time.monotonic()
                self.sessions = {
                    k: v for k, v in self.sessions.items() if v.deadline > at
                }
                self.sessions.pop(self.cookie_digest(request.headers), None)
                if len(self.sessions) >= SESSION_LIMIT:
                    del self.sessions[
                        min(self.sessions, key=lambda k: self.sessions[k].deadline)
                    ]
                token, selector = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
                self.sessions[_hash(token)] = BrowserSession(
                    at + SESSION_TTL, access, selector, operator=state.get("operator", False)
                )
            return (
                200,
                {"session": selector},
                [
                    (
                        "Set-Cookie",
                        f"{self.cookie_name}={token}; Path={PREFIX}; Max-Age={SESSION_TTL}; Secure; HttpOnly; SameSite=Strict",
                    )
                ],
            )
        finally:
            self.workers.release()

    def browser_post(self, request):
        request.close_connection = True
        path, headers = request.path, request.headers
        extra = []
        try:
            if (
                not exact_header(headers, "Host", self.authority)
                or not exact_header(headers, "Origin", self.dashboard_origin)
                or request.raw_requestline
                != f"POST {path} HTTP/1.1\r\n".encode("ascii")
                or "Authorization" in headers
            ):
                raise BrowserRejection(403, "Use the configured local origin.")
            if path in (ENROLL, LOGIN):
                status, payload, extra = self.authenticate(
                    path, read_body(request, "application/json", 4096), request
                )
            else:
                operation = SESSION_PATHS.get(path, path)
                digest = self.cookie_digest(headers)
                if digest is None:
                    raise signed_out()
                selector = None
                if operation != CONNECT_PATH:
                    values = headers.get_all("X-Skillstore-Session", [])
                    if len(values) != 1 or not SECRET.fullmatch(values[0]):
                        raise signed_out()
                    selector = values[0]
                data = read_body(
                    request,
                    "application/json",
                    MAX_BODY if operation == RPC_PATH else 1024 if operation == REVIEWERS else 2,
                )
                if operation == REVIEWERS:
                    status, payload = self.reviewer_settings(digest, selector, data)
                elif operation != RPC_PATH and data != b"{}":
                    raise BrowserRejection(400, "Expected an empty JSON object.")
                else:
                    status, payload = self.browser_operation(operation, digest, selector, data)
        except BrowserRejection as exc:
            status, payload = exc.status, {"ok": False, "message": exc.message}
        except SkillstoreError as exc:
            status, payload = HTTP_STATUS.get(type(exc), 500), exc.to_dict()
        except (ValueError, TypeError, KeyError):
            status, payload = (
                400,
                {"ok": False, "message": "Invalid or unavailable owner request."},
            )
        except Exception:
            status, payload = (
                500,
                {"ok": False, "message": "Registry owner request failed."},
            )
        request._send(status, payload, headers=extra)

    def reviewer_settings(self, digest, selector, data):
        with self.store._lock():
            entry = self.browser_session(digest, selector)
            if not entry.operator or not _operator_access(entry.access):
                raise BrowserRejection(403, "Registry reviewer settings require a named Operator session.")
            try:
                fields = json.loads(data, object_pairs_hook=_unique_fields)
            except (ValueError, RecursionError):
                raise BrowserRejection(400, "Invalid reviewer settings request.") from None
            if not isinstance(fields, dict):
                raise BrowserRejection(400, "Invalid reviewer settings request.")
            reviewers = self.store.config()["policy"]["reviewers"]
            if not isinstance(reviewers, list) or any(not isinstance(name, str) for name in reviewers):
                raise BrowserRejection(503, "Registry reviewer settings are unavailable.")
            snapshot = _reviewer_snapshot(reviewers)
            if not fields:
                return 200, snapshot

            action, expected = fields.get("action"), fields.get("expected")
            if not isinstance(expected, str) or not re.fullmatch(r"[a-f0-9]{64}", expected):
                raise BrowserRejection(400, "Invalid reviewer settings snapshot.")
            if action == "add" and set(fields) == {"action", "expected", "reviewer"}:
                name = actor_id(fields["reviewer"])
            elif action == "remove" and set(fields) == {"action", "expected", "index"}:
                index = fields["index"]
                if type(index) is not int or index < 0:
                    raise BrowserRejection(400, "Invalid reviewer selection.")
            else:
                raise BrowserRejection(400, "Invalid reviewer settings request.")
            if expected != snapshot["expected"]:
                raise BrowserRejection(409, "Reviewer settings changed. Refresh the list before trying again.")
            if action == "add":
                if name in reviewers:
                    raise BrowserRejection(409, "That actor is already a reviewer.")
                change = {"add": [name]}
            else:
                # Bind removal to the exact shown list; legacy names need not
                # satisfy the current actor ID format for adding a reviewer.
                if index >= len(reviewers):
                    raise BrowserRejection(400, "Invalid reviewer selection.")
                name = reviewers[index]
                if name == entry.access.actor:
                    raise BrowserRejection(403, "You cannot remove your own reviewer access here.")
                change = {"remove": [name]}
            try:
                # This is the existing re-entrant writer, on this same store
                # and thread. No other writer using the registry lock can
                # change the bound grant or the list between check and update.
                policy = self.store.set_reviewers(entry.access.native_actor(), **change)
            except Exception:
                # Config is published before audit, and either rename can be
                # visible before its final sync succeeds. Never replay or roll
                # back here, or expose exception text from local storage.
                return 500, {"ok": False, "error": "reviewer_update_uncertain",
                             "message": "Reviewer settings may have changed without confirmed audit. "
                                        "Check the reviewer list and registry audit (subject: store) before retrying."}
            return 200, _reviewer_snapshot(policy["reviewers"])


def issue(store, directory, actor, *, operator=False):
    """Explicit host-local issuance; select one current human grant, never guess among keys."""
    path = _path(directory)
    scope = RegistryBrowserSessions()
    scope.store = store
    with store._lock():
        matches = [
            scope.current_access(digest)
            for digest, entry in load_tokens(store.root).items()
            if entry.get("actor") == actor and entry.get("kind") == "human"
        ]
        if len(matches) != 1 or matches[0] is None:
            raise UsageError(
                "Select an existing human actor with exactly one current registry token"
            )
        access = matches[0]
        if operator and not _operator_access(access):
            raise UsageError(
                "Operator enrollment requires a username-compatible human actor with both "
                "tracked_operator and reviewer grants"
            )
        prior = _read(path)
        store_id = store.config()["store_id"]
        if prior is not None and (
            prior["mode"] != "pending"
            or prior["store_id"] != store_id
            or prior["access"] != _owner_grant(access)
            or prior.get("operator", False) != operator
        ):
            raise UsageError(
                "An owner account already exists or enrollment belongs to another grant or capability"
            )
        code = secrets.token_urlsafe(32)
        issued = int(time.time())
        _write(
            path,
            prior,
            {
                "version": 1,
                "mode": "pending",
                "store_id": store_id,
                "access": _owner_grant(access),
                "digest": _hash(code),
                "issued": issued,
                "expires": issued + CODE_TTL,
                **({"operator": True} if operator else {}),
            },
        )
        return code
