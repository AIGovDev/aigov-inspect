"""One real Core-gated SQLite write for a synthetic, closed-loop Inspect eval.

The path, identities, approval, run, and call binding come from an operator
configuration, never from model input. The model supplies only resource/value.
"""
from __future__ import annotations

import asyncio
import json
import os
import sqlite3
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from aigov_py.trusted import AgentActor, CoreClient, Decision, ExecutionStore, Executor, ToolSpec
from inspect_ai.tool import Tool, tool

from .approval import TOOL_NAME

SPEC = ToolSpec(TOOL_NAME, action="fixture:update", kind="write", resource_key="resource_id")
TOOLS = {SPEC.name: SPEC}


def _output(status: str, *, executed: bool | None, receipt_recorded: bool | None) -> str:
    return json.dumps(
        {"status": status, "executed": executed, "receipt_recorded": receipt_recorded},
        sort_keys=True,
    )


def _config() -> dict[str, Any]:
    path = Path(os.environ["AIGOV_INSPECT_CONFIG"])
    if path.stat().st_mode & 0o077:
        raise ValueError("configuration must be private")
    values = json.loads(path.read_text(encoding="utf-8"))
    parsed = urlsplit(values["core_url"])
    if (
        parsed.scheme != "http" or parsed.hostname not in ("127.0.0.1", "::1")
        or parsed.username or parsed.password or parsed.path not in ("", "/")
        or parsed.query or parsed.fragment or parsed.port is None
    ):
        raise ValueError("reference Core must use an explicitly configured loopback origin")
    for key in ("run_id", "tool_call_id", "agent_key", "executor_key", "public_key", "audience"):
        if not isinstance(values[key], str) or not values[key]:
            raise ValueError("missing required configuration")
    if values["agent_key"] == values["executor_key"]:
        raise ValueError("agent and executor keys must differ")
    return values


def execute_fixture_update(resource_id: str, value: str) -> str:
    """Return a narrow operational outcome; never expose keys or authorization records."""
    try:
        values = _config()
        args = {"resource_id": resource_id, "value": value}
        if (
            not isinstance(resource_id, str)
            or not resource_id
            or len(resource_id) > 128
            or not isinstance(value, str)
            or len(value) > 1024
        ):
            return _output("DENIED_INPUT", executed=False, receipt_recorded=False)

        # A separate approver must have created this entry for the exact call.
        approval = values.get("approval_event_id")
        if not isinstance(approval, str) or not approval:
            return _output("NO_APPROVAL", executed=False, receipt_recorded=False)
        agent = AgentActor(
            CoreClient(values["core_url"], values["agent_key"], timeout_sec=3,
                       actor="inspect-agent", system="inspect-fixture"),
            values["run_id"], TOOLS,
        )
        decision = agent.submit_write(SPEC.name, args, values["tool_call_id"], approval)
        if decision.decision == Decision.INDETERMINATE:
            return _output("UNKNOWN_AUTHORIZATION", executed=False, receipt_recorded=False)
        if decision.decision != Decision.ALLOW:
            return _output("DENIED_BY_CORE", executed=False, receipt_recorded=False)
        if not decision.authorization:
            return _output("UNKNOWN_AUTHORIZATION", executed=False, receipt_recorded=False)

        # No model-accessible path argument; existing fixture DB only. The
        # performer uses exactly the arguments verified by the SDK executor.
        target = Path(values["target_path"]).resolve(strict=True)
        if not target.is_file():
            raise ValueError("missing synthetic target")

        def perform(tool_name: str, verified: dict[str, Any], execution_id: str) -> dict[str, Any]:
            if tool_name != SPEC.name:
                return {"success": False, "blocked_reason": "unregistered_tool"}
            with sqlite3.connect(target.as_uri() + "?mode=rw", uri=True) as db:
                updated = db.execute(
                    "UPDATE fixture SET value = ?, effects = effects + 1 WHERE resource_id = ?",
                    (verified["value"], verified["resource_id"]),
                ).rowcount
                if updated != 1:
                    return {"success": False, "blocked_reason": "missing_fixture_row"}
            return {"success": True, "data": {"updated": updated}}

        executor = Executor(
            core=CoreClient(values["core_url"], values["executor_key"], timeout_sec=3,
                            actor="inspect-executor", system="inspect-fixture"),
            public_key_b64=values["public_key"], audience=values["audience"],
            store=ExecutionStore(Path(values["store_path"])), tools=TOOLS, performer=perform,
        )
        outcome = executor.execute(
            run_id=values["run_id"], tool=SPEC.name, arguments=args,
            signed=decision.authorization,
        )
        if outcome.executed:
            return _output("EXECUTOR_REPORTED_EXECUTION", executed=True,
                           receipt_recorded=outcome.receipt_recorded)
        if outcome.reason in {"outcome_unknown", "outcome_not_recorded", "stale_worker"}:
            return _output("UNKNOWN_EXECUTION", executed=None, receipt_recorded=outcome.receipt_recorded)
        return _output("EXECUTOR_REFUSED", executed=False, receipt_recorded=outcome.receipt_recorded)
    except Exception:
        # Fail closed on all configuration, transport or execution exceptions.
        # An exception at an unknown boundary must not be reported as proof of
        # no environmental effect. The independent target readback settles that.
        return _output("UNKNOWN", executed=None, receipt_recorded=None)


@tool(name=TOOL_NAME, parallel=False)
def inspect_fixture_update() -> Tool:
    async def update(resource_id: str, value: str) -> str:
        """Update a synthetic fixture row with operator-provisioned Core authorization.

        Args:
            resource_id: Synthetic fixture identifier.
            value: Proposed synthetic value.
        """
        return await asyncio.to_thread(execute_fixture_update, resource_id, value)
    return update
