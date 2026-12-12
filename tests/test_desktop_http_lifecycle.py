"""Desktop HTTP lifecycle and request guards, without starting CAD or a CLI."""

import asyncio
import json
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from solidworks_mcp_app.mcp_client import ToolOutcome
from solidworks_mcp_app.settings import Settings

# Importing the HTTP layer constructs its singleton. Keep that initial
# settings read isolated from the developer's real application settings.
with tempfile.TemporaryDirectory() as settings_home:
    with patch.dict(os.environ, {"LOCALAPPDATA": settings_home}):
        from solidworks_mcp_app import server


def fake_client(connected=True, outcome=None):
    return SimpleNamespace(
        connected=connected, error=None, tools=[], server_info={},
        start=AsyncMock(), stop=AsyncMock(),
        call_tool=AsyncMock(return_value=outcome),
    )


def fake_agent(backend_id="api", busy=False):
    return SimpleNamespace(
        backend_id=backend_id, busy=busy,
        cancel=Mock(), reset=Mock(), stop=AsyncMock(),
        gate=SimpleNamespace(pending=[], resolve=Mock(return_value=True)),
    )


class DesktopStateTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.settings = Settings(backend="api", server_command=["python", "mcp.py"])
        with patch.object(server, "load_settings", return_value=self.settings):
            self.state = server.AppState()
        self.client = fake_client()
        self.agent = fake_agent()

    def test_build_api_agent_uses_current_settings_and_client(self):
        self.state.mcp = self.client
        with patch.object(server, "ChatAgent") as factory:
            result = self.state.build_agent()
        factory.assert_called_once_with(self.client, self.state.current_settings)
        self.assertIs(result, factory.return_value)
        self.assertIs(self.state.current_settings(), self.settings)

    def test_build_claude_agent_is_lazy_and_uses_server_command(self):
        self.settings.backend = "claude_code"
        factory = Mock()
        module_name = "solidworks_mcp_app.claude_code_agent"
        with patch.dict(sys.modules, {module_name: SimpleNamespace(ClaudeCodeAgent=factory)}):
            result = self.state.build_agent()
        factory.assert_called_once_with(self.state.current_settings,
                                        self.settings.server_command)
        self.assertIs(result, factory.return_value)

    async def test_matching_backend_keeps_existing_agent(self):
        self.state.agent = self.agent
        with patch.object(self.state, "build_agent") as build:
            await self.state.use_backend()
        self.assertIs(self.state.agent, self.agent)
        build.assert_not_called()
        self.agent.cancel.assert_not_called()
        self.agent.stop.assert_not_awaited()

    async def test_switching_backend_releases_previous_agent(self):
        self.state.agent = self.agent
        self.settings.backend = "claude_code"
        new = fake_agent("claude_code")
        with patch.object(self.state, "build_agent", return_value=new):
            await self.state.use_backend()
        self.agent.cancel.assert_called_once_with()
        self.agent.stop.assert_awaited_once_with()
        self.assertIs(self.state.agent, new)

    async def test_missing_agent_is_built(self):
        with patch.object(self.state, "build_agent", return_value=self.agent):
            await self.state.use_backend()
        self.assertIs(self.state.agent, self.agent)

    async def _start_with(self, client):
        with patch.object(server, "SolidWorksMCPClient", return_value=client) as factory:
            with patch.object(self.state, "build_agent", return_value=self.agent):
                await self.state.start()
        factory.assert_called_once_with(self.settings.server_command)

    async def test_start_attaches_and_limits_status_to_first_line(self):
        message = "x" * 220 + "\nInternal diagnostics"
        self.client.call_tool.return_value = ToolOutcome(
            "connect_solidworks", True, text="fallback",
            payload={"message": message, "data": {"version": "34.5.2"}})
        await self._start_with(self.client)
        self.client.start.assert_awaited_once_with()
        self.client.call_tool.assert_awaited_once_with(
            "connect_solidworks", {}, timeout=120)
        self.assertIs(self.state.agent, self.agent)
        self.assertIs(self.state.mcp, self.client)
        self.assertEqual(self.state.solidworks, {
            "connected": True, "message": "x" * 200, "version": "34.5.2"})

    async def test_start_uses_text_when_structured_report_is_absent(self):
        self.client.call_tool.return_value = ToolOutcome(
            "connect_solidworks", False, text="  Unable to attach\nDetails")
        await self._start_with(self.client)
        self.assertEqual(self.state.solidworks, {
            "connected": False, "message": "Unable to attach", "version": ""})

    async def test_start_accepts_empty_connection_report(self):
        self.client.call_tool.return_value = ToolOutcome(
            "connect_solidworks", False, text="", payload={"message": "", "data": None})
        await self._start_with(self.client)
        self.assertEqual(self.state.solidworks, {
            "connected": False, "message": "", "version": ""})

    async def test_disconnected_start_discards_old_document_and_connection(self):
        self.state._document = {"title": "old.SLDPRT"}
        self.state._document_at = 100.0
        self.state.solidworks = {"connected": True, "version": "old"}
        self.client.connected = False
        await self._start_with(self.client)
        self.client.call_tool.assert_not_awaited()
        self.assertEqual(self.state._document, {})
        self.assertIsNone(self.state._document_at)
        self.assertEqual(self.state.solidworks, {
            "connected": False, "message": "Not connected"})

    async def test_failed_attachment_releases_partial_startup(self):
        self.client.call_tool.side_effect = RuntimeError("attach failed")
        with self.assertRaisesRegex(RuntimeError, "attach failed"):
            await self._start_with(self.client)
        self.agent.cancel.assert_called_once_with()
        self.agent.stop.assert_awaited_once_with()
        self.client.stop.assert_awaited_once_with()
        self.assertIsNone(self.state.agent)
        self.assertIsNone(self.state.mcp)
        self.assertFalse(self.state.solidworks["connected"])

    async def test_cancelled_startup_releases_partial_startup(self):
        self.client.start.side_effect = asyncio.CancelledError
        with self.assertRaises(asyncio.CancelledError):
            await self._start_with(self.client)
        self.agent.stop.assert_awaited_once_with()
        self.client.stop.assert_awaited_once_with()
        self.assertIsNone(self.state.mcp)

    async def test_cleanup_exception_preserves_primary_startup_error(self):
        self.client.start.side_effect = RuntimeError("startup failed")
        self.client.stop.side_effect = OSError("cleanup failed")
        with self.assertLogs(server.logger, level="ERROR") as captured:
            with self.assertRaisesRegex(RuntimeError, "startup failed"):
                await self._start_with(self.client)
        self.assertIn("Failed to clean up", "\n".join(captured.output))
        self.assertIsNone(self.state.mcp)
        self.assertIsNone(self.state.agent)

    async def test_stop_detaches_resources_before_cleanup_and_is_idempotent(self):
        self.state.agent, self.state.mcp = self.agent, self.client
        self.state._document = {"title": "old.SLDPRT"}
        self.state.solidworks["connected"] = True

        async def agent_stop():
            self.assertIsNone(self.state.agent)
            self.assertIsNone(self.state.mcp)
            self.assertEqual(self.state._document, {})
            self.assertFalse(self.state.solidworks["connected"])

        self.agent.stop.side_effect = agent_stop
        await self.state.stop()
        await self.state.stop()
        self.agent.cancel.assert_called_once_with()
        self.agent.stop.assert_awaited_once_with()
        self.client.stop.assert_awaited_once_with()

    async def test_agent_cleanup_failure_does_not_skip_child_shutdown(self):
        self.state.agent, self.state.mcp = self.agent, self.client
        self.agent.stop.side_effect = RuntimeError("agent cleanup")
        with self.assertRaisesRegex(RuntimeError, "agent cleanup"):
            await self.state.stop()
        self.client.stop.assert_awaited_once_with()
        self.assertIsNone(self.state.agent)
        self.assertIsNone(self.state.mcp)

    async def test_shutdown_supports_agent_without_async_stop(self):
        agent = SimpleNamespace(cancel=Mock())
        await server._shutdown_agent(agent)
        agent.cancel.assert_called_once_with()

    async def test_document_without_client_is_empty(self):
        self.assertEqual(await self.state.document(), {})
        self.assertIsNotNone(self.state._document_at)

    async def test_document_disconnected_drops_stale_cache(self):
        self.state.mcp = self.client
        self.client.connected = False
        self.state._document = {"title": "old.SLDPRT"}
        self.assertEqual(await self.state.document(force=True), {})
        self.client.call_tool.assert_not_awaited()

    async def test_document_caches_reads_and_force_bypasses_cache(self):
        self.state.mcp = self.client
        self.client.call_tool.return_value = ToolOutcome(
            "get_document_info", True, payload={"data": {"title": "first"}})
        self.assertEqual(await self.state.document(), {"title": "first"})
        self.assertTrue(self.state.solidworks["connected"])
        self.client.call_tool.return_value = ToolOutcome(
            "get_document_info", True, payload={"data": {"title": "second"}})
        self.assertEqual(await self.state.document(), {"title": "first"})
        self.client.call_tool.assert_awaited_once_with("get_document_info", {}, timeout=30)
        self.assertEqual(await self.state.document(force=True), {"title": "second"})
        self.assertEqual(self.client.call_tool.await_count, 2)

    async def test_expired_document_cache_is_refreshed(self):
        self.state.mcp = self.client
        self.state._document = {"title": "old"}
        self.state._document_at = (asyncio.get_running_loop().time()
                                   - server.DOCUMENT_CACHE_SECONDS - 1)
        self.client.call_tool.return_value = ToolOutcome(
            "get_document_info", True, payload={"data": {"title": "new"}})
        self.assertEqual(await self.state.document(), {"title": "new"})
        self.client.call_tool.assert_awaited_once()

    async def test_failed_document_poll_clears_stale_data(self):
        self.state.mcp = self.client
        self.state._document = {"title": "old"}
        self.client.call_tool.return_value = ToolOutcome(
            "get_document_info", False, payload={"data": {"title": "untrusted"}})
        self.assertEqual(await self.state.document(force=True), {})
        self.assertFalse(self.state.solidworks["connected"])

    async def test_inflight_document_poll_cannot_restore_old_session(self):
        self.state.mcp = self.client
        entered, release = asyncio.Event(), asyncio.Event()

        async def delayed(*args, **kwargs):
            entered.set()
            await release.wait()
            return ToolOutcome("get_document_info", True,
                               payload={"data": {"title": "obsolete"}})

        self.client.call_tool.side_effect = delayed
        pending = asyncio.create_task(self.state.document(force=True))
        try:
            await entered.wait()
            await self.state.stop()
            replacement = fake_client(connected=False)
            await self._start_with(replacement)
        finally:
            release.set()
            result = await pending
        self.assertEqual(result, {})
        self.assertEqual(self.state._document, {})
        self.assertFalse(self.state.solidworks["connected"])
        self.assertIs(self.state.mcp, replacement)
        self.assertIsNone(self.state._document_at)


class DesktopEndpointTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        with patch.object(server, "load_settings", return_value=Settings(backend="api")):
            self.state = server.AppState()
        self.agent = fake_agent()
        self.client = fake_client()
        patcher = patch.object(server, "state", self.state)
        patcher.start()
        self.addCleanup(patcher.stop)

    async def test_lifespan_starts_and_stops_even_if_request_scope_fails(self):
        with patch.object(self.state, "start", new_callable=AsyncMock) as start:
            with patch.object(self.state, "stop", new_callable=AsyncMock) as stop:
                with self.assertRaisesRegex(RuntimeError, "scope failed"):
                    async with server.lifespan(server.app):
                        start.assert_awaited_once_with()
                        stop.assert_not_awaited()
                        raise RuntimeError("scope failed")
                stop.assert_awaited_once_with()

    async def test_status_before_start_has_no_resource_handles(self):
        report = await server.status()
        self.assertEqual(report["server"], {
            "connected": False, "error": "not started",
            "tool_count": 0, "info": {}})
        self.assertFalse(report["busy"])
        self.assertEqual(report["pending_approvals"], [])
        self.assertEqual(report["rate_limit"], {})
        self.assertEqual(report["settings"], self.state.settings.public_dict())

    async def test_status_reports_connected_worker_and_pending_approvals(self):
        self.state.agent, self.state.mcp = self.agent, self.client
        self.client.tools = [{"name": "get_document_info"}]
        self.client.server_info = {"version": "6.5.31"}
        self.agent.busy = True
        self.agent.gate.pending = [{"id": "tool-1"}]
        self.agent.rate_limit = {"status": "allowed"}
        report = await server.status()
        self.assertEqual(report["server"], {"connected": True, "error": None,
                         "tool_count": 1, "info": {"version": "6.5.31"}})
        self.assertTrue(report["busy"])
        self.assertEqual(report["rate_limit"], {"status": "allowed"})
        self.assertEqual(report["pending_approvals"], [{"id": "tool-1"}])

    async def test_tools_returns_only_public_descriptions(self):
        self.assertEqual(await server.tools(), {"tools": []})
        self.state.mcp = self.client
        self.client.tools = [{"name": "read", "description": "Read model",
                              "input_schema": {"type": "object"}}]
        self.assertEqual(await server.tools(), {
            "tools": [{"name": "read", "description": "Read model"}]})

    async def test_reconnect_stops_old_session_before_starting_new_one(self):
        order = []

        async def stop():
            order.append("stop")

        async def start():
            order.append("start")

        with patch.object(self.state, "stop", side_effect=stop):
            with patch.object(self.state, "start", side_effect=start):
                response = await server.reconnect()
        self.assertEqual(order, ["stop", "start"])
        self.assertEqual(response, await server.status())

    async def test_settings_updates_idle_backend_but_not_busy_agent(self):
        self.assertEqual(await server.get_settings(), self.state.settings.public_dict())
        updated = Settings(backend="claude_code", model="test-model")
        with patch.object(server, "update_settings", return_value=updated) as save:
            with patch.object(self.state, "use_backend", new_callable=AsyncMock) as use:
                response = await server.post_settings({"backend": "claude_code"})
                use.assert_awaited_once_with()
                self.state.agent = self.agent
                self.agent.busy = True
                self.assertEqual(await server.post_settings({"model": "test-model"}),
                                 updated.public_dict())
                use.assert_awaited_once_with()
        self.assertEqual(response, updated.public_dict())
        self.assertIs(self.state.settings, updated)
        self.assertEqual(save.call_count, 2)

    async def test_approval_resolves_only_existing_pending_call(self):
        absent = await server.approve({"approved": True})
        self.assertEqual(absent.status_code, 404)
        self.state.agent = self.agent
        self.assertEqual(await server.approve({"id": "1", "approved": True}), {"ok": True})
        self.agent.gate.resolve.assert_called_with("1", True)
        self.assertEqual(await server.approve({"id": "2", "approved": False}), {"ok": True})
        self.agent.gate.resolve.assert_called_with("2", False)
        self.agent.gate.resolve.return_value = False
        missing = await server.approve({})
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(json.loads(missing.body), {
            "ok": False, "message": "No such pending call"})
        self.agent.gate.resolve.assert_called_with("", False)

    async def test_cancel_and_reset_are_safe_with_or_without_agent(self):
        self.assertEqual(await server.cancel(), {"ok": True})
        self.assertEqual(await server.reset(), {"ok": True})
        self.state.agent = self.agent
        self.assertEqual(await server.cancel(), {"ok": True})
        self.assertEqual(await server.reset(), {"ok": True})
        self.agent.cancel.assert_called_once_with()
        self.agent.reset.assert_called_once_with()

    async def _events(self, body):
        response = await server.chat(body)
        return [json.loads(packet["data"]) async for packet in response.body_iterator]

    async def test_chat_before_start_reports_error_and_done(self):
        self.assertEqual(await self._events({"message": "inspect"}), [
            {"type": "error", "message": "The application is still starting"},
            {"type": "done"}])

    async def test_chat_empty_message_never_invokes_agent(self):
        self.state.agent = self.agent
        self.agent.run_turn = Mock()
        self.assertEqual(await self._events({"message": "  "}), [
            {"type": "error", "message": "Empty message"}, {"type": "done"}])
        self.agent.run_turn.assert_not_called()

    async def test_chat_streams_events_in_order_and_trims_prompt(self):
        self.state.agent = self.agent

        async def turn(prompt):
            self.assertEqual(prompt, "inspect")
            yield {"type": "delta", "text": "geometry"}
            yield {"type": "delta", "text": "é"}

        self.agent.run_turn = turn
        self.assertEqual(await self._events({"message": " inspect "}), [
            {"type": "delta", "text": "geometry"},
            {"type": "delta", "text": "é"},
            {"type": "done"}])
        self.agent.cancel.assert_not_called()

    async def test_disconnect_cancels_agent_and_propagates_cancellation(self):
        self.state.agent = self.agent

        async def turn(prompt):
            yield {"type": "delta", "text": "first"}
            raise asyncio.CancelledError

        self.agent.run_turn = turn
        response = await server.chat({"message": "inspect"})
        iterator = response.body_iterator
        self.assertEqual(json.loads((await anext(iterator))["data"]),
                         {"type": "delta", "text": "first"})
        with self.assertRaises(asyncio.CancelledError):
            await anext(iterator)
        self.agent.cancel.assert_called_once_with()

    async def test_document_and_index_endpoints_return_the_real_shapes(self):
        with patch.object(self.state, "document", new_callable=AsyncMock,
                          return_value={"title": "part"}) as document:
            self.assertEqual(await server.document(force=True),
                             {"document": {"title": "part"}})
            document.assert_awaited_once_with(force=True)
        page = await server.index()
        self.assertEqual(page.path, os.path.join(server.STATIC_DIR, "index.html"))
        self.assertTrue(os.path.isfile(page.path))


if __name__ == "__main__":
    unittest.main()
