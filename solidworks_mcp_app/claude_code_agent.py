"""
Claude Code Backend
-------------------
The same conversation as agent.py, driven through the Claude Agent SDK
instead of the Anthropic API.

The difference that matters is billing and authentication. The API backend
needs a key from the Console and spends Console credits. This one spawns the
Claude Code CLI, which is already signed in, and therefore runs against
whatever that login is entitled to - a Pro or Max subscription included. No
key is stored, read or asked for anywhere in this file.

The SDK also owns more of the loop than the API backend does: it holds the
conversation, connects the MCP server itself, and calls back before every
tool. That means the MCP client in this package is not in the chat path at
all when this backend is active; it stays connected only to answer what the
status bar asks. What this module keeps is the part that is ours - the
approval gate, the effort decision, and the event stream the window renders.

Two structural notes:

- Permission callbacks arrive on the SDK's own task, not inside the
  generator the window is reading. Both paths therefore push onto one queue
  and the turn is streamed from that, so an approval question reaches the
  screen in the order it happened.
- Options such as the effort level are fixed when the CLI is spawned, while
  the effort decision is made per message. The session is therefore
  reconnected - resuming the same conversation - only when a turn actually
  needs different options.
"""

import asyncio
import logging
from typing import Any, AsyncIterator, Dict, List, Optional

from claude_agent_sdk import (AssistantMessage, ClaudeAgentOptions,
                              ClaudeSDKClient, CLINotFoundError,
                              PermissionResultAllow, PermissionResultDeny,
                              RateLimitEvent, ResultMessage, StreamEvent,
                              SystemMessage, ToolResultBlock, ToolUseBlock,
                              UserMessage)

from .approval import ApprovalGate, requires_approval, risk_level
from .effort import resolve_effort

logger = logging.getLogger(__name__)

# The name the MCP server is registered under. Tool names reaching the
# permission callback are prefixed with it.
MCP_SERVER_NAME = "solidworks"
TOOL_PREFIX = f"mcp__{MCP_SERVER_NAME}__"

# Our levels and the SDK's are the same words except at the bottom, where we
# have a level that means "do not think at all" and the SDK expresses that as
# a disabled thinking configuration rather than as an effort.
SDK_EFFORT = {"low": "low", "medium": "medium", "high": "high", "max": "max"}

SYSTEM_PROMPT = """\
You are the CAD agent inside SolidworksMCP Desktop. You drive a live \
SOLIDWORKS session on this machine through the SolidworksMCP tools. They act \
on a real application window with real open documents, not on a scratch copy.

How to work:

- Look before you act. Read the document state, the feature list, the bodies \
or the sketch status before creating geometry, and read it back afterwards \
to confirm what happened. Tool results report what the model actually shows, \
not what the API claimed.
- Connect first. If no session is connected yet, call the connection tool \
before anything else.
- Work in the document's units, and say which units you used.
- Changes to the model are shown to the user for approval, so prefer one \
correct operation to several speculative ones.
- If a call is refused, do not repeat it. Ask what the user would prefer, or \
propose a different approach.
- If an operation fails, read the error, check the state, and fix the cause. \
Do not retry the identical call.
- Answer in the language the user writes in.

Be concrete about geometry: name the feature, the sketch, the plane and the \
dimensions you used, so the user can check your work against the tree.

You have no file system or shell tools here, and you do not need them: \
everything you can do goes through SOLIDWORKS."""


def base_tool_name(name: str) -> str:
    """The SolidworksMCP tool name behind an SDK tool name."""
    return name[len(TOOL_PREFIX):] if name.startswith(TOOL_PREFIX) else name


def _result_text(content: Any) -> str:
    """Flatten whatever a tool result carried into one string."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(block.get("text", ""))
            elif isinstance(block, str):
                parts.append(block)
        return "\n".join(part for part in parts if part).strip()
    return ""


def _reports_failure(text: str) -> bool:
    """
    Whether a tool result says it failed without being flagged as an error.

    The SolidWorksMCP tools answer with a JSON payload carrying their own
    success flag, and a refused COM call comes back as an ordinary result
    saying so. Reading that flag is what keeps the transcript honest.
    """
    lowered = (text or "").lower()
    return '"success": false' in lowered or '"success":false' in lowered


def _summarize(text: str, ok: bool) -> str:
    lines = [line for line in (text or "").splitlines() if line.strip()]
    if lines:
        return lines[0][:400]
    return "done" if ok else "failed"


class ClaudeCodeAgent:
    """One window's conversation, run by the Claude Code CLI."""

    backend_id = "claude_code"

    def __init__(self, settings_provider, server_command: List[str],
                 cwd: Optional[str] = None):
        self._settings = settings_provider
        self._server_command = list(server_command)
        self._cwd = cwd
        self.gate = ApprovalGate()

        self._client: Optional[ClaudeSDKClient] = None
        self._session_id: Optional[str] = None
        self._options_key: Optional[tuple] = None
        self._events: Optional[asyncio.Queue] = None
        self._auto_approve = False
        # Tool names by call id, so a result can be labelled with the tool it
        # came from; the result block carries only the id.
        self._tool_names: Dict[str, str] = {}
        self._busy = asyncio.Lock()
        self._cancelled = False
        self._generation = 0
        self._turn_failed = False
        self._turns = 0
        self.rate_limit: Dict[str, Any] = {}

    # --- lifecycle -------------------------------------------------------
    @property
    def busy(self) -> bool:
        return self._busy.locked()

    def transcript(self) -> List[Dict[str, Any]]:
        """
        The conversation lives in the CLI session, not here.

        The window rebuilds its view from the event stream, so nothing is
        mirrored; what this reports is only how far the session has got.
        """
        return [{"role": "session", "content": self._session_id or ""}]

    def reset(self) -> None:
        """Forget the conversation. The next turn starts a new session."""
        self._generation += 1
        self._cancelled = True
        self.gate.cancel_all(approved=False)
        self._session_id = None
        self._turn_failed = False
        self._turns = 0
        self._client_needs_closing()

    def _client_needs_closing(self) -> None:
        client, self._client = self._client, None
        self._options_key = None
        if client is not None:
            # Disconnecting is asynchronous; the task is fired and forgotten
            # because a caller resetting the conversation should not wait for
            # a child process to exit.
            asyncio.create_task(self._close(client))

    @staticmethod
    async def _close(client: ClaudeSDKClient) -> None:
        try:
            await client.disconnect()
        except Exception:  # noqa: BLE001 - the process is going away anyway
            logger.debug("Disconnect failed", exc_info=True)

    async def stop(self) -> None:
        self._generation += 1
        self._cancelled = True
        client, self._client = self._client, None
        self.gate.cancel_all(approved=False)
        if client is not None:
            await self._close(client)

    def cancel(self) -> None:
        """Stop at the next safe point, leaving a running tool alone."""
        self._cancelled = True
        self.gate.cancel_all(approved=False)
        if self._client is not None:
            asyncio.create_task(self._interrupt(self._client))

    async def _interrupt(self, client) -> None:
        try:
            await client.interrupt()
        except Exception:  # noqa: BLE001 - interrupting is best effort
            logger.debug("Interrupt failed", exc_info=True)

    # --- options ---------------------------------------------------------
    def _options(self, settings, decision) -> ClaudeAgentOptions:
        thinking = None
        effort = SDK_EFFORT.get(decision.level)
        if effort is None:
            thinking = {"type": "disabled"}

        generation = self._generation
        async def permission(name, arguments, context):
            if generation != self._generation:
                return PermissionResultDeny(message="Retired session. Do not run it again.")
            return await self._can_use_tool(name, arguments, context)

        return ClaudeAgentOptions(
            model=settings.model or None,
            system_prompt=self._system_prompt(settings),
            # No file system, no shell. Everything this agent can do goes
            # through SOLIDWORKS, and a CAD chat window has no business
            # editing files on the machine.
            tools=[],
            allowed_tools=[f"mcp__{MCP_SERVER_NAME}"],
            mcp_servers={MCP_SERVER_NAME: {
                "type": "stdio",
                "command": self._server_command[0],
                "args": self._server_command[1:],
            }},
            can_use_tool=permission,
            include_partial_messages=True,
            cwd=self._cwd,
            effort=effort,
            thinking=thinking,
            resume=self._session_id,
            cli_path=settings.cli_path or None,
        )

    @staticmethod
    def _system_prompt(settings) -> str:
        prompt = SYSTEM_PROMPT
        if settings.system_prompt_extra:
            prompt += ("\n\nShop conventions from the user:\n"
                       + settings.system_prompt_extra)
        return prompt

    @staticmethod
    def _options_signature(settings, decision) -> tuple:
        return (settings.model, decision.level, settings.system_prompt_extra,
                settings.cli_path)

    async def _ensure_client(self, settings, decision) -> ClaudeSDKClient:
        """
        A connected client with the options this turn needs.

        Effort and the system prompt are fixed when the CLI starts, so a turn
        that needs different ones reconnects. The session id is carried over,
        which is what keeps the conversation rather than restarting it.
        """
        signature = self._options_signature(settings, decision)
        if self._client is not None and signature == self._options_key:
            return self._client
        if self._client is not None:
            old, self._client = self._client, None
            self._generation += 1
            await self._close(old)
            if self._cancelled:
                raise RuntimeError("Turn cancelled during session replacement")

        client = ClaudeSDKClient(self._options(settings, decision))
        try:
            await client.connect()
        except (Exception, asyncio.CancelledError):
            await self._close(client)
            raise
        if self._cancelled:
            await self._close(client)
            raise RuntimeError("Turn cancelled during connection")
        self._client = client
        self._options_key = signature
        return client

    # --- approval --------------------------------------------------------
    async def _can_use_tool(self, tool_name: str, tool_input: Dict[str, Any],
                            context: Any):
        """
        The SDK's permission callback, answered by our own gate.

        This runs on the SDK's task, so the question is published on the
        event queue rather than yielded, and the answer is awaited here. The
        turn cannot proceed past the tool until the user decides, which is
        the entire point.
        """
        generation = self._generation
        name = base_tool_name(tool_name)
        call_id = getattr(context, "tool_use_id", None) or name
        if self._cancelled or generation != self._generation:
            return PermissionResultDeny(message="Turn cancelled before dispatch.")
        self._tool_names[call_id] = name
        needs = requires_approval(name, tool_input) and not self._auto_approve
        pending = self.gate.request(call_id, name, tool_input) if needs else None
        try:
            await self._publish({"type": "tool_call", "id": call_id,
                                 "name": name, "input": tool_input,
                                 "risk": risk_level(name, tool_input),
                                 "needs_approval": needs})
            if pending is not None:
                approved = await self.gate.wait(pending)
                if not approved or self._cancelled or generation != self._generation:
                    await self._publish({"type": "tool_denied", "id": call_id,
                                         "name": name})
                    return PermissionResultDeny(message=("Tool not approved or turn cancelled. Do not run it again. "
                                                         "Ask what the user would like to do instead."))
                await self._publish({"type": "tool_approved", "id": call_id})
            if self._cancelled or generation != self._generation:
                return PermissionResultDeny(message="Turn cancelled before dispatch.")
            await self._publish({"type": "tool_running", "id": call_id,
                                 "name": name})
            if self._cancelled or generation != self._generation:
                return PermissionResultDeny(message="Turn cancelled before dispatch.")
            return PermissionResultAllow()
        finally:
            if pending is not None and generation == self._generation:
                self.gate.resolve(call_id, False)
                if not pending.future.cancelled():
                    await self.gate.wait(pending)

    async def _publish(self, event: Dict[str, Any]) -> None:
        if self._events is not None:
            await self._events.put(event)

    # --- the turn --------------------------------------------------------
    async def run_turn(self, prompt: str) -> AsyncIterator[Dict[str, Any]]:
        if self._busy.locked():
            yield {"type": "error", "message": "A turn is already running"}
            return

        async with self._busy:
            self._cancelled = False
            settings = self._settings()
            self._auto_approve = bool(settings.auto_approve)
            decision = resolve_effort(prompt, settings.effort, self._turns,
                                      self._turn_failed)
            yield {"type": "effort", **decision.as_dict()}

            if self._cancelled:
                yield {"type": "cancelled"}
                return
            self._events = asyncio.Queue()
            try:
                client = await self._ensure_client(settings, decision)
            except asyncio.CancelledError:
                self._events = None
                raise
            except CLINotFoundError:
                self._events = None
                yield {"type": "error",
                       "message": (
                           "The Claude Code CLI was not found. Install it in "
                           "PowerShell with 'irm https://claude.ai/install.ps1"
                           " | iex', sign in once by running 'claude', then "
                           "try again - or switch to the API backend under "
                           "Billing. The npm package installs a .cmd shim "
                           "that cannot be launched directly; the native "
                           "claude.exe is the one to have.")}
                return
            except Exception as exc:  # noqa: BLE001 - reported to the window
                self._events = None
                logger.exception("Could not start the Claude Code session")
                yield {"type": "error",
                       "message": f"{type(exc).__name__}: {exc}"}
                return

            reader = None
            generation = self._generation
            try:
                yield {"type": "turn_start", "round": 1}
                if self._cancelled:
                    yield {"type": "cancelled"}
                    return
                reader = asyncio.create_task(self._read(client, prompt))
                while True:
                    event = await self._events.get()
                    if event is None:
                        break
                    yield event
            finally:
                self.gate.cancel_all(approved=False)
                if reader is None or not reader.done():
                    self._cancelled = True
                    if reader is not None:
                        reader.cancel()
                        await asyncio.gather(reader, return_exceptions=True)
                    if self._client is client:
                        self._generation += 1
                        self._client = None
                        await self._close(client)
                self._events = None
                if generation == self._generation:
                    self._turns += 1

    async def _read(self, client: ClaudeSDKClient, prompt: str) -> None:
        """Feed the message stream onto the queue until the turn ends."""
        generation = self._generation
        try:
            await client.query(prompt)
            async for message in client.receive_response():
                if generation != self._generation:
                    break
                for event in self._translate(message):
                    await self._events.put(event)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - surfaced in the window
            logger.exception("The Claude Code session failed")
            self._turn_failed = True
            await self._events.put({"type": "error",
                                    "message": f"{type(exc).__name__}: {exc}"})
        finally:
            if self._events is not None:
                await self._events.put(None)

    def _translate(self, message: Any) -> List[Dict[str, Any]]:
        """Turn one SDK message into the events the window renders."""
        events: List[Dict[str, Any]] = []

        if isinstance(message, StreamEvent):
            event = message.event or {}
            if event.get("type") == "content_block_delta":
                delta = event.get("delta") or {}
                if delta.get("type") == "thinking_delta":
                    events.append({"type": "thinking_delta",
                                   "text": delta.get("thinking", "")})
                elif delta.get("type") == "text_delta":
                    events.append({"type": "text_delta",
                                   "text": delta.get("text", "")})
            return events

        if isinstance(message, AssistantMessage):
            # The text and the reasoning already arrived as partial events,
            # and every tool call was announced by the permission callback.
            # What is left to take from the finished message is the session
            # it belongs to, which is what lets the next turn resume it.
            self._session_id = message.session_id or self._session_id
            for block in message.content:
                if isinstance(block, ToolUseBlock):
                    self._tool_names.setdefault(block.id,
                                                base_tool_name(block.name))
            return events

        if isinstance(message, UserMessage):
            content = message.content
            for block in (content if isinstance(content, list) else []):
                if not isinstance(block, ToolResultBlock):
                    continue
                text = _result_text(block.content)
                ok = not bool(block.is_error) and not _reports_failure(text)
                if not ok:
                    self._turn_failed = True
                events.append({"type": "tool_result",
                               "id": block.tool_use_id,
                               "name": self._tool_names.get(
                                   block.tool_use_id, ""),
                               "ok": ok,
                               "summary": _summarize(text, ok),
                               "detail": text[:8000], "images": 0})
            return events

        if isinstance(message, RateLimitEvent):
            # How much of the plan is left, which is the number that matters
            # when the session is billed to a subscription rather than to
            # credits. That is the reason this backend exists, so it goes to
            # the window rather than only into the log.
            info = message.rate_limit_info
            self.rate_limit = {
                "status": getattr(info, "status", None),
                "resets_at": getattr(info, "resets_at", None),
                "utilization": getattr(info, "utilization", None),
                "limit_type": getattr(info, "rate_limit_type", None),
            }
            events.append({"type": "rate_limit", **self.rate_limit})
            return events

        if isinstance(message, ResultMessage):
            self._session_id = message.session_id or self._session_id
            if message.is_error:
                self._turn_failed = True
            usage = message.usage or {}
            events.append({
                "type": "usage",
                "input_tokens": usage.get("input_tokens", 0),
                "output_tokens": usage.get("output_tokens", 0),
                "cost_usd": message.total_cost_usd,
            })
            if message.is_error and message.result:
                events.append({"type": "error", "message": str(message.result)})
            events.append({"type": "turn_end",
                           "stop_reason": message.stop_reason or "end_turn"})
            return events

        if isinstance(message, SystemMessage):
            return events

        return events
