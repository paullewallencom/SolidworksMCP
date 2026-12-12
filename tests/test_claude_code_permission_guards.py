"""Claude Code permission and connection safety without a live CLI."""
import asyncio
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch
from solidworks_mcp_app import claude_code_agent as mod


class ClaudePermissionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.agent = mod.ClaudeCodeAgent(lambda: None, ["python", "server.py"])
        self.context = NS(tool_use_id="call")
        self.name = mod.TOOL_PREFIX + "cut_extrude"

    async def test_approval_registered_before_publication(self):
        async def publish(event):
            if event["type"] == "tool_call":
                self.assertTrue(self.agent.gate.resolve("call", True))
        self.agent._publish = publish
        result = await self.agent._can_use_tool(self.name, {}, self.context)
        self.assertIsInstance(result, mod.PermissionResultAllow)
        self.assertFalse(self.agent.gate.pending)

    async def test_cancel_before_callback(self):
        self.agent.cancel()
        result = await self.agent._can_use_tool(self.name, {}, self.context)
        self.assertIsInstance(result, mod.PermissionResultDeny)

    async def test_cancel_after_approval(self):
        async def publish(event):
            if event["type"] == "tool_call":
                self.agent.gate.resolve("call", True)
            elif event["type"] == "tool_approved":
                self.agent.cancel()
        self.agent._publish = publish
        result = await self.agent._can_use_tool(self.name, {}, self.context)
        self.assertIsInstance(result, mod.PermissionResultDeny)
        self.assertFalse(self.agent.gate.pending)

    async def test_auto_approval_cancel_at_running(self):
        self.agent._auto_approve = True
        async def publish(event):
            if event["type"] == "tool_running":
                self.agent.cancel()
        self.agent._publish = publish
        result = await self.agent._can_use_tool(self.name, {}, self.context)
        self.assertIsInstance(result, mod.PermissionResultDeny)

    async def test_abandoned_permission_publication(self):
        async def publish(event):
            raise RuntimeError("closed")
        self.agent._publish = publish
        with self.assertRaisesRegex(RuntimeError, "closed"):
            await self.agent._can_use_tool(self.name, {}, self.context)
        self.assertFalse(self.agent.gate.pending)

    async def test_interrupt_targets_original_client(self):
        old = NS(interrupt=AsyncMock())
        new = NS(interrupt=AsyncMock())
        self.agent._client = old
        self.agent.cancel()
        self.agent._client = new
        await asyncio.sleep(0)
        old.interrupt.assert_awaited_once()
        new.interrupt.assert_not_awaited()

    async def test_failed_connect_closes_client(self):
        client = NS(connect=AsyncMock(side_effect=RuntimeError("broken")),
                    disconnect=AsyncMock())
        settings = NS(model="test", system_prompt_extra="", cli_path="")
        with patch.object(mod, "ClaudeSDKClient", return_value=client):
            with self.assertRaisesRegex(RuntimeError, "broken"):
                await self.agent._ensure_client(settings, NS(level="none"))
        client.disconnect.assert_awaited_once()
        self.assertIsNone(self.agent._client)

    async def test_retired_options_callback_denies(self):
        settings = NS(model="test", system_prompt_extra="", cli_path="")
        options = self.agent._options(settings, NS(level="low"))
        self.agent.reset()
        self.agent._cancelled = False
        result = await options.can_use_tool(self.name, {}, self.context)
        self.assertIsInstance(result, mod.PermissionResultDeny)
        self.assertFalse(self.agent.gate.pending)

    async def test_reset_at_effort_prevents_connection(self):
        self.agent._settings = lambda: NS(auto_approve=False, effort="auto")
        self.agent._ensure_client = AsyncMock()
        turn = self.agent.run_turn("inspect")
        self.assertEqual((await anext(turn))["type"], "effort")
        self.agent.reset()
        self.assertEqual((await anext(turn))["type"], "cancelled")
        await turn.aclose()
        self.agent._ensure_client.assert_not_awaited()
        self.assertFalse(self.agent.busy)

    async def test_abandoned_turn_start_closes_client(self):
        self.agent._settings = lambda: NS(auto_approve=False, effort="auto")
        client = NS(disconnect=AsyncMock(), query=AsyncMock())
        self.agent._client = client
        self.agent._ensure_client = AsyncMock(return_value=client)
        turn = self.agent.run_turn("inspect")
        await anext(turn)
        self.assertEqual((await anext(turn))["type"], "turn_start")
        await turn.aclose()
        client.query.assert_not_awaited()
        client.disconnect.assert_awaited_once()
        self.assertIsNone(self.agent._events)
        self.assertFalse(self.agent.busy)

    async def test_startup_error_clears_queue(self):
        self.agent._settings = lambda: NS(auto_approve=False, effort="auto")
        self.agent._ensure_client = AsyncMock(side_effect=RuntimeError("startup"))
        with self.assertLogs(mod.logger, level="ERROR"):
            events = [e async for e in self.agent.run_turn("inspect")]
        self.assertIn("startup", events[-1]["message"])
        self.assertIsNone(self.agent._events)

    async def test_reset_during_reader_drops_old_message(self):
        self.agent._events = asyncio.Queue()
        async def responses():
            self.agent.reset()
            yield object()
        client = NS(query=AsyncMock(), receive_response=responses)
        with patch.object(self.agent, "_translate") as translate:
            await self.agent._read(client, "inspect")
            translate.assert_not_called()
        self.assertIsNone(await self.agent._events.get())

    async def test_retired_callback_cannot_dispatch_after_approval(self):
        async def publish(event):
            if event["type"] == "tool_call":
                self.agent.gate.resolve("call", True)
            elif event["type"] == "tool_approved":
                self.agent.reset()
                self.agent._cancelled = False
        self.agent._publish = publish
        result = await self.agent._can_use_tool(self.name, {}, self.context)
        self.assertIsInstance(result, mod.PermissionResultDeny)

    async def test_disconnect_failure_is_logged(self):
        client = NS(disconnect=AsyncMock(side_effect=RuntimeError("closed")))
        with self.assertLogs(mod.logger, level="DEBUG"):
            await self.agent._close(client)
        client.disconnect.assert_awaited_once()

    async def test_interrupt_failure_is_logged(self):
        client = NS(interrupt=AsyncMock(side_effect=RuntimeError("closed")))
        with self.assertLogs(mod.logger, level="DEBUG"):
            await self.agent._interrupt(client)
        client.interrupt.assert_awaited_once()

    async def test_stop_detaches_client(self):
        client = NS(disconnect=AsyncMock())
        self.agent._client = client
        await self.agent.stop()
        self.assertIsNone(self.agent._client)
        self.assertTrue(self.agent._cancelled)
        client.disconnect.assert_awaited_once()

    async def test_connection_reuse(self):
        settings = NS(model="test", system_prompt_extra="", cli_path="")
        decision = NS(level="low")
        client = NS(connect=AsyncMock())
        self.agent._client = client
        self.agent._options_key = self.agent._options_signature(settings, decision)
        self.assertIs(await self.agent._ensure_client(settings, decision), client)
        client.connect.assert_not_awaited()

    async def test_cancel_during_connection(self):
        async def connect():
            self.agent.cancel()
        client = NS(connect=AsyncMock(side_effect=connect), disconnect=AsyncMock())
        settings = NS(model="test", system_prompt_extra="", cli_path="")
        with patch.object(mod, "ClaudeSDKClient", return_value=client):
            with self.assertRaisesRegex(RuntimeError, "cancelled"):
                await self.agent._ensure_client(settings, NS(level="low"))
        client.disconnect.assert_awaited_once()
        self.assertIsNone(self.agent._client)

    async def test_cancelled_startup_clears_queue(self):
        self.agent._settings = lambda: NS(auto_approve=False, effort="auto")
        self.agent._ensure_client = AsyncMock(side_effect=asyncio.CancelledError())
        with self.assertRaises(asyncio.CancelledError):
            async for _ in self.agent.run_turn("inspect"):
                pass
        self.assertIsNone(self.agent._events)
        self.assertFalse(self.agent.busy)

    async def test_replacement_closes_old_client_and_resumes(self):
        settings = NS(model="test", system_prompt_extra="shop", cli_path="")
        old = NS(disconnect=AsyncMock())
        new = NS(connect=AsyncMock(), disconnect=AsyncMock())
        self.agent._client = old
        self.agent._session_id = "session"
        with patch.object(mod, "ClaudeSDKClient", return_value=new) as factory:
            self.assertIs(await self.agent._ensure_client(settings, NS(level="low")), new)
        old.disconnect.assert_awaited_once()
        new.connect.assert_awaited_once()
        self.assertEqual(factory.call_args.args[0].resume, "session")
        self.assertIn("shop", factory.call_args.args[0].system_prompt)

    async def test_cancel_during_replacement(self):
        async def disconnect():
            self.agent.cancel()
        self.agent._client = NS(disconnect=AsyncMock(side_effect=disconnect))
        settings = NS(model="test", system_prompt_extra="", cli_path="")
        with patch.object(mod, "ClaudeSDKClient") as factory:
            with self.assertRaisesRegex(RuntimeError, "cancelled"):
                await self.agent._ensure_client(settings, NS(level="low"))
        factory.assert_not_called()

    async def test_reset_disconnects_old_client(self):
        client = NS(disconnect=AsyncMock())
        self.agent._client = client
        self.agent._session_id = "old"
        self.agent.reset()
        await asyncio.sleep(0)
        client.disconnect.assert_awaited_once()
        self.assertEqual(self.agent.transcript(), [{"role": "session", "content": ""}])

    async def test_cancel_at_turn_start(self):
        self.agent._settings = lambda: NS(auto_approve=False, effort="auto")
        client = NS(disconnect=AsyncMock(), query=AsyncMock())
        self.agent._client = client
        self.agent._ensure_client = AsyncMock(return_value=client)
        turn = self.agent.run_turn("inspect")
        await anext(turn)
        await anext(turn)
        self.agent._cancelled = True
        self.assertEqual((await anext(turn))["type"], "cancelled")
        await turn.aclose()
        client.query.assert_not_awaited()
        client.disconnect.assert_awaited_once()

    async def test_reader_error_reports_failure(self):
        self.agent._events = asyncio.Queue()
        client = NS(query=AsyncMock(side_effect=RuntimeError("transport")))
        with self.assertLogs(mod.logger, level="ERROR"):
            await self.agent._read(client, "inspect")
        self.assertTrue(self.agent._turn_failed)
        self.assertIn("transport", (await self.agent._events.get())["message"])
        self.assertIsNone(await self.agent._events.get())

    async def test_reader_cancellation_signals_end(self):
        self.agent._events = asyncio.Queue()
        client = NS(query=AsyncMock(side_effect=asyncio.CancelledError()))
        with self.assertRaises(asyncio.CancelledError):
            await self.agent._read(client, "inspect")
        self.assertIsNone(await self.agent._events.get())

    async def test_abandoned_reader_is_awaited(self):
        self.agent._settings = lambda: NS(auto_approve=False, effort="auto")
        finished = asyncio.Event()
        async def read(client, prompt):
            try:
                await self.agent._events.put({"type": "text_delta", "text": "partial"})
                await asyncio.Event().wait()
            finally:
                finished.set()
        client = NS(disconnect=AsyncMock())
        self.agent._client = client
        self.agent._ensure_client = AsyncMock(return_value=client)
        self.agent._read = read
        turn = self.agent.run_turn("inspect")
        await anext(turn)
        await anext(turn)
        self.assertEqual((await anext(turn))["type"], "text_delta")
        await turn.aclose()
        self.assertTrue(finished.is_set())
        client.disconnect.assert_awaited_once()

    def test_result_text_variants(self):
        self.assertEqual(mod._result_text(["raw", {"type": "image"}, {"type": "text", "text": "detail"}]), "raw\ndetail")
        self.assertEqual(mod._result_text(None), "")
        self.assertEqual(mod._summarize("", True), "done")
        self.assertEqual(mod._summarize("", False), "failed")

    async def test_stop_without_client(self):
        await self.agent.stop()
        self.assertTrue(self.agent._cancelled)
        self.assertIsNone(self.agent._client)

    async def test_current_options_callback_allows_read(self):
        settings = NS(model="test", system_prompt_extra="", cli_path="")
        options = self.agent._options(settings, NS(level="low"))
        result = await options.can_use_tool(mod.TOOL_PREFIX + "list_features", {}, self.context)
        self.assertIsInstance(result, mod.PermissionResultAllow)

    async def test_cancelled_permission_wait(self):
        self.agent._events = asyncio.Queue()
        task = asyncio.create_task(self.agent._can_use_tool(self.name, {}, self.context))
        await self.agent._events.get()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertFalse(self.agent.gate.pending)

    def test_unrecognized_stream_events(self):
        for event in [{}, {"type": "content_block_delta", "delta": {"type": "unknown"}}]:
            self.assertEqual(self.agent._translate(mod.StreamEvent(uuid="u", session_id="s", event=event)), [])

    def test_failed_result_reports_error(self):
        events = self.agent._translate(mod.ResultMessage(
            subtype="error", duration_ms=1, duration_api_ms=1, is_error=True,
            num_turns=1, session_id="s", result="failure"))
        self.assertTrue(self.agent._turn_failed)
        self.assertEqual(events[-2], {"type": "error", "message": "failure"})

    def test_non_tool_blocks_are_ignored(self):
        import claude_agent_sdk as sdk
        self.assertEqual(self.agent._translate(sdk.AssistantMessage(
            content=[sdk.TextBlock(text="hello")], model="test", session_id="s")), [])
        self.assertEqual(self.agent._translate(sdk.UserMessage(
            content=[sdk.TextBlock(text="hello")])), [])
        self.assertEqual(self.agent._translate(object()), [])

    def test_system_message_is_ignored(self):
        self.assertEqual(self.agent._translate(mod.SystemMessage(subtype="init", data={})), [])

    async def test_cancel_at_effort_finishes_generator(self):
        self.agent._settings = lambda: NS(auto_approve=False, effort="auto")
        self.agent._ensure_client = AsyncMock()
        turn = self.agent.run_turn("inspect")
        await anext(turn)
        self.agent.cancel()
        self.assertEqual((await anext(turn))["type"], "cancelled")
        with self.assertRaises(StopAsyncIteration):
            await anext(turn)
        self.agent._ensure_client.assert_not_awaited()
        self.assertFalse(self.agent.busy)

    async def test_reset_at_turn_start_finishes_without_double_disconnect(self):
        self.agent._settings = lambda: NS(auto_approve=False, effort="auto")
        client = NS(disconnect=AsyncMock(), query=AsyncMock())
        self.agent._client = client
        self.agent._ensure_client = AsyncMock(return_value=client)
        turn = self.agent.run_turn("inspect")
        await anext(turn)
        await anext(turn)
        self.agent.reset()
        self.assertEqual((await anext(turn))["type"], "cancelled")
        with self.assertRaises(StopAsyncIteration):
            await anext(turn)
        await asyncio.sleep(0)
        client.disconnect.assert_awaited_once()
        client.query.assert_not_awaited()
        self.assertEqual(self.agent._turns, 0)
        self.assertIsNone(self.agent._events)

    async def test_reader_finishes_without_event_consumer(self):
        async def responses():
            for item in ():
                yield item
        client = NS(query=AsyncMock(), receive_response=responses)
        await self.agent._read(client, "inspect")
        client.query.assert_awaited_once_with("inspect")
        self.assertIsNone(self.agent._events)
