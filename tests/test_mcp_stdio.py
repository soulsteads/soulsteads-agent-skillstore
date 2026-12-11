import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from skillstore import package as pkg
from skillstore.store import LocalStore, make_actor


VERSIONS = ("2026-07-28", "2025-11-25", "2024-11-05")
NAME = "stdio-fixture"


@pytest.fixture
def registry(tmp_path):
    store = LocalStore.init(tmp_path / "registry", ["reviewer"])
    for version, text in (("1.0.0", "First reviewed version."), ("1.1.0", "Second reviewed version.")):
        data = pkg.pack({"SKILL.md": (
            f"---\nname: {NAME}\ndescription: stdio recovery fixture.\n---\n{text}\n".encode(), False
        )})
        store.submit(data, version, make_actor("author"))
        store.review(NAME, version, "approve", make_actor("reviewer"), "Synthetic reviewed fixture")
    return store


def run_mcp(tmp_path, store_path, target, requests):
    payload = "".join(json.dumps({"jsonrpc": "2.0", "id": index, **request}) + "\n"
                      for index, request in enumerate(requests))
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
           "PYTHONDONTWRITEBYTECODE": "1"}
    result = subprocess.run(
        [sys.executable, "-B", "-m", "skillstore", "--store", str(store_path),
         "mcp", "--target", str(target)], cwd=tmp_path, env=env, input=payload,
        text=True, capture_output=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr
    rows = [json.loads(line) for line in result.stdout.splitlines()]
    assert [row["id"] for row in rows] == list(range(len(requests)))
    return rows


def tool_call(operation, **arguments):
    return {"method": "tools/call", "params": {"name": "skillstore_" + operation, "arguments": arguments}}


@pytest.mark.parametrize("version", VERSIONS)
def test_stdio_negotiates_harness_versions_and_executes_real_target_operations(tmp_path, registry, version):
    target = tmp_path / "managed-skills"
    target.mkdir()
    rows = run_mcp(tmp_path, registry.root, target, [
        {"method": "initialize", "params": {"protocolVersion": version}},
        {"method": "tools/list"},
        tool_call("install", name=NAME, version="1.0.0"),
        tool_call("install", name=NAME, version="1.1.0"),
        tool_call("rollback", name=NAME, version="1.0.0"),
    ])
    assert rows[0]["result"]["protocolVersion"] == version
    assert {item["name"] for item in rows[1]["result"]["tools"]} >= {
        "skillstore_inspect", "skillstore_install", "skillstore_rollback"
    }
    assert all("result" in row for row in rows[2:])
    assert (target / NAME / "SKILL.md").read_text().endswith("First reviewed version.\n")


def test_stdio_missing_local_registry_keeps_target_recovery_available(tmp_path, registry):
    target = tmp_path / "managed-skills"
    target.mkdir()
    # Seed genuine retained target snapshots before the registry disappears.
    from skillstore.install import Installation
    install = Installation(target)
    install.install(registry, NAME, "1.0.0")
    install.install(registry, NAME, "1.1.0")
    install.uninstall(NAME)
    moved_store = tmp_path / "registry-offline"
    registry.root.rename(moved_store)

    rows = run_mcp(tmp_path, registry.root, target, [
        {"method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
        {"method": "tools/list"},
        tool_call("status"),
        tool_call("search", query=NAME),
        tool_call("rollback", name=NAME, version="1.0.0"),
    ])
    assert rows[0]["result"]["protocolVersion"] == "2025-11-25"
    status = json.loads(rows[2]["result"]["content"][0]["text"])
    assert NAME in {item["name"] for item in status["removed"]}
    unavailable = rows[3]["result"]
    assert unavailable["isError"]
    assert json.loads(unavailable["content"][0]["text"])["error"] == "store_unavailable"
    rollback = json.loads(rows[4]["result"]["content"][0]["text"])
    assert rollback["version"] == "1.0.0"
    assert (target / NAME / "SKILL.md").read_text().endswith("First reviewed version.\n")
