"""
MCP Client
----------
Owns the connection to the SolidworksMCP stdio server: it starts the server
as a child process, keeps one session open for the life of the window, and
turns tool calls into results.

The session is driven from a single dedicated task rather than from whoever
happens to call. The stdio transport is built on anyio task groups, and a
task group has to be closed by the task that opened it; entering it in a
startup handler and leaving it in a shutdown handler is exactly the shape
that fails. So one worker task opens the connection, serves calls from a
queue, and closes the connection itself.

The rest of the application never sees an MCP type. It hands over a tool
name and arguments and gets back a ToolOutcome that already carries the text,
the images and the success flag.
"""

import asyncio
import json
import logging
import os
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

logger = logging.getLogger(__name__)

# A CAD operation is not a web request. Rebuilding a large assembly, exporting
# a manufacturing package or opening a document over a network share all take
# real time, and killing them halfway leaves SOLIDWORKS mid-operation.
DEFAULT_TOOL_TIMEOUT = 600.0
STARTUP_TIMEOUT = 60.0

# Screenshots come back as base64 images. Anything much larger than this is
# not going to help the model and will cost a fortune, so it is described
# rather than sent.
MAX_IMAGE_BYTES = 4 * 1024 * 1024


@dataclass
class ToolOutcome:
    """What one tool call produced."""

    name: str
    ok: bool
    text: str = ""
    images: List[Dict[str, Any]] = field(default_factory=list)
    payload: Optional[Dict[str, Any]] = None

    def content_blocks(self) -> List[Dict[str, Any]]:
        """
        The blocks to put inside a tool_result.

        Images go after the text so the model reads the report first and then
        looks at the picture, which is the order it would get from a person.
        """
        blocks: List[Dict[str, Any]] = []
        if self.text:
            blocks.append({"type": "text", "text": self.text})
        blocks.extend(self.images)
        if not blocks:
            blocks.append({"type": "text", "text": "(no output)"})
        return blocks


def _tool_to_anthropic(tool: Any) -> Dict[str, Any]:
    """Turn one MCP tool description into an Anthropic tool definition."""
    schema = getattr(tool, "inputSchema", None) or {"type": "object",
                                                    "properties": {}}
    return {
        "name": tool.name,
        "description": (getattr(tool, "description", "") or "").strip(),
        "input_schema": schema,
    }


def _parse_payload(text: str) -> Optional[Dict[str, Any]]:
    """
    The structured result behind a tool's text output, when there is one.

    Every SolidworksMCP tool answers with a JSON object carrying success,
    message and data. Reading it lets the UI show what actually happened
    instead of a wall of JSON, but a tool that answers in prose is still
    perfectly valid, so failure here is not an error.
    """
    stripped = (text or "").strip()
    if not stripped.startswith("{"):
        return None
    try:
        parsed = json.loads(stripped)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


class SolidWorksMCPClient:
    """A live session with the SolidworksMCP server."""

    def __init__(self, command: List[str],
                 cwd: Optional[str] = None,
                 tool_timeout: float = DEFAULT_TOOL_TIMEOUT):
        if not command:
            raise ValueError("No server command configured")
        self._command = list(command)
        self._cwd = cwd or os.path.dirname(
            os.path.dirname(os.path.abspath(__file__)))
        self._tool_timeout = tool_timeout

        self._queue: "asyncio.Queue[Optional[tuple]]" = asyncio.Queue()
        self._worker: Optional[asyncio.Task] = None
        self._stopping = False
        self._lifecycle = asyncio.Lock()
        self._ready: asyncio.Event = asyncio.Event()
        self._tools: List[Dict[str, Any]] = []
        self._error: Optional[str] = None
        self._server_info: Dict[str, Any] = {}

    # --- lifecycle -------------------------------------------------------
    async def start(self) -> None:
        """
        Launch the server and wait until its tools are known.

        Startup failure is recorded rather than raised, because a window that
        opens and says the server would not start is more useful than one
        that refuses to open.
        """
        async with self._lifecycle:
            if self._worker is not None and not self._worker.done():
                return
            self._queue = asyncio.Queue()
            self._ready = asyncio.Event()
            self._tools = []
            self._server_info = {}
            self._error = None
            self._stopping = False
            self._worker = asyncio.create_task(self._run(), name="mcp-session")
            try:
                await asyncio.wait_for(self._ready.wait(), STARTUP_TIMEOUT)
            except asyncio.TimeoutError:
                await self._stop_worker()
                self._error = (f"The MCP server did not start within "
                               f"{int(STARTUP_TIMEOUT)} seconds")
            except asyncio.CancelledError:
                await self._stop_worker()
                raise

    async def stop(self) -> None:
        """Close the session and wait for the child process to go."""
        async with self._lifecycle:
            await self._stop_worker()

    async def _stop_worker(self) -> None:
        worker = self._worker
        if worker is None:
            return
        self._stopping = True
        self._drain("MCP session stopping; queued call was not dispatched")
        self._queue.put_nowait(None)
        try:
            if not self._ready.is_set():
                worker.cancel()
            await asyncio.wait_for(asyncio.shield(worker), timeout=15)
        except asyncio.TimeoutError:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
        except asyncio.CancelledError:
            # A cancelled worker is normal during startup teardown, but
            # cancellation of the caller must propagate.
            if asyncio.current_task().cancelling() or not worker.cancelled():
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)
                raise
        finally:
            self._worker = None
            self._ready = asyncio.Event()
            self._tools = []
            self._server_info = {}
            self._drain("MCP session stopped")

    @property
    def connected(self) -> bool:
        return (self._worker is not None and not self._worker.done()
                and not self._stopping and self._ready.is_set()
                and self._error is None)

    @property
    def error(self) -> Optional[str]:
        return self._error

    @property
    def tools(self) -> List[Dict[str, Any]]:
        return list(self._tools)

    @property
    def server_info(self) -> Dict[str, Any]:
        return dict(self._server_info)

    def tool_names(self) -> List[str]:
        return [tool["name"] for tool in self._tools]

    # --- calling ---------------------------------------------------------
    async def call_tool(self, name: str,
                        arguments: Optional[Dict[str, Any]] = None,
                        timeout: Optional[float] = None) -> ToolOutcome:
        """
        Run one tool and wait for its result.

        A failed call comes back as an unsuccessful outcome, never as an
        exception: the model has to be told what went wrong so it can try
        something else, and an exception here would end the turn instead.
        """
        if not self.connected:
            return ToolOutcome(name, False,
                               text=self._error or "Not connected to the "
                                                   "SolidworksMCP server")
        loop = asyncio.get_running_loop()
        future: "asyncio.Future[ToolOutcome]" = loop.create_future()
        self._queue.put_nowait((name, arguments or {}, future,
                                self._tool_timeout if timeout is None else timeout))
        return await future

    # --- worker ----------------------------------------------------------
    async def _run(self) -> None:
        """Hold the session open and serve queued calls until told to stop."""
        parameters = StdioServerParameters(
            command=self._command[0],
            args=self._command[1:],
            cwd=self._cwd,
            env=dict(os.environ),
        )
        try:
            async with stdio_client(parameters) as (read, write):
                async with ClientSession(read, write) as session:
                    result = await session.initialize()
                    self._server_info = {
                        "name": getattr(getattr(result, "serverInfo", None),
                                        "name", "solidworks-mcp"),
                        "version": getattr(getattr(result, "serverInfo", None),
                                           "version", ""),
                    }
                    listed = await session.list_tools()
                    self._tools = [_tool_to_anthropic(tool)
                                   for tool in listed.tools]
                    self._error = None
                    self._ready.set()
                    await self._serve(session)
        except Exception as exc:  # noqa: BLE001 - reported, not raised
            logger.exception("MCP session ended")
            self._error = f"{type(exc).__name__}: {exc}"
        finally:
            self._tools = []
            self._server_info = {}
            self._ready.set()
            self._drain(self._error or "MCP session ended")

    async def _serve(self, session: ClientSession) -> None:
        """Take calls off the queue until a None arrives."""
        while True:
            item = await self._queue.get()
            if item is None:
                return
            name, arguments, future, timeout = item
            if future.done():
                continue
            try:
                outcome = await self._invoke(session, name, arguments, timeout)
            except asyncio.CancelledError:
                if not future.done():
                    future.set_result(ToolOutcome(
                        name, False, text="MCP session interrupted; SOLIDWORKS "
                        "may still be working. Verify document state before retrying."))
                raise
            except Exception as exc:  # noqa: BLE001 - handed to the caller
                outcome = ToolOutcome(name, False,
                                      text=f"{type(exc).__name__}: {exc}")
            if not future.done():
                future.set_result(outcome)

    async def _invoke(self, session: ClientSession, name: str,
                      arguments: Dict[str, Any],
                      timeout: float) -> ToolOutcome:
        try:
            result = await asyncio.wait_for(
                session.call_tool(name, arguments), timeout=timeout)
        except asyncio.TimeoutError:
            return ToolOutcome(
                name, False,
                text=(f"'{name}' did not finish within {int(timeout)} "
                      f"seconds. SOLIDWORKS may still be working on it, or "
                      f"may be waiting on a dialog."))
        return self._to_outcome(name, result)

    def _to_outcome(self, name: str, result: Any) -> ToolOutcome:
        """Flatten an MCP CallToolResult into text and images."""
        texts: List[str] = []
        images: List[Dict[str, Any]] = []
        for block in getattr(result, "content", []) or []:
            kind = getattr(block, "type", "")
            if kind == "text":
                texts.append(getattr(block, "text", "") or "")
            elif kind == "image":
                data = getattr(block, "data", "") or ""
                if len(data) > MAX_IMAGE_BYTES:
                    texts.append(f"(an image of {len(data)} bytes was too "
                                 f"large to include)")
                    continue
                images.append({
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": getattr(block, "mimeType",
                                              "image/png") or "image/png",
                        "data": data,
                    },
                })
        text = "\n".join(t for t in texts if t).strip()
        payload = _parse_payload(text)

        # isError marks a protocol-level failure. A tool that ran and
        # reported success: false in its own payload also failed, and the
        # UI should show both the same way.
        ok = not bool(getattr(result, "isError", False))
        if payload is not None and payload.get("success") is False:
            ok = False
        return ToolOutcome(name, ok, text=text, images=images, payload=payload)

    def _drain(self, message: str) -> None:
        """Fail every queued call after the session has gone."""
        while not self._queue.empty():
            item = self._queue.get_nowait()
            if not item:
                continue
            name, _arguments, future, _timeout = item
            if not future.done():
                future.set_result(ToolOutcome(name, False, text=message))
