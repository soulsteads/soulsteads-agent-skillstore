#!/usr/bin/env python3
"""Rehearse upgrading and falling back on one disposable Python-created deployment."""
import argparse
import base64
from contextlib import contextmanager
from http.client import HTTPConnection
import json
import os
import re
import sys
from pathlib import Path
import stat
import subprocess
import tempfile
import time

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "src"))

from skillstore import package
from skillstore.agent_library import AgentLibrary
from skillstore.store import LocalStore


# Both implementations announce the actual ephemeral listener on stderr. Read
# a private, bounded transcript using independent offsets instead of combining
# select() with a buffered pipe read. This also drains diagnostics during RPCs.
LISTENER_BANNER = re.compile(
    rb"(?:^|\n)(?:skillstore serving [^\r\n]+ on |Skillstore Rust listening on )"
    rb"http://127\.0\.0\.1:(\d+)\r?\n"
)
MAX_STARTUP_LOG = 64 * 1024
PUBLISHED_LOOPBACK_SITE = Path(__file__).resolve().parent / "fixtures/cutover_loopback"


def published_listener_environment(environment):
    # This is the installed-wheel oracle, never the candidate source. Only the
    # isolated published-Python listener gets the fixture's sitecustomize;
    # its literal loopback HTTPServer name lookup must not depend on runner DNS.
    # The actual listener, banner, authenticated RPCs and state are unchanged.
    assert "PYTHONPATH" not in environment, "published listener must not import candidate source"
    return {**environment, "PYTHONPATH": str(PUBLISHED_LOOPBACK_SITE), "PYTHONDONTWRITEBYTECODE": "1"}


def await_listener(child, transcript, label, timeout=15):
    deadline = time.monotonic() + timeout
    while True:
        # pread does not change the file offset shared with the child's stderr.
        captured = os.pread(transcript.fileno(), MAX_STARTUP_LOG + 1, 0)
        if len(captured) > MAX_STARTUP_LOG:
            raise AssertionError(f"{label} startup diagnostic exceeded its bound")
        exit_code = child.poll()
        if exit_code is not None:
            raise AssertionError(f"{label} listener exited before readiness (status {exit_code}; "
                                 f"{len(captured)} stderr bytes)")
        match = LISTENER_BANNER.search(captured)
        if match:
            port = int(match[1])
            assert 0 < port <= 65535, f"{label} announced an invalid loopback port"
            return port
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            # Never print potentially sensitive contents. Distinguish a live
            # process without a banner from early exit or an unexpected line.
            raise AssertionError(f"{label} listener did not announce a loopback port "
                                 f"within {timeout}s (still running; {len(captured)} stderr bytes)")
        time.sleep(min(0.05, remaining))


@contextmanager
def listener_process(command, environment, label, timeout=15):
    with tempfile.TemporaryFile() as transcript, subprocess.Popen(
        command, env=environment, stdout=subprocess.DEVNULL, stderr=transcript,
    ) as child:
        try:
            yield child, await_listener(child, transcript, label, timeout)
        finally:
            if child.poll() is None:
                child.terminate()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=5)
                raise


@contextmanager
def listener(runtime, registry, environment, label):
    command = [*runtime, "--store", registry, "serve", "--host", "127.0.0.1", "--port", "0", "--private-read"]
    with listener_process(command, environment, label) as (_, port):
        yield port


def rpc(port, token=None):
    connection = HTTPConnection("127.0.0.1", port, timeout=5)
    headers = {"Content-Type": "application/json"}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    try:
        connection.request("POST", "/v1/rpc", '{"method":"info","params":{}}', headers)
        response = connection.getresponse()
        return response.status, json.load(response)
    finally:
        connection.close()


def qualify(native, workspace, legacy=None):
    python = [str(legacy)] if legacy else [sys.executable, "-B", "-m", "skillstore"]
    root = workspace / "registry"
    source = workspace / "source"
    target = workspace / "profile/skills"
    home = workspace / "home"
    for directory in (source, target.parent, home):
        directory.mkdir(mode=0o700)
    environment = {"HOME": str(home), "PATH": os.environ["PATH"], "PYTHONNOUSERSITE": "1",
                   "PYTHONUNBUFFERED": "1", "TMPDIR": str(workspace)}
    if legacy is None:
        environment["PYTHONPATH"] = str(REPO / "src")

    def cli(runtime, *args, success=True):
        argv = [*runtime, *args]
        result = subprocess.run(argv, env=environment, text=True, capture_output=True, timeout=30)
        if success:
            assert not result.returncode, (argv[1:], result.stderr)
            return json.loads(result.stdout)
        assert result.returncode and not result.stdout
        return json.loads(result.stderr)

    def submit(runtime, version, body):
        (source / "SKILL.md").write_text(
            f"---\nname: cutover-skill\ndescription: Cutover deployment fixture\n---\n{body}\n",
            encoding="utf-8",
        )
        cli(runtime, "--actor", "fixture-author", "--store", root, "submit", source, version,
            "--source", "https://example.invalid/skill", "--revision", version)
        cli(runtime, "--actor", "fixture-reviewer", "--store", root, "review", "cutover-skill",
            version, "approve", "--note", "Fixture review")

    cli(python, "init", root, "--reviewer", "fixture-reviewer")
    supporting = source / "helper.sh"
    supporting.write_bytes(b"#!/bin/sh\nexit 0\n")
    supporting.chmod(0o755)
    submit(python, "1.0.0", "Before migration")
    cli(python, "--store", root, "install", "--target", target, "cutover-skill")
    original = package.read_tree(target / "cutover-skill")
    pending = LocalStore(root)
    library = AgentLibrary(pending, {"actor": "fixture-agent", "kind": "agent", "authenticated": True})
    initial = library.tracked_save(base64.b64encode(package.pack(original)).decode(), 0)
    initial_id = pending.config()["store_id"]
    before_audit = pending.audit(limit=0)
    token_output = workspace / "fixture-reader-token"
    cli(python, "--store", root, "token", "fixture-reader", "--token-file", token_output)
    credential = token_output.read_text(encoding="utf-8").strip()
    assert credential  # Keep the token private and out of subprocess arguments.
    token_file = root / "access/tokens.json"
    before_tokens = token_file.read_bytes()
    assert stat.S_IMODE(token_file.stat().st_mode) == 0o600

    brownfield = [str(native)]
    python_label = "published Python" if legacy else "source Python"
    python_listener_env = published_listener_environment(environment) if legacy else environment
    for runtime, label, listener_env in ((python, python_label, python_listener_env),
                                         (brownfield, "native Rust", environment)):
        with listener(runtime, root, listener_env, label) as port:
            assert rpc(port)[0] == 403
            status, info = rpc(port, credential)
            assert status == 200 and info["result"]["store_id"] == initial_id
    assert cli(brownfield, "--store", root, "verify") == cli(python, "--store", root, "verify")
    submit(brownfield, "2.0.0", "Written by Rust")
    cli(brownfield, "--store", root, "install", "--target", target, "cutover-skill")
    rusty = package.read_tree(target / "cutover-skill")
    assert rusty != original
    assert cli(python, "--store", root, "verify") == cli(brownfield, "--store", root, "verify")

    # The fallback has no registry argument and must use retained local state.
    cli(python, "rollback", "--target", target, "cutover-skill", "1.0.0")
    assert package.read_tree(target / "cutover-skill") == original
    assert cli(python, "status", "--target", target) == cli(brownfield, "status", "--target", target)
    cli(python, "rollback", "--target", target, "cutover-skill", "2.0.0")
    assert package.read_tree(target / "cutover-skill") == rusty
    cli(python, "uninstall", "--target", target, "cutover-skill")
    assert not (target / "cutover-skill").exists()
    cli(brownfield, "rollback", "--target", target, "cutover-skill", "2.0.0")
    assert package.read_tree(target / "cutover-skill") == rusty
    assert stat.S_IMODE((target / "cutover-skill" / "helper.sh").stat().st_mode) == 0o755
    submit(python, "3.0.0", "Written after fallback")
    assert cli(brownfield, "--store", root, "inspect", "cutover-skill", "--version", "3.0.0")["status"] == "reviewed"
    assert pending.config()["store_id"] == initial_id
    assert token_file.read_bytes() == before_tokens
    assert library.tracked_history(name="cutover-skill") == [initial]
    assert pending.audit(limit=0)[:len(before_audit)] == before_audit
    assert pending.verify()["ok"]
    with listener(python, root, python_listener_env, f"{python_label} fallback") as port:
        assert rpc(port, credential)[0] == 200
        cli(brownfield, "--store", root, "revoke", "fixture-reader")
        assert rpc(port, credential)[0] == 403
    print("PASS: Python → Rust → Python registry, token continuity/revocation, offline rollback and resumed publication")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skillstore", required=True, type=Path)
    parser.add_argument("--legacy", type=Path,
                        help="Optional isolated installed Python CLI instead of this checkout")
    args = parser.parse_args()
    legacy = args.legacy.absolute() if args.legacy else None
    with tempfile.TemporaryDirectory(prefix="skillstore-cutover-rehearsal-") as folder:
        qualify(args.skillstore.resolve(strict=True), Path(folder).resolve(), legacy)


if __name__ == "__main__":
    main()
