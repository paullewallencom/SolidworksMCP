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
