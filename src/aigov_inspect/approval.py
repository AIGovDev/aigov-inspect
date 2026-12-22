"""Inspect policy guard: restrict this reference eval to the governed wrapper."""
from inspect_ai.approval import Approval, Approver, approver
from inspect_ai.model import ChatMessage
from inspect_ai.tool import ToolCall, ToolCallView

TOOL_NAME = "inspect_fixture_update"


@approver
def wrapped_tools_only() -> Approver:
    """Reject unsupported tools. Passing this guard is not a Core authorization."""
    async def approve(
        message: str, call: ToolCall, view: ToolCallView, history: list[ChatMessage]
    ) -> Approval:
        if call.function != TOOL_NAME:
            return Approval(decision="reject", explanation="Not a registered AIGov reference wrapper.")
        return Approval(
            decision="approve",
            explanation="Route to the wrapper. No Core authorization or committed effect established here.",
        )
    return approve
