"""Cancellation must prevent dispatch, not merely hide its result."""
import unittest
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
