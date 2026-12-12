"""Desktop settings persistence and effort scoring regression tests."""
import os
import tempfile
import unittest
from unittest.mock import patch
from solidworks_mcp_app import effort, settings


class EffortSignalsTests(unittest.TestCase):
    def assert_signal(self, prompt, reason, history=0):
        decision = effort.classify_effort(prompt, history)
        self.assertTrue(any(reason in r for r in decision.reasons), decision.reasons)
        return decision

    def test_numbered_steps(self):
        self.assert_signal("1. inspect\n2. report", "numbered list")

    def test_three_sentences(self):
        self.assert_signal("Inspect. Report. Check.", "3 sentences")

    def test_long_prompt(self):
        self.assert_signal(" ".join(["detail"] * 60), "60 words")

    def test_dimensions(self):
        self.assert_signal("10 mm 20 mm 30 mm", "several dimensions")

    def test_history(self):
        self.assert_signal("inspect", "long conversation", 12)

    def test_file_path(self):
        self.assert_signal("inspect part.sldprt", "names a file")


class SettingsPersistenceTests(unittest.TestCase):
    def test_unknown_backend_defaults(self):
        self.assertEqual(settings.Settings(backend="unknown").normalized().backend,
                         settings.DEFAULT_BACKEND)

    def test_chmod_failure_keeps_saved_settings(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "app.json")
            with patch.object(settings.os, "chmod", side_effect=OSError("unsupported")):
                self.assertEqual(settings.save_settings(settings.Settings(model="custom"), path), path)
            self.assertEqual(settings.load_settings(path).model, "custom")

    def test_nonempty_key_update_persists(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "app.json")
            updated = settings.update_settings({"api_key": " test-key "}, path)
            self.assertEqual(updated.api_key, "test-key")
            self.assertEqual(settings.load_settings(path).api_key, "test-key")
