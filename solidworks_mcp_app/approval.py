"""
Approval Gate
-------------
Which tool calls the user has to see before they run, and the machinery that
holds a turn still while they decide.

The rule is the same one the MCP server already uses internally: a tool that
only reads the model runs freely, and a tool that changes it, writes a file
or closes a document is shown first. The classification is imported from the
server's own registry rather than copied, so a tool added there cannot end up
running unannounced here.

Auto-accept turns the gate off for the session. It does not reclassify
anything - the same calls still appear in the transcript, they simply do not
wait.
"""

import asyncio
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

try:
    from solidworks_mcp.schemas import TOOL_SCHEMAS
    from solidworks_mcp.tool_registry import MUTATING_TOOLS, NEW_TOOL_NAMES

    # Every tool this build of the server can offer. A name outside this set
    # came from somewhere else and has no known classification.
    KNOWN_TOOLS = {tool.name for tool in TOOL_SCHEMAS} | set(NEW_TOOL_NAMES)
except ImportError:  # pragma: no cover - only when the server is not present
    MUTATING_TOOLS = set()
    KNOWN_TOOLS = set()

# Tools that run code or touch the filesystem with arguments the schema does
# not constrain. They are already in MUTATING_TOOLS, but they are called out
# so the UI can warn harder than it does for an extrude.
HIGH_RISK_TOOLS = {
    "execute_python", "execute_python_async", "delete_feature",
    "delete_component", "close_document", "replace_component",
    "explode_assembly", "run_transaction", "execute_cad_plan",
}


def requires_approval(name: str, arguments: Optional[Dict[str, Any]]) -> bool:
    """
    Whether this call changes anything the user would want to see first.

    A tool the registry does not know about is treated as mutating. New tools
    arrive by being added to the server, and the safe default for something
    unrecognised is to ask.
    """
    args = arguments or {}
    if name == "image_to_sketch":
        # Analysing an image and previewing the trace both stop short of
        # touching the document; only a commit changes it.
        mode = (args.get("commit") or {}).get("mode", "commit_if_confident")
        if mode in {"analyze_only", "preview"}:
            return False
    if name not in KNOWN_TOOLS:
        return True
    return name in MUTATING_TOOLS


def risk_level(name: str, arguments: Optional[Dict[str, Any]]) -> str:
    """'read', 'write' or 'high', for how loudly the UI should announce it."""
    if not requires_approval(name, arguments):
        return "read"
    return "high" if name in HIGH_RISK_TOOLS else "write"


@dataclass
class ApprovalRequest:
    """One pending decision."""

    call_id: str
    name: str
    arguments: Dict[str, Any]
    future: "asyncio.Future[bool]" = field(repr=False, default=None)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "id": self.call_id,
            "name": self.name,
            "input": self.arguments,
            "risk": risk_level(self.name, self.arguments),
        }


class ApprovalGate:
    """
    The set of calls waiting on the user.

    A turn parks here between asking and acting. Nothing times out: a person
    who walked away should come back to the question still on screen, not to
    a model that gave up and carried on without them.
    """

    def __init__(self):
        self._pending: Dict[str, ApprovalRequest] = {}

    @property
    def pending(self):
        return [request.as_dict() for request in self._pending.values()]

    def request(self, call_id: str, name: str,
                arguments: Dict[str, Any]) -> ApprovalRequest:
        loop = asyncio.get_running_loop()
        pending = ApprovalRequest(call_id, name, arguments, loop.create_future())
        self._pending[call_id] = pending
        return pending

    async def wait(self, request: ApprovalRequest) -> bool:
        try:
            return await request.future
        finally:
            self._pending.pop(request.call_id, None)

    def resolve(self, call_id: str, approved: bool) -> bool:
        """Answer one pending call. False when there was nothing to answer."""
        request = self._pending.get(call_id)
        if request is None or request.future.done():
            return False
        request.future.set_result(bool(approved))
        return True

    def cancel_all(self, approved: bool = False) -> None:
        """Answer everything still waiting, used when a turn is abandoned."""
        for request in list(self._pending.values()):
            if not request.future.done():
                request.future.set_result(approved)
        self._pending.clear()
