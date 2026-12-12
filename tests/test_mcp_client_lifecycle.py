"""MCP session lifecycle tests using in-process transports, never live CAD."""
import asyncio
import unittest
from contextlib import asynccontextmanager
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from solidworks_mcp_app import mcp_client as mod


class LifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.client = mod.SolidWorksMCPClient(["python", "server.py"], cwd="test")
        self.session = NS(
            initialize=AsyncMock(return_value=NS(serverInfo=NS(name="test", version="1"))),
            list_tools=AsyncMock(return_value=NS(tools=[NS(name="read", description=" read ")])),
            call_tool=AsyncMock(return_value=NS(content=[NS(type="text", text='{"success": true}')]))
        )
        self.events = []

        @asynccontextmanager
        async def transport(params):
            self.params = params
            self.events.append("transport open")
            try:
                yield "read", "write"
            finally:
                self.events.append("transport close")

        @asynccontextmanager
        async def session(read, write):
            self.events.append("session open")
            try:
                yield self.session
            finally:
                self.events.append("session close")

        for name, replacement in [("stdio_client", transport), ("ClientSession", session)]:
            p = patch.object(mod, name, replacement)
            p.start()
            self.addCleanup(p.stop)
        self.addAsyncCleanup(self.client.stop)

    async def test_start_and_stop_close_in_reverse_order(self):
        await self.client.start()
        self.assertTrue(self.client.connected)
        self.assertEqual(self.client.tool_names(), ["read"])
        self.assertEqual(self.client.server_info, {"name": "test", "version": "1"})
        self.assertEqual(self.params.command, "python")
        self.assertEqual(self.params.args, ["server.py"])
        await self.client.stop()
        self.assertFalse(self.client.connected)
        self.assertEqual(self.client.tools, [])
        self.assertEqual(self.client.server_info, {})
        self.assertEqual(self.events, ["transport open", "session open", "session close", "transport close"])

    async def test_start_twice_reuses_worker(self):
        await self.client.start()
        worker = self.client._worker
        await self.client.start()
        self.assertIs(self.client._worker, worker)
        self.session.initialize.assert_awaited_once()

    async def test_stop_twice(self):
        await self.client.start()
        await self.client.stop()
        await self.client.stop()
        self.assertEqual(self.events.count("transport close"), 1)

    async def test_restart_uses_fresh_queue(self):
        await self.client.start()
        old = self.client._queue
        await self.client.stop()
        await self.client.start()
        self.assertIsNot(old, self.client._queue)
        self.assertTrue((await self.client.call_tool("read")).ok)

    async def test_initialize_failure_is_reported(self):
        self.session.initialize.side_effect = RuntimeError("broken")
        with self.assertLogs(mod.logger, level="ERROR"):
            await self.client.start()
        self.assertFalse(self.client.connected)
        self.assertIn("broken", self.client.error)
        self.assertFalse((await self.client.call_tool("read")).ok)

    async def test_list_failure_clears_metadata(self):
        self.session.list_tools.side_effect = RuntimeError("list broken")
        with self.assertLogs(mod.logger, level="ERROR"):
            await self.client.start()
        self.assertEqual(self.client.server_info, {})
        self.assertEqual(self.client.tools, [])

    async def test_startup_timeout_retires_worker(self):
        self.session.initialize.side_effect = asyncio.Event().wait
        with patch.object(mod, "STARTUP_TIMEOUT", 0.01):
            await self.client.start()
        self.assertIsNone(self.client._worker)
        self.assertFalse(self.client.connected)
        self.assertIn("did not start", self.client.error)
        self.assertIn("transport close", self.events)

    async def test_cancel_start_retires_worker(self):
        entered = asyncio.Event()
        async def initialize():
            entered.set()
            await asyncio.Event().wait()
        self.session.initialize.side_effect = initialize
        task = asyncio.create_task(self.client.start())
        await entered.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertIsNone(self.client._worker)
        self.assertIn("transport close", self.events)

    async def test_call_passes_arguments(self):
        await self.client.start()
        result = await self.client.call_tool("read", {"x": 1})
        self.assertTrue(result.ok)
        self.assertEqual(result.payload, {"success": True})
        self.session.call_tool.assert_awaited_once_with("read", {"x": 1})

    async def test_call_exception_is_outcome(self):
        await self.client.start()
        self.session.call_tool.side_effect = ValueError("bad call")
        result = await self.client.call_tool("read")
        self.assertFalse(result.ok)
        self.assertIn("ValueError: bad call", result.text)

    async def test_tool_timeout_warns_about_cad(self):
        await self.client.start()
        self.session.call_tool.side_effect = lambda *args: None
        async def blocked(*args):
            await asyncio.Event().wait()
        self.session.call_tool.side_effect = blocked
        result = await self.client.call_tool("read", timeout=0.01)
        self.assertFalse(result.ok)
        self.assertIn("may still be working", result.text)

    async def test_zero_timeout_is_not_replaced_with_default(self):
        await self.client.start()
        result = await self.client.call_tool("read", timeout=0)
        self.assertFalse(result.ok)
        self.session.call_tool.assert_not_awaited()

    async def test_shutdown_rejects_queued_and_new_calls(self):
        entered, release = asyncio.Event(), asyncio.Event()
        async def blocked(*args):
            entered.set()
            await release.wait()
            return NS(content=[])
        self.session.call_tool.side_effect = blocked
        await self.client.start()
        active = asyncio.create_task(self.client.call_tool("active"))
        await entered.wait()
        queued = asyncio.create_task(self.client.call_tool("queued"))
        await asyncio.sleep(0)
        stop = asyncio.create_task(self.client.stop())
        try:
            result = await asyncio.wait_for(queued, 1)
            self.assertFalse(result.ok)
            self.assertIn("not dispatched", result.text)
            self.assertFalse((await self.client.call_tool("new")).ok)
        finally:
            release.set()
            await stop
        self.assertTrue((await active).ok)
        self.session.call_tool.assert_awaited_once_with("active", {})

    async def test_cancelled_queued_call_is_never_dispatched(self):
        entered, release = asyncio.Event(), asyncio.Event()
        async def blocked(*args):
            entered.set()
            await release.wait()
            return NS(content=[])
        self.session.call_tool.side_effect = blocked
        await self.client.start()
        active = asyncio.create_task(self.client.call_tool("active"))
        await entered.wait()
        queued = asyncio.create_task(self.client.call_tool("queued"))
        await asyncio.sleep(0)
        queued.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await queued
        release.set()
        await active
        await self.client.stop()
        self.session.call_tool.assert_awaited_once_with("active", {})

    async def test_worker_cancellation_resolves_active_and_queued(self):
        entered = asyncio.Event()
        async def blocked(*args):
            entered.set()
            await asyncio.Event().wait()
        self.session.call_tool.side_effect = blocked
        await self.client.start()
        active = asyncio.create_task(self.client.call_tool("active"))
        await entered.wait()
        queued = asyncio.create_task(self.client.call_tool("queued"))
        await asyncio.sleep(0)
        self.client._worker.cancel()
        for task in (active, queued):
            result = await asyncio.wait_for(task, 1)
            self.assertFalse(result.ok)
        self.assertIn("Verify document state", active.result().text)
        self.assertFalse(self.client.connected)

    async def test_cancelled_active_caller_does_not_cancel_worker(self):
        entered, release = asyncio.Event(), asyncio.Event()
        async def blocked(*args):
            entered.set()
            await release.wait()
            return NS(content=[])
        self.session.call_tool.side_effect = blocked
        await self.client.start()
        active = asyncio.create_task(self.client.call_tool("active"))
        await entered.wait()
        active.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await active
        release.set()
        self.assertTrue((await self.client.call_tool("next")).ok)
        self.assertTrue(self.client.connected)

    async def test_drain_ignores_sentinel_and_completed_future(self):
        future = asyncio.get_running_loop().create_future()
        future.set_result("original")
        self.client._queue.put_nowait(None)
        self.client._queue.put_nowait(("read", {}, future, 1))
        self.client._drain("closed")
        self.assertEqual(future.result(), "original")
        self.assertTrue(self.client._queue.empty())

    async def test_restart_after_failed_start(self):
        self.session.initialize.side_effect = RuntimeError("broken")
        with self.assertLogs(mod.logger, level="ERROR"):
            await self.client.start()
        self.session.initialize.side_effect = None
        await self.client.start()
        self.assertTrue(self.client.connected)
        self.assertIsNone(self.client.error)

    async def test_shutdown_timeout_cancels_worker(self):
        entered = asyncio.Event()
        async def blocked(*args):
            entered.set()
            await asyncio.Event().wait()
        self.session.call_tool.side_effect = blocked
        await self.client.start()
        active = asyncio.create_task(self.client.call_tool("active"))
        await entered.wait()
        original = asyncio.wait_for
        async def fast_wait(awaitable, timeout):
            return await original(awaitable, 0.01 if timeout == 15 else timeout)
        with patch.object(mod.asyncio, "wait_for", fast_wait):
            await self.client.stop()
        self.assertIn("Verify document state", (await active).text)
        self.assertIsNone(self.client._worker)

    async def test_cancel_stop_propagates_and_retires_worker(self):
        entered = asyncio.Event()
        async def blocked(*args):
            entered.set()
            await asyncio.Event().wait()
        self.session.call_tool.side_effect = blocked
        await self.client.start()
        active = asyncio.create_task(self.client.call_tool("active"))
        await entered.wait()
        stop = asyncio.create_task(self.client.stop())
        await asyncio.sleep(0)
        stop.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await stop
        self.assertFalse((await active).ok)
        self.assertIsNone(self.client._worker)

    async def test_cancel_caller_then_worker(self):
        entered = asyncio.Event()
        async def blocked(*args):
            entered.set()
            await asyncio.Event().wait()
        self.session.call_tool.side_effect = blocked
        await self.client.start()
        active = asyncio.create_task(self.client.call_tool("active"))
        await entered.wait()
        active.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await active
        self.client._worker.cancel()
        await asyncio.gather(self.client._worker, return_exceptions=True)
        self.assertFalse(self.client.connected)

    async def test_drain_cancelled_future(self):
        future = asyncio.get_running_loop().create_future()
        future.cancel()
        self.client._queue.put_nowait(("read", {}, future, 1))
        self.client._drain("closed")
        self.assertTrue(future.cancelled())

    async def test_unknown_content_is_ignored(self):
        outcome = self.client._to_outcome("read", NS(content=[
            NS(type="resource", resource="ignored"),
            NS(type="text", text="actual result")]))
        self.assertEqual(outcome.text, "actual result")
        self.assertTrue(outcome.ok)
        self.assertEqual(outcome.images, [])

    async def test_start_cancellation_after_cleanup_returns(self):
        entered = asyncio.Event()
        async def initialize():
            entered.set()
            await asyncio.Event().wait()
        self.session.initialize.side_effect = initialize
        original = self.client._stop_worker
        async def cleanup():
            # Cleanup in a separate task has no inherited cancellation count.
            await asyncio.create_task(original())
        with patch.object(self.client, "_stop_worker", cleanup):
            task = asyncio.create_task(self.client.start())
            await entered.wait()
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertIsNone(self.client._worker)
        self.assertFalse(self.client.connected)
