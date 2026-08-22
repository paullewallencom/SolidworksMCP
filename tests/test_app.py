"""
Tests for the desktop application.

The application has no CAD logic in it, so nothing here needs SOLIDWORKS,
COM, a network or an API key. What it does have is the part of the system a
user can get hurt by - which calls run without asking, which model answers,
how much thinking each request buys, and whether a refused call stays
refused - and that is what is covered.

The MCP client and the Anthropic client are both replaced by fakes: one
records the calls that reached SOLIDWORKS, the other replays a scripted
response. Everything between them is the real code.

The Claude Code backend is covered the same way, with real SDK message
objects fed through the translation and a stand-in for the client, so no
CLI is started and no subscription is spent by running the tests.
"""

import asyncio
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from solidworks_mcp_app import agent as agent_module
from solidworks_mcp_app import settings as settings_module
from solidworks_mcp_app.agent import ChatAgent
from solidworks_mcp_app.approval import (ApprovalGate, requires_approval,
                                         risk_level)
from solidworks_mcp_app.effort import (EFFORT_BUDGETS, classify_effort,
                                       resolve_effort, thinking_config)
from solidworks_mcp_app.mcp_client import (ToolOutcome, _parse_payload,
                                           _tool_to_anthropic,
                                           SolidWorksMCPClient)
from solidworks_mcp_app.settings import (Settings, load_settings,
                                         save_settings, update_settings)

try:
    import claude_agent_sdk as sdk

    from solidworks_mcp_app.claude_code_agent import (ClaudeCodeAgent,
                                                      _reports_failure,
                                                      base_tool_name)
    HAVE_SDK = True
except ImportError:  # pragma: no cover - the backend is an optional install
    HAVE_SDK = False


def run(coroutine):
    return asyncio.run(coroutine)


# ============================================================================
# Effort
# ============================================================================

class EffortTests(unittest.TestCase):
    def test_an_empty_request_buys_no_thinking(self):
        decision = classify_effort("   ")
        self.assertEqual(decision.level, "none")
        self.assertIsNone(decision.budget_tokens)

    def test_reading_the_model_stays_cheap(self):
        for prompt in ("Aktif dokümandaki feature'ları listele",
                       "How many bodies are in this part?",
                       "Malzemesi nedir"):
            self.assertIn(classify_effort(prompt).level, ("none", "low"),
                          prompt)

    def test_changing_the_model_costs_more_than_reading_it(self):
        reading = classify_effort("Delikleri listele")
        writing = classify_effort("Plakaya 6 mm delik aç")
        self.assertGreater(writing.score, reading.score)

    def test_a_multi_step_sheet_metal_job_thinks_hard(self):
        decision = classify_effort(
            "2 mm sac parça oluştur, sonra kenarlara flange ekle ve "
            "açınımı DXF olarak dışa aktar")
        self.assertIn(decision.level, ("high", "max"))

    def test_an_open_ended_request_thinks_hardest(self):
        decision = classify_effort(
            "Bu montajı sen tasarla, en uygun imalat paketini oluştur ve "
            "optimize et. Sonra paftasını hazırla.")
        self.assertEqual(decision.level, "max")

    def test_turkish_spelling_with_diacritics_matches_the_tables(self):
        with_marks = classify_effort("Bir daire çiz")
        without = classify_effort("Bir daire ciz")
        self.assertEqual(with_marks.score, without.score)

    def test_a_failed_previous_turn_raises_the_budget(self):
        calm = classify_effort("Delik aç")
        after_failure = classify_effort("Delik aç", last_turn_failed=True)
        self.assertGreater(after_failure.score, calm.score)
        self.assertIn("the previous turn failed", after_failure.reasons)

    def test_a_long_request_raises_the_budget(self):
        short = classify_effort("Plaka oluştur")
        long = classify_effort("Plaka oluştur " + "ve kenarını yuvarla " * 12)
        self.assertGreater(long.score, short.score)

    def test_a_named_file_counts_as_real_work(self):
        self.assertGreater(
            classify_effort(r"C:\Parts\Bracket.SLDPRT dosyasını aç").score,
            classify_effort("Dosyayı aç").score)

    def test_every_reason_is_recorded(self):
        decision = classify_effort("Montaj oluştur, sonra paftasını çıkar")
        self.assertTrue(decision.reasons)
        self.assertEqual(decision.as_dict()["level"], decision.level)

    def test_a_manual_level_overrides_the_classifier(self):
        decision = resolve_effort("Delikleri listele", "max")
        self.assertEqual(decision.level, "max")
        self.assertFalse(decision.automatic)
        self.assertEqual(decision.reasons, ["set manually"])

    def test_an_unknown_setting_falls_back_to_automatic(self):
        decision = resolve_effort("Plaka oluştur", "enormous")
        self.assertTrue(decision.automatic)

    def test_auto_classifies(self):
        self.assertTrue(resolve_effort("Plaka oluştur", "auto").automatic)

    def test_thinking_is_off_when_no_budget_was_bought(self):
        self.assertIsNone(thinking_config(resolve_effort("", "none")))

    def test_thinking_config_is_what_the_api_expects(self):
        config = thinking_config(resolve_effort("x", "high"))
        self.assertEqual(config["type"], "enabled")
        self.assertGreaterEqual(config["budget_tokens"], 1024)

    def test_every_budget_clears_the_api_minimum(self):
        for level, budget in EFFORT_BUDGETS.items():
            if budget is not None:
                self.assertGreaterEqual(budget, 1024, level)


# ============================================================================
# Settings
# ============================================================================

class SettingsTests(unittest.TestCase):
    def _path(self, root):
        return os.path.join(root, "app.json")

    def test_missing_file_gives_defaults(self):
        with tempfile.TemporaryDirectory() as root:
            loaded = load_settings(self._path(root))
            self.assertEqual(loaded.model, settings_module.DEFAULT_MODEL)
            self.assertEqual(loaded.effort, "auto")
            self.assertFalse(loaded.auto_approve)

    def test_a_corrupt_file_does_not_stop_the_application(self):
        with tempfile.TemporaryDirectory() as root:
            path = self._path(root)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("{not json")
            self.assertEqual(load_settings(path).effort, "auto")

    def test_a_file_that_is_not_an_object_gives_defaults(self):
        with tempfile.TemporaryDirectory() as root:
            path = self._path(root)
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(["nonsense"], handle)
            self.assertEqual(load_settings(path).model,
                             settings_module.DEFAULT_MODEL)

    def test_settings_survive_a_round_trip(self):
        with tempfile.TemporaryDirectory() as root:
            path = self._path(root)
            save_settings(Settings(model="claude-opus-5", effort="high",
                                   auto_approve=True), path)
            loaded = load_settings(path)
            self.assertEqual(loaded.model, "claude-opus-5")
            self.assertEqual(loaded.effort, "high")
            self.assertTrue(loaded.auto_approve)

    def test_an_unknown_effort_is_reset_to_automatic(self):
        self.assertEqual(Settings(effort="ludicrous").normalized().effort,
                         "auto")

    def test_max_tokens_is_clamped_to_a_usable_range(self):
        self.assertEqual(Settings(max_tokens=10).normalized().max_tokens,
                         settings_module.MIN_MAX_TOKENS)
        self.assertEqual(Settings(max_tokens=10 ** 9).normalized().max_tokens,
                         settings_module.MAX_MAX_TOKENS)
        self.assertEqual(Settings(max_tokens="nope").normalized().max_tokens,
                         settings_module.DEFAULT_MAX_TOKENS)

    def test_an_empty_server_command_falls_back_to_the_bundled_server(self):
        command = Settings(server_command=[]).normalized().server_command
        self.assertTrue(command[-1].endswith("solidworks_mcp_server.py"))

    def test_an_unknown_field_in_the_file_is_ignored(self):
        loaded = Settings.from_dict({"model": "claude-opus-5",
                                     "colour": "green"})
        self.assertEqual(loaded.model, "claude-opus-5")

    def test_a_partial_update_leaves_the_rest_alone(self):
        with tempfile.TemporaryDirectory() as root:
            path = self._path(root)
            save_settings(Settings(model="claude-opus-5", effort="low"), path)
            updated = update_settings({"effort": "high"}, path)
            self.assertEqual(updated.model, "claude-opus-5")
            self.assertEqual(updated.effort, "high")

    def test_an_empty_key_in_an_update_does_not_erase_the_stored_one(self):
        with tempfile.TemporaryDirectory() as root:
            path = self._path(root)
            save_settings(Settings(api_key="sk-stored"), path)
            updated = update_settings({"api_key": "  "}, path)
            self.assertEqual(updated.api_key, "sk-stored")

    def test_clearing_the_key_is_explicit(self):
        with tempfile.TemporaryDirectory() as root:
            path = self._path(root)
            save_settings(Settings(api_key="sk-stored"), path)
            self.assertEqual(update_settings({"clear_api_key": True},
                                             path).api_key, "")

    def test_the_environment_key_wins_over_a_saved_one(self):
        stored = Settings(api_key="sk-file")
        original = os.environ.get(settings_module.API_KEY_ENV)
        os.environ[settings_module.API_KEY_ENV] = "sk-env"
        try:
            self.assertEqual(stored.resolve_api_key(), "sk-env")
            self.assertEqual(stored.api_key_source(), "environment")
        finally:
            if original is None:
                del os.environ[settings_module.API_KEY_ENV]
            else:
                os.environ[settings_module.API_KEY_ENV] = original

    def test_the_key_is_never_handed_to_the_interface(self):
        public = Settings(api_key="sk-secret").public_dict()
        self.assertNotIn("api_key", public)
        self.assertTrue(public["has_api_key"])
        self.assertIn("models", public)
        self.assertIn("auto", public["effort_choices"])

    def test_a_missing_key_is_reported_as_missing(self):
        original = os.environ.pop(settings_module.API_KEY_ENV, None)
        try:
            public = Settings().public_dict()
            self.assertFalse(public["has_api_key"])
            self.assertIsNone(public["api_key_source"])
        finally:
            if original is not None:
                os.environ[settings_module.API_KEY_ENV] = original


# ============================================================================
# Approval
# ============================================================================

class ApprovalTests(unittest.TestCase):
    def test_reading_the_model_runs_without_asking(self):
        for name in ("list_features", "get_document_info", "list_bodies",
                     "find_where_used", "get_mass_properties"):
            self.assertFalse(requires_approval(name, {}), name)

    def test_changing_the_model_is_always_asked_about(self):
        for name in ("extrude_sketch", "cut_extrude", "add_mate",
                     "export_flat_pattern", "create_base_flange"):
            self.assertTrue(requires_approval(name, {}), name)

    def test_a_tool_nobody_knows_is_treated_as_dangerous(self):
        self.assertTrue(requires_approval("some_future_tool", {}))

    def test_tracing_an_image_without_committing_it_changes_nothing(self):
        self.assertFalse(requires_approval(
            "image_to_sketch", {"commit": {"mode": "analyze_only"}}))
        self.assertFalse(requires_approval(
            "image_to_sketch", {"commit": {"mode": "preview"}}))
        self.assertTrue(requires_approval("image_to_sketch", {}))

    def test_the_interface_is_told_how_loud_to_be(self):
        self.assertEqual(risk_level("list_features", {}), "read")
        self.assertEqual(risk_level("extrude_sketch", {}), "write")
        self.assertEqual(risk_level("execute_python", {}), "high")

    def test_a_pending_call_waits_for_an_answer(self):
        async def scenario():
            gate = ApprovalGate()
            request = gate.request("id-1", "extrude_sketch", {"depth": 5})
            self.assertEqual(gate.pending[0]["name"], "extrude_sketch")
            waiter = asyncio.create_task(gate.wait(request))
            await asyncio.sleep(0)
            self.assertTrue(gate.resolve("id-1", True))
            self.assertTrue(await waiter)
            self.assertEqual(gate.pending, [])

        run(scenario())

    def test_a_refusal_comes_back_as_a_refusal(self):
        async def scenario():
            gate = ApprovalGate()
            request = gate.request("id-2", "delete_feature", {})
            waiter = asyncio.create_task(gate.wait(request))
            await asyncio.sleep(0)
            gate.resolve("id-2", False)
            self.assertFalse(await waiter)

        run(scenario())

    def test_answering_a_call_nobody_made_is_reported(self):
        async def scenario():
            self.assertFalse(ApprovalGate().resolve("nope", True))

        run(scenario())

    def test_abandoning_a_turn_refuses_everything_still_waiting(self):
        async def scenario():
            gate = ApprovalGate()
            request = gate.request("id-3", "cut_extrude", {})
            waiter = asyncio.create_task(gate.wait(request))
            await asyncio.sleep(0)
            gate.cancel_all()
            self.assertFalse(await waiter)

        run(scenario())


# ============================================================================
# MCP client
# ============================================================================

class FakeBlock:
    def __init__(self, **fields):
        self.__dict__.update(fields)


class FakeCallResult:
    def __init__(self, content, is_error=False):
        self.content = content
        self.isError = is_error


class McpClientTests(unittest.TestCase):
    def _client(self):
        return SolidWorksMCPClient(["python", "server.py"])

    def test_a_tool_description_becomes_an_anthropic_tool(self):
        tool = FakeBlock(name="extrude_sketch", description=" Extrude ",
                         inputSchema={"type": "object", "properties": {}})
        converted = _tool_to_anthropic(tool)
        self.assertEqual(converted["name"], "extrude_sketch")
        self.assertEqual(converted["description"], "Extrude")
        self.assertEqual(converted["input_schema"]["type"], "object")

    def test_a_tool_without_a_schema_still_converts(self):
        converted = _tool_to_anthropic(FakeBlock(name="x", description=None,
                                                 inputSchema=None))
        self.assertEqual(converted["input_schema"]["type"], "object")

    def test_the_structured_payload_is_read_when_there_is_one(self):
        payload = _parse_payload('{"success": true, "message": "ok"}')
        self.assertTrue(payload["success"])

    def test_prose_output_is_not_forced_into_json(self):
        self.assertIsNone(_parse_payload("Extrusion created"))
        self.assertIsNone(_parse_payload('{"broken'))
        self.assertIsNone(_parse_payload("[1, 2]"))

    def test_a_result_carries_its_text_and_its_images(self):
        result = FakeCallResult([
            FakeBlock(type="text", text='{"success": true, "message": "Done"}'),
            FakeBlock(type="image", data="AAAA", mimeType="image/png"),
        ])
        outcome = self._client()._to_outcome("take_screenshot", result)
        self.assertTrue(outcome.ok)
        self.assertEqual(outcome.payload["message"], "Done")
        self.assertEqual(len(outcome.images), 1)
        self.assertEqual(outcome.images[0]["source"]["media_type"],
                         "image/png")

    def test_the_report_is_read_before_the_picture(self):
        outcome = ToolOutcome("t", True, text="report",
                              images=[{"type": "image"}])
        blocks = outcome.content_blocks()
        self.assertEqual(blocks[0]["type"], "text")
        self.assertEqual(blocks[1]["type"], "image")

    def test_a_silent_tool_still_says_something(self):
        self.assertEqual(ToolOutcome("t", True).content_blocks(),
                         [{"type": "text", "text": "(no output)"}])

    def test_a_protocol_error_is_a_failure(self):
        result = FakeCallResult([FakeBlock(type="text", text="boom")],
                                is_error=True)
        self.assertFalse(self._client()._to_outcome("x", result).ok)

    def test_a_tool_that_reports_its_own_failure_is_a_failure(self):
        result = FakeCallResult([FakeBlock(
            type="text",
            text='{"success": false, "message": "No document open"}')])
        outcome = self._client()._to_outcome("list_features", result)
        self.assertFalse(outcome.ok)
        self.assertEqual(outcome.payload["message"], "No document open")

    def test_an_image_too_large_to_send_is_described_instead(self):
        big = "x" * (5 * 1024 * 1024)
        result = FakeCallResult([FakeBlock(type="image", data=big,
                                           mimeType="image/png")])
        outcome = self._client()._to_outcome("take_screenshot", result)
        self.assertEqual(outcome.images, [])
        self.assertIn("too", outcome.text)

    def test_a_call_before_the_session_is_up_fails_rather_than_hangs(self):
        async def scenario():
            outcome = await self._client().call_tool("list_features", {})
            self.assertFalse(outcome.ok)
            self.assertIn("Not connected", outcome.text)

        run(scenario())

    def test_a_client_needs_something_to_run(self):
        with self.assertRaises(ValueError):
            SolidWorksMCPClient([])


# ============================================================================
# Agent loop
# ============================================================================

class FakeMcp:
    """An MCP client that records calls and answers from a script."""

    def __init__(self, outcomes=None, tools=None):
        self.connected = True
        self.error = None
        self.tools = tools or [{"name": "extrude_sketch", "description": "",
                                "input_schema": {"type": "object"}}]
        self.calls = []
        self._outcomes = outcomes or {}

    async def call_tool(self, name, arguments=None, timeout=None):
        self.calls.append((name, arguments))
        return self._outcomes.get(
            name, ToolOutcome(name, True, text='{"success": true, '
                                               '"message": "Done"}',
                              payload={"success": True, "message": "Done"}))


class ScriptedMessage:
    """A final message in the shape the agent reads."""

    def __init__(self, content, stop_reason="end_turn"):
        self.content = content
        self.stop_reason = stop_reason
        self.usage = FakeBlock(input_tokens=10, output_tokens=5)


class ScriptedBlock:
    def __init__(self, **fields):
        self.__dict__.update(fields)

    def model_dump(self, exclude_none=False):
        return dict(self.__dict__)


class ScriptedStream:
    def __init__(self, events, message):
        self._events = events
        self._message = message

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def __aiter__(self):
        self._index = 0
        return self

    async def __anext__(self):
        if self._index >= len(self._events):
            raise StopAsyncIteration
        event = self._events[self._index]
        self._index += 1
        return event

    async def get_final_message(self):
        return self._message


class ScriptedMessages:
    def __init__(self, responses):
        self._responses = list(responses)
        self.requests = []

    def stream(self, **kwargs):
        self.requests.append(kwargs)
        events, message = self._responses.pop(0)
        return ScriptedStream(events, message)


class ScriptedAnthropic:
    def __init__(self, responses):
        self.messages = ScriptedMessages(responses)
        self.closed = False

    async def close(self):
        self.closed = True


def text_response(text):
    events = [FakeBlock(type="content_block_delta",
                        delta=FakeBlock(type="text_delta", text=text))]
    message = ScriptedMessage([ScriptedBlock(type="text", text=text)])
    return events, message


def tool_response(name, arguments, call_id="call-1"):
    block = ScriptedBlock(type="tool_use", id=call_id, name=name,
                          input=arguments)
    events = [FakeBlock(type="content_block_start", content_block=block)]
    return events, ScriptedMessage([block], stop_reason="tool_use")


class AgentTests(unittest.TestCase):
    def _agent(self, responses, mcp=None, **overrides):
        options = {"api_key": "sk-test"}
        options.update(overrides)
        configured = Settings(**options).normalized()
        client = ScriptedAnthropic(responses)
        chat = ChatAgent(mcp or FakeMcp(), lambda: configured,
                         client_factory=lambda key: client)
        return chat, client

    def _collect(self, chat, prompt, answer=None):
        """Run a turn, answering the first approval with `answer`."""
        async def scenario():
            events = []
            async for event in chat.run_turn(prompt):
                events.append(event)
                if event.get("type") == "tool_call" and \
                        event.get("needs_approval") and answer is not None:
                    chat.gate.resolve(event["id"], answer)
            return events

        return run(scenario())

    def _types(self, events):
        return [event["type"] for event in events]

    # --- guards ----------------------------------------------------------
    def test_a_turn_without_a_key_says_so_instead_of_failing_later(self):
        original = os.environ.pop(settings_module.API_KEY_ENV, None)
        try:
            chat, _ = self._agent([text_response("hi")], api_key="")
            events = self._collect(chat, "merhaba")
            self.assertEqual(events[0]["type"], "error")
            self.assertIn("API key", events[0]["message"])
        finally:
            if original is not None:
                os.environ[settings_module.API_KEY_ENV] = original

    def test_a_turn_without_a_session_says_so(self):
        mcp = FakeMcp()
        mcp.connected = False
        mcp.error = "SOLIDWORKS is not running"
        chat, _ = self._agent([text_response("hi")], mcp=mcp)
        events = self._collect(chat, "plaka oluştur")
        self.assertEqual(events[0]["type"], "error")
        self.assertIn("SOLIDWORKS is not running", events[0]["message"])

    # --- a plain answer --------------------------------------------------
    def test_a_plain_answer_streams_and_ends(self):
        chat, _ = self._agent([text_response("Merhaba")])
        events = self._collect(chat, "merhaba")
        kinds = self._types(events)
        self.assertIn("effort", kinds)
        self.assertIn("text_delta", kinds)
        self.assertEqual(kinds[-1], "turn_end")

    def test_the_chosen_effort_is_announced_first(self):
        chat, _ = self._agent([text_response("ok")])
        events = self._collect(chat, "feature listesini göster")
        self.assertEqual(events[0]["type"], "effort")
        self.assertIn("level", events[0])

    def test_the_conversation_is_kept(self):
        chat, _ = self._agent([text_response("Merhaba")])
        self._collect(chat, "merhaba")
        self.assertEqual(chat.transcript()[0]["role"], "user")
        self.assertEqual(chat.transcript()[1]["role"], "assistant")

    def test_a_new_conversation_forgets_the_old_one(self):
        chat, _ = self._agent([text_response("Merhaba")])
        self._collect(chat, "merhaba")
        chat.reset()
        self.assertEqual(chat.transcript(), [])

    def test_the_model_and_the_tools_are_sent(self):
        chat, client = self._agent([text_response("ok")],
                                   model="claude-opus-5")
        self._collect(chat, "merhaba")
        request = client.messages.requests[0]
        self.assertEqual(request["model"], "claude-opus-5")
        self.assertEqual(request["tools"][0]["name"], "extrude_sketch")

    def test_shop_conventions_reach_the_system_prompt(self):
        chat, client = self._agent([text_response("ok")],
                                   system_prompt_extra="Always use S235.")
        self._collect(chat, "merhaba")
        self.assertIn("Always use S235.",
                      client.messages.requests[0]["system"])

    def test_a_pinned_effort_becomes_a_thinking_budget(self):
        chat, client = self._agent([text_response("ok")], effort="high")
        self._collect(chat, "merhaba")
        thinking = client.messages.requests[0]["thinking"]
        self.assertEqual(thinking["type"], "enabled")
        self.assertEqual(thinking["budget_tokens"], EFFORT_BUDGETS["high"])

    def test_no_thinking_is_sent_when_none_was_bought(self):
        chat, client = self._agent([text_response("ok")], effort="none")
        self._collect(chat, "merhaba")
        self.assertNotIn("thinking", client.messages.requests[0])

    def test_the_answer_always_has_room_beside_the_thinking(self):
        chat, client = self._agent([text_response("ok")], effort="max",
                                   max_tokens=settings_module.MIN_MAX_TOKENS)
        self._collect(chat, "merhaba")
        request = client.messages.requests[0]
        self.assertGreater(request["max_tokens"],
                           request["thinking"]["budget_tokens"])

    # --- tools -----------------------------------------------------------
    def test_an_approved_call_runs_against_solidworks(self):
        mcp = FakeMcp()
        chat, _ = self._agent(
            [tool_response("extrude_sketch", {"depth": 10}),
             text_response("Hazır")], mcp=mcp)
        events = self._collect(chat, "plaka oluştur", answer=True)

        self.assertEqual(mcp.calls, [("extrude_sketch", {"depth": 10})])
        kinds = self._types(events)
        self.assertIn("tool_approved", kinds)
        self.assertIn("tool_result", kinds)

    def test_a_refused_call_never_reaches_solidworks(self):
        mcp = FakeMcp()
        chat, _ = self._agent(
            [tool_response("cut_extrude", {"depth": 10}),
             text_response("Peki")], mcp=mcp)
        events = self._collect(chat, "kes", answer=False)

        self.assertEqual(mcp.calls, [])
        self.assertIn("tool_denied", self._types(events))

    def test_the_model_is_told_a_call_was_refused(self):
        chat, _ = self._agent(
            [tool_response("cut_extrude", {}), text_response("Peki")])
        self._collect(chat, "kes", answer=False)

        results = chat.transcript()[2]["content"]
        self.assertTrue(results[0]["is_error"])
        self.assertIn("did not approve", results[0]["content"][0]["text"])

    def test_reading_the_model_needs_no_approval(self):
        mcp = FakeMcp(tools=[{"name": "list_features", "description": "",
                              "input_schema": {"type": "object"}}])
        chat, _ = self._agent(
            [tool_response("list_features", {}), text_response("İşte")],
            mcp=mcp)
        events = self._collect(chat, "feature listesi")

        self.assertEqual(mcp.calls, [("list_features", {})])
        call = next(e for e in events if e["type"] == "tool_call")
        self.assertFalse(call["needs_approval"])
        self.assertEqual(call["risk"], "read")

    def test_auto_accept_runs_changes_without_asking(self):
        mcp = FakeMcp()
        chat, _ = self._agent(
            [tool_response("extrude_sketch", {"depth": 3}),
             text_response("Bitti")], mcp=mcp, auto_approve=True)
        events = self._collect(chat, "uzat")

        self.assertEqual(len(mcp.calls), 1)
        call = next(e for e in events if e["type"] == "tool_call")
        self.assertFalse(call["needs_approval"])

    def test_a_failed_call_is_reported_as_failed(self):
        failure = ToolOutcome("extrude_sketch", False,
                              text='{"success": false, '
                                   '"message": "No sketch selected"}',
                              payload={"success": False,
                                       "message": "No sketch selected"})
        mcp = FakeMcp(outcomes={"extrude_sketch": failure})
        chat, _ = self._agent(
            [tool_response("extrude_sketch", {}), text_response("Olmadı")],
            mcp=mcp, auto_approve=True)
        events = self._collect(chat, "uzat")

        result = next(e for e in events if e["type"] == "tool_result")
        self.assertFalse(result["ok"])
        self.assertEqual(result["summary"], "No sketch selected")

    def test_a_failed_turn_raises_the_effort_of_the_next_one(self):
        failure = ToolOutcome("extrude_sketch", False, text="boom")
        mcp = FakeMcp(outcomes={"extrude_sketch": failure})
        chat, _ = self._agent(
            [tool_response("extrude_sketch", {}), text_response("Olmadı"),
             text_response("Tamam")], mcp=mcp, auto_approve=True)
        self._collect(chat, "uzat")
        second = self._collect(chat, "tekrar dene")

        self.assertIn("the previous turn failed", second[0]["reasons"])

    def test_the_result_goes_back_to_the_model(self):
        chat, _ = self._agent(
            [tool_response("extrude_sketch", {}), text_response("Bitti")],
            auto_approve=True)
        self._collect(chat, "uzat")

        results = chat.transcript()[2]["content"]
        self.assertEqual(results[0]["type"], "tool_result")
        self.assertFalse(results[0]["is_error"])

    def test_a_runaway_loop_is_stopped(self):
        rounds = agent_module.MAX_TOOL_ROUNDS + 1
        chat, _ = self._agent(
            [tool_response("extrude_sketch", {}, f"call-{i}")
             for i in range(rounds)], auto_approve=True)
        events = self._collect(chat, "uzat")

        self.assertEqual(events[-1]["type"], "error")
        self.assertIn("Stopped after", events[-1]["message"])

    def test_a_second_turn_cannot_start_while_one_is_running(self):
        async def scenario():
            chat, _ = self._agent([tool_response("cut_extrude", {}),
                                   text_response("ok")])
            first = chat.run_turn("kes")
            # Advance to the approval question and leave it unanswered.
            while True:
                event = await first.__anext__()
                if event.get("type") == "tool_call":
                    break
            waiting = asyncio.create_task(first.__anext__())
            await asyncio.sleep(0)

            second = [event async for event in chat.run_turn("başka bir şey")]
            self.assertEqual(second[0]["type"], "error")

            chat.gate.resolve("call-1", False)
            await waiting
            await first.aclose()

        run(scenario())


# ============================================================================
# Claude Code backend
# ============================================================================
class FakeContext:
    """What the SDK hands the permission callback."""

    def __init__(self, tool_use_id="call-1"):
        self.tool_use_id = tool_use_id
        self.suggestions = []


@unittest.skipUnless(HAVE_SDK, "claude-agent-sdk is not installed")
class ClaudeCodeAgentTests(unittest.TestCase):
    """The backend that spends the Claude Code plan instead of a key."""

    def _agent(self, **overrides):
        base = {"backend": "claude_code", "auto_approve": False}
        base.update(overrides)
        settings = Settings(**base).normalized()
        return ClaudeCodeAgent(lambda: settings, ["python", "server.py"],
                               ), settings

    # --- names -----------------------------------------------------------
    def test_the_server_prefix_is_stripped_from_tool_names(self):
        self.assertEqual(base_tool_name("mcp__solidworks__cut_extrude"),
                         "cut_extrude")
        self.assertEqual(base_tool_name("cut_extrude"), "cut_extrude")

    def test_a_payload_that_says_it_failed_is_a_failure(self):
        self.assertTrue(_reports_failure('{"success": false, "message": "x"}'))
        self.assertTrue(_reports_failure('{"success":false}'))
        self.assertFalse(_reports_failure('{"success": true}'))

    # --- options ---------------------------------------------------------
    def test_the_cad_server_is_the_only_tool_source(self):
        chat, settings = self._agent()
        options = chat._options(settings, resolve_effort("listele", "low"))

        # No file system and no shell: a CAD window has no business editing
        # files on the machine.
        self.assertEqual(options.tools, [])
        self.assertEqual(options.allowed_tools, ["mcp__solidworks"])
        self.assertEqual(options.mcp_servers["solidworks"]["command"],
                         "python")

    def test_the_lowest_effort_disables_thinking(self):
        chat, settings = self._agent()
        options = chat._options(settings, resolve_effort("x", "none"))

        self.assertIsNone(options.effort)
        self.assertEqual(options.thinking, {"type": "disabled"})

    def test_a_thinking_level_is_passed_as_effort(self):
        chat, settings = self._agent()
        options = chat._options(settings, resolve_effort("x", "high"))

        self.assertEqual(options.effort, "high")
        self.assertIsNone(options.thinking)

    def test_the_session_is_reused_until_the_options_change(self):
        chat, settings = self._agent()
        low = resolve_effort("x", "low")
        first = chat._options_signature(settings, low)

        self.assertEqual(first, chat._options_signature(settings, low))
        self.assertNotEqual(first, chat._options_signature(
            settings, resolve_effort("x", "high")))

    def test_no_api_key_is_needed_for_this_backend(self):
        _, settings = self._agent()
        self.assertFalse(settings.needs_api_key())
        self.assertTrue(Settings(backend="api").normalized().needs_api_key())

    # --- approval --------------------------------------------------------
    def _permission(self, chat, tool, arguments, answer=None):
        async def scenario():
            chat._events = asyncio.Queue()
            task = asyncio.create_task(
                chat._can_use_tool(tool, arguments, FakeContext()))
            events = []
            while True:
                await asyncio.sleep(0)
                if answer is not None and chat.gate.pending:
                    chat.gate.resolve("call-1", answer)
                if task.done() and chat._events.empty():
                    break
                if not chat._events.empty():
                    events.append(chat._events.get_nowait())
            return events, await task

        return run(scenario())

    def test_reading_the_model_runs_without_asking(self):
        chat, _ = self._agent()
        events, result = self._permission(
            chat, "mcp__solidworks__list_features", {})

        self.assertFalse(events[0]["needs_approval"])
        self.assertEqual(events[0]["name"], "list_features")
        self.assertEqual(result.behavior, "allow")

    def test_changing_the_model_waits_for_an_answer(self):
        chat, _ = self._agent()
        events, result = self._permission(
            chat, "mcp__solidworks__cut_extrude", {"depth": 5}, answer=True)

        self.assertTrue(events[0]["needs_approval"])
        self.assertEqual(events[0]["risk"], "write")
        self.assertIn("tool_approved", [event["type"] for event in events])
        self.assertEqual(result.behavior, "allow")

    def test_a_refused_call_is_told_not_to_repeat_itself(self):
        chat, _ = self._agent()
        events, result = self._permission(
            chat, "mcp__solidworks__delete_feature", {"name": "Boss"},
            answer=False)

        self.assertIn("tool_denied", [event["type"] for event in events])
        self.assertEqual(result.behavior, "deny")
        self.assertIn("do not run it again", result.message.lower())

    def test_auto_accept_skips_the_question(self):
        chat, _ = self._agent(auto_approve=True)

        async def scenario():
            chat._auto_approve = True
            chat._events = asyncio.Queue()
            return await chat._can_use_tool("mcp__solidworks__cut_extrude",
                                            {}, FakeContext())

        self.assertEqual(run(scenario()).behavior, "allow")
        self.assertEqual(chat.gate.pending, [])

    # --- translation -----------------------------------------------------
    def test_streamed_text_and_reasoning_become_deltas(self):
        chat, _ = self._agent()
        thinking = sdk.StreamEvent(uuid="u", session_id="s", event={
            "type": "content_block_delta",
            "delta": {"type": "thinking_delta", "thinking": "plan"}})
        text = sdk.StreamEvent(uuid="u", session_id="s", event={
            "type": "content_block_delta",
            "delta": {"type": "text_delta", "text": "done"}})

        self.assertEqual(chat._translate(thinking),
                         [{"type": "thinking_delta", "text": "plan"}])
        self.assertEqual(chat._translate(text),
                         [{"type": "text_delta", "text": "done"}])

    def test_a_tool_result_is_labelled_with_its_tool(self):
        chat, _ = self._agent()
        chat._translate(sdk.AssistantMessage(
            content=[sdk.ToolUseBlock(id="call-9",
                                      name="mcp__solidworks__extrude_sketch",
                                      input={})],
            model="claude-sonnet-5", session_id="s"))
        events = chat._translate(sdk.UserMessage(content=[
            sdk.ToolResultBlock(tool_use_id="call-9",
                                content=[{"type": "text",
                                          "text": "Boss-Extrude1 created"}])]))

        self.assertEqual(events[0]["name"], "extrude_sketch")
        self.assertTrue(events[0]["ok"])
        self.assertEqual(events[0]["summary"], "Boss-Extrude1 created")

    def test_a_result_saying_it_failed_is_reported_as_failed(self):
        chat, _ = self._agent()
        events = chat._translate(sdk.UserMessage(content=[
            sdk.ToolResultBlock(tool_use_id="call-1",
                                content='{"success": false}')]))

        self.assertFalse(events[0]["ok"])
        self.assertTrue(chat._turn_failed)

    def test_the_session_is_remembered_so_the_next_turn_resumes_it(self):
        chat, settings = self._agent()
        chat._translate(sdk.ResultMessage(
            subtype="success", duration_ms=1, duration_api_ms=1,
            is_error=False, num_turns=1, session_id="abc-123",
            usage={"input_tokens": 10, "output_tokens": 3}))

        self.assertEqual(chat._session_id, "abc-123")
        self.assertEqual(
            chat._options(settings, resolve_effort("x", "low")).resume,
            "abc-123")

    def test_the_end_of_a_turn_reports_what_it_used(self):
        chat, _ = self._agent()
        events = chat._translate(sdk.ResultMessage(
            subtype="success", duration_ms=1, duration_api_ms=1,
            is_error=False, num_turns=1, session_id="s",
            usage={"input_tokens": 40, "output_tokens": 7},
            total_cost_usd=0.02))

        self.assertEqual(events[0], {"type": "usage", "input_tokens": 40,
                                     "output_tokens": 7, "cost_usd": 0.02})
        self.assertEqual(events[-1]["type"], "turn_end")

    def test_the_plan_limit_reaches_the_window(self):
        chat, _ = self._agent()
        info = sdk.RateLimitInfo(status="allowed_warning", raw={},
                                 utilization=91.0, resets_at="soon")
        events = chat._translate(sdk.RateLimitEvent(rate_limit_info=info,
                                                    uuid="u", session_id="s"))

        self.assertEqual(events[0]["type"], "rate_limit")
        self.assertEqual(events[0]["utilization"], 91.0)
        self.assertEqual(chat.rate_limit["status"], "allowed_warning")

    # --- the turn --------------------------------------------------------
    def test_a_missing_cli_is_explained_rather_than_raised(self):
        chat, _ = self._agent()

        async def boom(settings, decision):
            raise sdk.CLINotFoundError("not found")

        chat._ensure_client = boom
        events = run(self._collect(chat, "listele"))

        self.assertEqual(events[-1]["type"], "error")
        self.assertIn("install.ps1", events[-1]["message"])

    def test_a_turn_streams_what_the_session_sends(self):
        chat, _ = self._agent()
        messages = [
            sdk.StreamEvent(uuid="u", session_id="s", event={
                "type": "content_block_delta",
                "delta": {"type": "text_delta", "text": "Two features."}}),
            sdk.ResultMessage(subtype="success", duration_ms=1,
                              duration_api_ms=1, is_error=False, num_turns=1,
                              session_id="s",
                              usage={"input_tokens": 5, "output_tokens": 2}),
        ]

        async def ensure(settings, decision):
            return FakeSDKClient(messages)

        chat._ensure_client = ensure
        events = run(self._collect(chat, "feature listesini çıkar"))
        kinds = [event["type"] for event in events]

        self.assertEqual(kinds[0], "effort")
        self.assertIn("text_delta", kinds)
        self.assertEqual(kinds[-1], "turn_end")

    def test_a_second_turn_cannot_start_while_one_is_running(self):
        chat, _ = self._agent()

        async def scenario():
            async with chat._busy:
                return [event async for event in chat.run_turn("x")]

        events = run(scenario())
        self.assertEqual(events[0]["type"], "error")

    @staticmethod
    async def _collect(chat, prompt):
        return [event async for event in chat.run_turn(prompt)]


class FakeSDKClient:
    """A connected session that replays messages instead of running a CLI."""

    def __init__(self, messages):
        self._messages = messages
        self.prompts = []

    async def query(self, prompt, session_id="default"):
        self.prompts.append(prompt)

    async def receive_response(self):
        for message in self._messages:
            yield message

    async def disconnect(self):
        pass

    async def interrupt(self):
        pass


if __name__ == "__main__":
    unittest.main()
