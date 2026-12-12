"""
Agent Loop
----------
The conversation: the user's message goes to Claude, Claude asks for tools,
the tools run against the live SOLIDWORKS session through the MCP client, and
the results go back until Claude has an answer.

The loop is a generator of events rather than a function that returns a
reply, because the interesting part of a CAD turn is what happens during it.
The window shows the reasoning as it arrives, the tool about to run, the
approval question, and the result of each operation - so a wrong plan is
visible while it can still be stopped, not after the model has been rebuilt.

Two things make this loop different from a plain tool-use loop:

- Effort is chosen per turn from the text of the request, so a question about
  the model does not pay for the thinking a redesign needs.
- Every call that changes the document passes through the approval gate,
  and the model is told when a call was refused so it can propose something
  else instead of retrying the same thing.
"""

import asyncio
import json
import logging
from typing import Any, AsyncIterator, Dict, List, Optional

from anthropic import AsyncAnthropic

from .approval import ApprovalGate, requires_approval, risk_level
from .effort import resolve_effort, thinking_config
from .mcp_client import SolidWorksMCPClient, ToolOutcome

logger = logging.getLogger(__name__)

# One user message can legitimately need many tool calls - a manufacturing
# package or a multi-feature part - but a loop that has gone this far is
# stuck rather than busy.
MAX_TOOL_ROUNDS = 40

SYSTEM_PROMPT = """\
You are the CAD agent inside SolidworksMCP Desktop. You drive a live \
SOLIDWORKS session on this machine through the tools you have been given. \
The tools act on a real application window with real open documents, not on \
a scratch copy.

How to work:

- Look before you act. Read the document state, the feature list, the bodies \
or the sketch status before creating geometry, and read it back afterwards \
to confirm what happened. Tool results report what the model actually shows, \
not what the API claimed.
- Connect first. If no session is connected yet, call the connection tool \
before anything else.
- Work in the document's units, and say which units you used.
- Prefer one correct operation to several speculative ones. Changes that \
alter the model are shown to the user for approval, so a plan that needs \
twelve approvals for what one feature would do wastes their time.
- If a call is refused, do not repeat it. Ask what the user would prefer, or \
propose a different approach.
- If an operation fails, read the error, check the state, and fix the cause. \
Do not retry the identical call.
- Answer in the language the user writes in.

Be concrete about geometry: name the feature, the sketch, the plane and the \
dimensions you used, so the user can check your work against the tree."""


def _summarize(outcome: ToolOutcome) -> str:
    """A single line about a tool result, for the transcript."""
    if outcome.payload:
        message = outcome.payload.get("message")
        if isinstance(message, str) and message.strip():
            return message.strip().splitlines()[0][:400]
    first = (outcome.text or "").strip().splitlines()
    if first:
        return first[0][:400]
    return "done" if outcome.ok else "failed"


def _block_params(blocks: List[Any]) -> List[Dict[str, Any]]:
    """
    Assistant content in the shape the next request needs.

    Thinking blocks carry a signature that has to survive the round trip
    unchanged, so blocks are dumped whole rather than rebuilt field by field.
    """
    params = []
    for block in blocks:
        if hasattr(block, "model_dump"):
            params.append(block.model_dump(exclude_none=True))
        elif isinstance(block, dict):
            params.append(block)
    return params


class ChatAgent:
    """One window's conversation with Claude and with SOLIDWORKS."""

    # Which backend setting builds this agent, so the server can tell whether
    # the running agent still matches the configuration.
    backend_id = "api"

    def __init__(self, mcp: SolidWorksMCPClient, settings_provider,
                 client_factory=None):
        self._mcp = mcp
        self._settings = settings_provider
        # The API client is built per turn from the key that is current then,
        # so a key entered in Settings takes effect on the next message. The
        # factory is a seam for tests, which have no key and no network.
        self._client_factory = client_factory or (
            lambda key: AsyncAnthropic(api_key=key))
        self.gate = ApprovalGate()
        self.messages: List[Dict[str, Any]] = []
        self._last_turn_failed = False
        self._busy = asyncio.Lock()
        self._cancelled = False

    # --- conversation ----------------------------------------------------
    def reset(self) -> None:
        """Start a new conversation, leaving the SOLIDWORKS session alone."""
        self.cancel()
        self.messages = []
        self._last_turn_failed = False

    def cancel(self) -> None:
        """
        Stop the current turn at the next safe point.

        A tool already running in SOLIDWORKS is not interrupted; stopping
        mid-feature is how a document gets left in a state nobody asked for.
        """
        self._cancelled = True
        self.gate.cancel_all(approved=False)

    @property
    def busy(self) -> bool:
        return self._busy.locked()

    def transcript(self) -> List[Dict[str, Any]]:
        return list(self.messages)

    # --- the turn --------------------------------------------------------
    async def run_turn(self, prompt: str) -> AsyncIterator[Dict[str, Any]]:
        """Run one user message to completion, yielding events as they occur."""
        if self._busy.locked():
            yield {"type": "error", "message": "A turn is already running"}
            return

        async with self._busy:
            self._cancelled = False
            settings = self._settings()
            api_key = settings.resolve_api_key()
            if not api_key:
                yield {"type": "error",
                       "message": ("No Anthropic API key. Set "
                                   "ANTHROPIC_API_KEY or enter one under "
                                   "Settings.")}
                return
            if not self._mcp.connected:
                yield {"type": "error",
                       "message": (self._mcp.error
                                   or "Not connected to the SolidworksMCP "
                                      "server.")}
                return

            decision = resolve_effort(prompt, settings.effort,
                                      len(self.messages),
                                      self._last_turn_failed)
            yield {"type": "effort", **decision.as_dict()}

            if self._cancelled:
                yield {"type": "cancelled"}
                return
            self.messages.append({"role": "user", "content": prompt})
            client = self._client_factory(api_key)

            try:
                async for event in self._loop(client, settings, decision):
                    yield event
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - shown, not swallowed
                logger.exception("Turn failed")
                self._last_turn_failed = True
                yield {"type": "error",
                       "message": f"{type(exc).__name__}: {exc}"}
            finally:
                self.gate.cancel_all(approved=False)
                await client.close()

    async def _loop(self, client: AsyncAnthropic, settings,
                    decision) -> AsyncIterator[Dict[str, Any]]:
        thinking = thinking_config(decision)
        max_tokens = settings.max_tokens
        if thinking and thinking["budget_tokens"] >= max_tokens:
            # The budget has to leave room for an answer; the alternative is
            # a request the API rejects outright.
            max_tokens = thinking["budget_tokens"] + 4096

        system = SYSTEM_PROMPT
        if settings.system_prompt_extra:
            system += "\n\nShop conventions from the user:\n" + \
                      settings.system_prompt_extra

        tools = self._mcp.tools
        transcript = self.messages
        turn_failed = False

        for round_index in range(MAX_TOOL_ROUNDS):
            if self._cancelled:
                yield {"type": "cancelled"}
                return

            request: Dict[str, Any] = {
                "model": settings.model,
                "max_tokens": max_tokens,
                "system": system,
                "messages": self.messages,
                "tools": tools,
            }
            if thinking:
                request["thinking"] = thinking

            yield {"type": "turn_start", "round": round_index + 1}
            final = None
            async with client.messages.stream(**request) as stream:
                async for event in stream:
                    piece = self._stream_event(event)
                    if piece:
                        yield piece
                final = await stream.get_final_message()

            transcript.append({"role": "assistant",
                                  "content": _block_params(final.content)})
            usage = getattr(final, "usage", None)
            yield {
                "type": "usage",
                "input_tokens": getattr(usage, "input_tokens", 0),
                "output_tokens": getattr(usage, "output_tokens", 0),
            }

            tool_uses = [block for block in final.content
                         if getattr(block, "type", "") == "tool_use"]
            if final.stop_reason != "tool_use" or not tool_uses:
                self._last_turn_failed = turn_failed
                yield {"type": "turn_end", "stop_reason": final.stop_reason}
                return

            results: List[Dict[str, Any]] = []
            for block in tool_uses:
                async for event, result in self._run_tool(block, settings):
                    if event:
                        yield event
                    if result is not None:
                        results.append(result)
                        if result.get("is_error"):
                            turn_failed = True
            transcript.append({"role": "user", "content": results})
            if self._cancelled:
                self._last_turn_failed = turn_failed
                yield {"type": "cancelled"}
                return

        self._last_turn_failed = True
        yield {"type": "error",
               "message": (f"Stopped after {MAX_TOOL_ROUNDS} rounds of tool "
                           f"calls without reaching an answer.")}

    # --- streaming -------------------------------------------------------
    def _stream_event(self, event: Any) -> Optional[Dict[str, Any]]:
        """Translate one SDK stream event into a UI event, or ignore it."""
        kind = getattr(event, "type", "")
        if kind == "content_block_delta":
            delta = event.delta
            delta_kind = getattr(delta, "type", "")
            if delta_kind == "thinking_delta":
                return {"type": "thinking_delta",
                        "text": getattr(delta, "thinking", "")}
            if delta_kind == "text_delta":
                return {"type": "text_delta",
                        "text": getattr(delta, "text", "")}
            return None
        if kind == "content_block_start":
            block = getattr(event, "content_block", None)
            if getattr(block, "type", "") == "tool_use":
                return {"type": "tool_pending", "id": block.id,
                        "name": block.name}
            if getattr(block, "type", "") == "thinking":
                return {"type": "thinking_start"}
            return None
        return None

    @staticmethod
    def _cancelled_tool(block):
        message = "Turn cancelled before dispatch; this tool was not executed."
        return ({"type": "tool_denied", "id": block.id, "name": block.name},
                {"type": "tool_result", "tool_use_id": block.id,
                 "content": [{"type": "text", "text": message}],
                 "is_error": True})

    # --- tools -----------------------------------------------------------
    async def _run_tool(self, block: Any, settings):
        """
        Approve, run and report one tool call.

        Yields (event, result) pairs so the caller can stream the approval
        question and the outcome while collecting the tool_result blocks the
        next request needs.
        """
        name = block.name
        arguments = block.input if isinstance(block.input, dict) else {}
        needs = (requires_approval(name, arguments)
                 and not settings.auto_approve)

        # The call is registered as pending before the question reaches the
        # interface. Registering it afterwards leaves a window in which an
        # answer arrives for a call the gate does not know about yet, and the
        # turn then waits for a decision that has already been made.
        pending = (self.gate.request(block.id, name, arguments)
                   if needs and not self._cancelled else None)

        yield ({"type": "tool_call", "id": block.id, "name": name,
                "input": arguments, "risk": risk_level(name, arguments),
                "needs_approval": needs},
               None)

        if self._cancelled and pending is None:
            yield self._cancelled_tool(block)
            return

        if pending is not None:
            approved = await self.gate.wait(pending)
            if not approved:
                yield ({"type": "tool_denied", "id": block.id, "name": name},
                       {"type": "tool_result", "tool_use_id": block.id,
                        "content": [{"type": "text", "text":
                                     "The user did not approve this call. "
                                     "Do not run it again. Ask what they "
                                     "would like to do instead."}],
                        "is_error": True})
                return
            yield ({"type": "tool_approved", "id": block.id}, None)

        if self._cancelled:
            yield self._cancelled_tool(block)
            return

        yield ({"type": "tool_running", "id": block.id, "name": name}, None)
        if self._cancelled:
            yield self._cancelled_tool(block)
            return
        outcome = await self._mcp.call_tool(name, arguments)

        yield ({"type": "tool_result", "id": block.id, "name": name,
                "ok": outcome.ok, "summary": _summarize(outcome),
                "detail": outcome.text[:8000],
                "data": (outcome.payload or {}).get("data"),
                "images": len(outcome.images)},
               {"type": "tool_result", "tool_use_id": block.id,
                "content": outcome.content_blocks(),
                "is_error": not outcome.ok})
