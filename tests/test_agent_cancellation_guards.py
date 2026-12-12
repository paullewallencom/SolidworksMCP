"""Cancellation must prevent dispatch, not merely hide its result."""
import asyncio
import unittest
from contextlib import asynccontextmanager
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
from solidworks_mcp_app.agent import ChatAgent
from solidworks_mcp_app.mcp_client import ToolOutcome


class AgentCancellationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.mcp = NS(call_tool=AsyncMock(return_value=ToolOutcome("cut_extrude", True)))
        self.agent = ChatAgent(self.mcp, lambda: None)
        self.block = NS(id="call-1", name="cut_extrude", input={})

    async def collect(self, cancel_at, auto=False):
        results = []
        events = []
        async for event, result in self.agent._run_tool(self.block, NS(auto_approve=auto)):
            events.append(event["type"])
            if event["type"] == cancel_at:
                self.agent.cancel()
            elif event["type"] == "tool_call" and event["needs_approval"]:
                self.agent.gate.resolve(self.block.id, True)
            if result is not None:
                results.append(result)
        return events, results

    async def assert_blocked(self, cancel_at, auto=False):
        events, results = await self.collect(cancel_at, auto)
        self.mcp.call_tool.assert_not_awaited()
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["tool_use_id"], self.block.id)
        self.assertTrue(results[0]["is_error"])
        self.assertIn("tool_denied", events)
        self.assertFalse(self.agent.gate.pending)

    async def test_cancel_before_approval(self):
        await self.assert_blocked("tool_call")

    async def test_cancel_after_approval(self):
        await self.assert_blocked("tool_approved")

    async def test_cancel_at_running_event(self):
        await self.assert_blocked("tool_running")

    async def test_cancel_auto_approved(self):
        await self.assert_blocked("tool_call", True)

    async def test_subsequent_call_after_cancel(self):
        self.agent.cancel()
        await self.assert_blocked(None)

    async def test_uncancelled_approved_call_runs(self):
        events, results = await self.collect(None)
        self.mcp.call_tool.assert_awaited_once_with("cut_extrude", {})
        self.assertFalse(results[0]["is_error"])
        self.assertIn("tool_result", events)

    async def test_cancelled_multi_tool_turn_preserves_results(self):
        from solidworks_mcp_app.effort import resolve_effort
        blocks = [NS(type="tool_use", id="one", name="cut_extrude", input={}),
                  NS(type="tool_use", id="two", name="cut_extrude", input={})]
        for block in blocks:
            block.model_dump = lambda exclude_none=True, b=block: {
                "type": b.type, "id": b.id, "name": b.name, "input": b.input}
        final = NS(content=blocks, stop_reason="tool_use", usage=None)
        class Stream:
            async def __aiter__(self):
                if False:
                    yield None
            async def get_final_message(self):
                return final
        requests = []
        @asynccontextmanager
        async def stream(**kwargs):
            requests.append(kwargs)
            yield Stream()
        client = NS(messages=NS(stream=stream))
        self.mcp.tools = []
        settings = NS(auto_approve=True, max_tokens=4096, model="test",
                      system_prompt_extra="")
        decision = resolve_effort("read", "auto", 0, False)
        events = []
        async for event in self.agent._loop(client, settings, decision):
            events.append(event["type"])
            if event["type"] == "tool_result":
                self.agent.cancel()
        self.mcp.call_tool.assert_awaited_once()
        self.assertEqual(len(requests), 1)
        self.assertEqual(events[-1], "cancelled")
        results = self.agent.messages[-1]["content"]
        self.assertEqual([r["tool_use_id"] for r in results], ["one", "two"])
        self.assertFalse(results[0]["is_error"])
        self.assertTrue(results[1]["is_error"])

    async def test_abandoned_turn_clears_pending_approval(self):
        from unittest.mock import patch
        self.mcp.connected = True
        settings = NS(resolve_api_key=lambda: "test", effort="auto")
        self.agent._settings = lambda: settings
        client = NS(close=AsyncMock())
        self.agent._client_factory = lambda key: client
        async def loop(*args):
            self.agent.gate.request("pending", "cut_extrude", {})
            yield {"type": "tool_call"}
        with patch.object(self.agent, "_loop", loop):
            turn = self.agent.run_turn("test")
            await anext(turn)
            await anext(turn)
            self.assertTrue(self.agent.gate.pending)
            await turn.aclose()
        self.assertFalse(self.agent.gate.pending)
        self.assertFalse(self.agent.busy)
        client.close.assert_awaited_once()

    async def test_cancel_all_clears_already_resolved_request(self):
        request = self.agent.gate.request("resolved", "cut_extrude", {})
        self.assertTrue(self.agent.gate.resolve("resolved", True))
        self.agent.gate.cancel_all(False)
        self.assertTrue(await self.agent.gate.wait(request))
        self.assertFalse(self.agent.gate.pending)

    async def test_stream_event_variants(self):
        for kind, expected in [("thinking_delta", "thinking_delta"),
                               ("text_delta", "text_delta"),
                               ("other", None)]:
            result = self.agent._stream_event(NS(type="content_block_delta",
                delta=NS(type=kind, thinking="thought", text="text")))
            self.assertEqual(result["type"] if result else None, expected)
        self.assertEqual(self.agent._stream_event(NS(type="content_block_start",
            content_block=NS(type="thinking")))["type"], "thinking_start")
        self.assertIsNone(self.agent._stream_event(NS(type="content_block_start",
            content_block=NS(type="text"))))
        self.assertIsNone(self.agent._stream_event(NS(type="other")))
