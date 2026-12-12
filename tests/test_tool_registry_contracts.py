"""Regression tests for registry schema and dispatch contracts."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock
from solidworks_mcp import tool_registry as registry


class ToolRegistryContractTests(unittest.TestCase):
    def test_constraints_do_not_invent_missing_properties(self):
        tool = SimpleNamespace(name="chamfer_edges", inputSchema={
            "properties": {"distance": {"type": "number"}}})
        registry._apply_schema_constraints(tool)
        self.assertEqual(tool.inputSchema["properties"], {
            "distance": {"type": "number", "exclusiveMinimum": 0}})

    def test_dispatch_filters_wrapper_arguments_and_preserves_defaults(self):
        called = Mock(return_value={"success": True})
        def operation(depth=5, *, unit="mm"):
            return called(depth, unit)
        automation = SimpleNamespace(operation=operation)
        result = registry.dispatch_new_tool(automation, "operation", {
            "depth": 12, "unit": "inch", "budget": {"max_seconds": 2},
            "unexpected": "ignored"})
        self.assertEqual(result, {"success": True})
        called.assert_called_once_with(12, "inch")
        called.reset_mock()
        registry.dispatch_new_tool(automation, "operation", None)
        called.assert_called_once_with(5, "mm")

    def test_dispatch_propagates_operation_failure_without_retry(self):
        called = Mock(side_effect=RuntimeError("CAD operation failed"))
        def operation():
            return called()
        with self.assertRaisesRegex(RuntimeError, "CAD operation failed"):
            registry.dispatch_new_tool(SimpleNamespace(operation=operation),
                                       "operation", {})
        called.assert_called_once_with()
