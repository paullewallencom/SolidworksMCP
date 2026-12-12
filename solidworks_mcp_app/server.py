"""
HTTP Layer
----------
A small FastAPI application that the window talks to over localhost. It owns
one MCP client and one agent for the life of the process, serves the static
UI, and streams a turn as server-sent events.

It binds to 127.0.0.1 on a port the operating system picks, and is not meant
to be reachable from anywhere else: it may hold an API key and it drives a
CAD application on this machine. There is one conversation and no user
identity, because there is one window.

Which agent answers depends on the backend setting, and both speak the same
event protocol, so the interface does not know or care which one is running.
"""

import asyncio
import contextlib
import json
import logging
import os
from typing import Any, Dict, Optional

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sse_starlette.sse import EventSourceResponse

from . import APP_NAME, __version__
from .agent import ChatAgent
from .mcp_client import SolidWorksMCPClient
from .settings import Settings, load_settings, update_settings

logger = logging.getLogger(__name__)

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")

# The document banner polls this; it runs a real COM call, so it is cached
# briefly rather than asked on every keystroke.
DOCUMENT_CACHE_SECONDS = 3.0


class AppState:
    """Everything the process holds between requests."""

    def __init__(self):
        self.settings: Settings = load_settings()
        self.mcp: Optional[SolidWorksMCPClient] = None
        self.agent: Optional[Any] = None
        self._reset_session_status()

    def _reset_session_status(self) -> None:
        self._document: Dict[str, Any] = {}
        self._document_at: Optional[float] = None
        # Whether the MCP server is attached to a running SOLIDWORKS, which
        # is a different question from whether the MCP server is up: the
        # child process starts fine with no CAD application in sight.
        self.solidworks: Dict[str, Any] = {"connected": False,
                                           "message": "Not connected"}

    def current_settings(self) -> Settings:
        return self.settings

    def build_agent(self) -> Any:
        """
        The agent the backend setting asks for.

        The Claude Code backend is imported here rather than at module scope
        because its SDK is only needed when that backend is chosen, and an
        install that never uses it should not have to have it.
        """
        if self.settings.backend == "claude_code":
            from .claude_code_agent import ClaudeCodeAgent

            return ClaudeCodeAgent(self.current_settings,
                                   self.settings.server_command)
        return ChatAgent(self.mcp, self.current_settings)

    async def use_backend(self) -> None:
        """Swap the agent when the backend setting changed."""
        wanted = self.settings.backend
        if self.agent is not None and getattr(self.agent, "backend_id",
                                              None) == wanted:
            return
        old, self.agent = self.agent, None
        if old is not None:
            await _shutdown_agent(old)
        self.agent = self.build_agent()

    async def start(self) -> None:
        self._reset_session_status()
        try:
            self.mcp = SolidWorksMCPClient(self.settings.server_command)
            self.agent = self.build_agent()
            await self.mcp.start()
            if self.mcp.connected:
                # Attaching up front lets the UI report whether there is
                # anything to talk to before the first turn.
                outcome = await self.mcp.call_tool("connect_solidworks", {},
                                                   timeout=120)
                # Only the first line of the report belongs in the status bar.
                report = ((outcome.payload or {}).get("message")
                          or outcome.text or "").strip()
                self.solidworks = {
                    "connected": outcome.ok,
                    "message": (report.splitlines() or [""])[0][:200],
                    "version": ((outcome.payload or {}).get("data") or {}).get(
                        "version", ""),
                }
        except (Exception, asyncio.CancelledError):
            # Startup can fail after the child process has been launched.
            # Release partial state even when the caller cancels startup.
            try:
                await self.stop()
            except Exception:
                logger.exception("Failed to clean up after startup failure")
            raise

    async def stop(self) -> None:
        # Detach before awaiting cleanup so new requests cannot use resources
        # that are being shut down, and a repeated stop is harmless.
        agent, self.agent = self.agent, None
        mcp, self.mcp = self.mcp, None
        self._reset_session_status()
        try:
            if agent is not None:
                await _shutdown_agent(agent)
        finally:
            if mcp is not None:
                await mcp.stop()

    async def document(self, force: bool = False) -> Dict[str, Any]:
        """The active document, cached, for the status bar."""
        now = asyncio.get_running_loop().time()
        if (not force and self._document_at is not None
                and now - self._document_at < DOCUMENT_CACHE_SECONDS):
            return self._document
        mcp = self.mcp
        if not mcp or not mcp.connected:
            self._document = {}
            self._document_at = now
            return self._document
        outcome = await mcp.call_tool("get_document_info", {}, timeout=30)
        # A poll begun before reconnect must not repopulate the new session's
        # status with an old document or mark an unrelated session connected.
        if self.mcp is not mcp:
            return self._document
        data = (outcome.payload or {}).get("data") or {}
        self._document = data if outcome.ok else {}
        if outcome.ok:
            # A document answered, so the CAD session is alive whatever the
            # last connection attempt concluded.
            self.solidworks["connected"] = True
        self._document_at = now
        return self._document


async def _shutdown_agent(agent: Any) -> None:
    """Cancel a turn and release whatever the agent is holding."""
    agent.cancel()
    closer = getattr(agent, "stop", None)
    if closer is not None:
        await closer()


state = AppState()


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    await state.start()
    try:
        yield
    finally:
        await state.stop()


app = FastAPI(title=APP_NAME, version=__version__, lifespan=lifespan)


# --- status --------------------------------------------------------------
@app.get("/api/status")
async def status():
    mcp = state.mcp
    agent = state.agent
    return {
        "app": {"name": APP_NAME, "version": __version__},
        "server": {
            "connected": bool(mcp and mcp.connected),
            "error": mcp.error if mcp else "not started",
            "tool_count": len(mcp.tools) if mcp else 0,
            "info": mcp.server_info if mcp else {},
        },
        "solidworks": state.solidworks,
        "rate_limit": getattr(agent, "rate_limit", {}) if agent else {},
        "settings": state.settings.public_dict(),
        "busy": bool(agent and agent.busy),
        "pending_approvals": agent.gate.pending if agent else [],
    }


@app.get("/api/document")
async def document(force: bool = False):
    return {"document": await state.document(force=force)}


@app.get("/api/tools")
async def tools():
    mcp = state.mcp
    if not mcp:
        return {"tools": []}
    return {"tools": [{"name": tool["name"],
                       "description": tool["description"]}
                      for tool in mcp.tools]}


@app.post("/api/reconnect")
async def reconnect():
    """
    Restart the MCP server.

    SOLIDWORKS gets closed and reopened, machines go to sleep, and a COM
    session that has gone stale cannot be talked back to life. Restarting the
    child process is the honest fix and costs a few seconds.
    """
    await state.stop()
    await state.start()
    return await status()


# --- settings ------------------------------------------------------------
@app.get("/api/settings")
async def get_settings():
    return state.settings.public_dict()


@app.post("/api/settings")
async def post_settings(changes: Dict[str, Any]):
    state.settings = update_settings(changes)
    # Model and effort are read per turn, but the backend decides which agent
    # object exists at all, so a change there is applied now.
    if not (state.agent and state.agent.busy):
        await state.use_backend()
    return state.settings.public_dict()


# --- conversation --------------------------------------------------------
@app.post("/api/approve")
async def approve(body: Dict[str, Any]):
    agent = state.agent
    call_id = str(body.get("id") or "")
    approved = bool(body.get("approved"))
    if not agent or not agent.gate.resolve(call_id, approved):
        return JSONResponse({"ok": False,
                             "message": "No such pending call"},
                            status_code=404)
    return {"ok": True}


@app.post("/api/cancel")
async def cancel():
    if state.agent:
        state.agent.cancel()
    return {"ok": True}


@app.post("/api/reset")
async def reset():
    if state.agent:
        state.agent.reset()
    return {"ok": True}


@app.post("/api/chat")
async def chat(body: Dict[str, Any]):
    """
    Run one turn, streaming its events.

    The generator writes straight through to the browser, so the window shows
    the reasoning and the tool calls as they happen rather than after the
    turn is over. A disconnect cancels the turn: closing the window should
    not leave a loop running against the user's CAD session.
    """
    agent = state.agent
    prompt = (body.get("message") or "").strip()

    def packet(event: Dict[str, Any]) -> Dict[str, str]:
        return {"data": json.dumps(event, ensure_ascii=False, default=str)}

    async def events():
        if agent is None:
            yield packet({"type": "error",
                          "message": "The application is still starting"})
        elif not prompt:
            yield packet({"type": "error", "message": "Empty message"})
        else:
            try:
                async for event in agent.run_turn(prompt):
                    yield packet(event)
            except asyncio.CancelledError:
                # The browser went away mid-turn. Nothing more can be
                # streamed, and yielding during cancellation is an error, so
                # the loop is stopped and the exception passed on.
                agent.cancel()
                raise
        yield packet({"type": "done"})

    return EventSourceResponse(events())


# --- UI ------------------------------------------------------------------
@app.get("/")
async def index():
    return FileResponse(os.path.join(STATIC_DIR, "index.html"))


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
