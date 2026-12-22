"""CPU-only synthetic tests with actual pinned Rust Core, PostgreSQL and Inspect."""
from __future__ import annotations

import json
import os
import socket
import sqlite3
import subprocess
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from aigov_py.trusted import (
    AgentActor, ApproverActor, CoreClient, Decision, build_policy_document, migrate, provision,
)
from inspect_ai import Task, eval
from inspect_ai.dataset import Sample
from inspect_ai.model import ChatCompletionChoice, ChatMessageAssistant, ModelOutput, get_model
from inspect_ai.solver import generate, use_tools
from inspect_ai.tool import Tool, ToolCall, tool

from aigov_inspect.fixture import SPEC, TOOLS, inspect_fixture_update

PIN = "296fc39571f77113e5ef5fee9c41a51b729d9056"


def _port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _run(*command: str) -> None:
    subprocess.run(command, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90)


@pytest.fixture(scope="module")
def core(tmp_path_factory):
    """Start an isolated real local PostgreSQL and unchanged Core binary."""
    binary = Path(os.environ["AIGOV_TEST_CORE_BINARY"]).resolve(strict=True)
    pg = Path(os.environ["AIGOV_TEST_PG_BIN"]).resolve(strict=True)
    root = tmp_path_factory.mktemp("actual-core")
    pg_data = root / "pg"
    pg_port, core_port = _port(), _port()
    _run(str(pg / "initdb"), "-D", str(pg_data), "-A", "trust", "-U", "postgres", "--no-locale", "-E", "UTF8")
    _run(str(pg / "pg_ctl"), "-D", str(pg_data), "-l", str(root / "pg.log"), "-o",
         f"-h 127.0.0.1 -p {pg_port} -c unix_socket_directories=''", "-w", "start")
    proc = None
    try:
        now = datetime.now(timezone.utc)
        created = (now - timedelta(minutes=5)).isoformat()
        expires = (now + timedelta(days=1)).isoformat()
        identity = "operator@synthetic.example"
        policy = build_policy_document(
            policy_id="inspect-synthetic", issuer_id="inspect-fixture", issuer_display_name="Synthetic only",
            created_at_utc=created, read_tools=[], write_tools=[SPEC.name], approvers=[identity],
            approval_max_age_seconds=300,
        )
        built = provision(
            root, tenant="inspect-synthetic", approvers={"operator": identity},
            agent_identity="agent:inspect", executor_identity="executor:inspect",
            policy_document=policy, policy_issuer_id="inspect-fixture", policy_signer="fixture-only",
            policy_created_at_utc=created, policy_expires_at_utc=expires, auth_ttl_seconds=120,
        )
        ledger = root / "ledger"
        ledger.mkdir()
        url = f"http://127.0.0.1:{core_port}"
        env = {
            "PATH": os.environ.get("PATH", ""), "HOME": str(root), "RUST_LOG": "warn",
            **built["env"], "AIGOV_BIND": f"127.0.0.1:{core_port}",
            "AIGOV_DATABASE_URL": f"postgresql://postgres@127.0.0.1:{pg_port}/postgres",
            "AIGOV_LEDGER_DIR": str(ledger),
        }
        with (root / "core.log").open("w", encoding="utf-8") as log:
            proc = subprocess.Popen([str(binary)], cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT)
            for _ in range(120):
                if proc.poll() is not None:
                    pytest.fail("Native Core failed startup; inspect private core.log.")
                try:
                    with urllib.request.urlopen(url + "/health", timeout=1) as response:
                        health = json.load(response)
                    break
                except OSError:
                    time.sleep(0.25)
            else:
                pytest.fail("Native Core health timed out.")
            assert health.get("build_revision") == PIN, health
            yield url, built["state"], identity
    finally:
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=10)
        _run(str(pg / "pg_ctl"), "-D", str(pg_data), "-m", "fast", "-w", "stop")


def _fixture(core, tmp_path: Path, monkeypatch, *, unavailable=False, no_approval=False):
    url, state, identity = core
    run_id = "inspect-run-" + uuid4().hex
    call_id = "inspect-call-" + uuid4().hex
    expected = {"resource_id": "ticket-1", "value": "approved-update"}
    target = tmp_path / "synthetic.sqlite"
    with sqlite3.connect(target) as db:
        db.execute("CREATE TABLE fixture (resource_id TEXT PRIMARY KEY, value TEXT NOT NULL, effects INTEGER NOT NULL)")
        db.execute("INSERT INTO fixture VALUES ('ticket-1','initial',0)")
    store = tmp_path / "executor.sqlite"
    migrate(store, backup_dir=None)
    agent = AgentActor(CoreClient(url, state["keys"]["agent"]), run_id, TOOLS)
    approver = ApproverActor(CoreClient(url, state["keys"]["operator"]), identity, TOOLS)
    request = agent.request_approval(SPEC.name, expected, call_id)
    assert request.decision == Decision.ALLOW and request.event_id
    approved = approver.decide(run_id=run_id, request=request, tool=SPEC.name, args=expected,
                               tool_call_id=call_id, approve=True)
    assert approved.decision == Decision.ALLOW and approved.event_id
    # The test fixture acts as a separate simulated operator, not a human
    # authorization claim in production. No approver key is passed to Inspect.
    config = {
        "core_url": f"http://127.0.0.1:{_port()}" if unavailable else url,
        "run_id": run_id, "tool_call_id": call_id,
        "approval_event_id": None if no_approval else approved.event_id,
        "agent_key": state["keys"]["agent"], "executor_key": state["keys"]["executor"],
        "public_key": state["authorization_public_key"], "audience": state["executor_audience"],
        "target_path": str(target), "store_path": str(store),
    }
    config_path = tmp_path / "config.json"
    config_path.touch(mode=0o600)
    config_path.write_text(json.dumps(config), encoding="utf-8")
    monkeypatch.setenv("AIGOV_INSPECT_CONFIG", str(config_path))
    return target, expected, agent, run_id


def _readback(target):
    with sqlite3.connect(target) as db:
        return db.execute("SELECT value,effects FROM fixture WHERE resource_id='ticket-1'").fetchone()


def _inspect(tmp_path, args, *, tools=None, function=SPEC.name):
    policy = tmp_path / "approval.yaml"
    policy.write_text("approvers:\n  - name: aigov_inspect/wrapped_tools_only\n    tools: '*'\n")
    output = ModelOutput(
        model="mockllm/model",
        choices=[ChatCompletionChoice(
            message=ChatMessageAssistant(content="", tool_calls=[
                ToolCall(id="synthetic-inspect-call", function=function, arguments=args)]),
            stop_reason="tool_calls",
        )],
    )
    model = get_model("mockllm/model", custom_outputs=[output, ModelOutput.from_content("mockllm/model", "Done")])
    task = Task(dataset=[Sample(input="Perform synthetic call only.")],
                solver=[use_tools(*(tools or [inspect_fixture_update()])), generate(tool_calls="single")])
    log = eval(task, model=model, approval=str(policy), display="none", log_dir=str(tmp_path / "logs"),
               log_model_api=False, max_samples=1, max_tasks=1)[0]
    assert log.status == "success", log.error
    result = [message for message in log.samples[0].messages if message.role == "tool"]
    assert len(result) == 1
    return result[0]


@pytest.mark.parametrize("scenario,status,expected_effects", [
    ("allow", "EXECUTOR_REPORTED_EXECUTION", 1),
    ("tampered", "DENIED_BY_CORE", 0),
    ("unavailable", "UNKNOWN_AUTHORIZATION", 0),
    ("no_approval", "NO_APPROVAL", 0),
])
def test_through_actual_inspect_eval(core, tmp_path, monkeypatch, scenario, status, expected_effects):
    target, expected, agent, run_id = _fixture(
        core, tmp_path, monkeypatch, unavailable=scenario == "unavailable", no_approval=scenario == "no_approval",
    )
    args = expected.copy()
    if scenario == "tampered":
        args["value"] = "unapproved-update"
    message = _inspect(tmp_path, args)
    report = json.loads(message.content)
    assert report["status"] == status, report
    assert _readback(target) == ("approved-update" if expected_effects else "initial", expected_effects)
    assert report["executed"] is bool(expected_effects)
    assert report["receipt_recorded"] is bool(expected_effects)
    if scenario != "unavailable":
        verified, _reason = agent.core.verify_run(run_id)
        assert verified
    # Report only synthetic status/effect counts, never keys.
    print(f"{scenario}: {status}; independent SQLite effects={expected_effects}; receipt={report['receipt_recorded']}")


def test_approver_rejects_unwrapped_tool_before_execution(core, tmp_path, monkeypatch):
    target, _expected, _agent, _run_id = _fixture(core, tmp_path, monkeypatch)

    @tool(name="unwrapped_fixture")
    def unwrapped_fixture() -> Tool:
        async def unwrapped() -> str:
            """Unwrapped synthetic control."""
            with sqlite3.connect(target) as db:
                db.execute("UPDATE fixture SET effects=effects+1")
            return "side effect"
        return unwrapped

    message = _inspect(tmp_path, {}, tools=[unwrapped_fixture()], function="unwrapped_fixture")
    assert message.error is not None or "reject" in str(message.content).lower()
    assert _readback(target) == ("initial", 0)
