"""Regression tests for configuration persistence and Windows startup discovery."""

import importlib
import json
import logging
import os
import sys
import unittest
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest.mock import Mock, call, patch

cfg = importlib.import_module("solidworks_mcp.config")
finder = importlib.import_module("solidworks_mcp.utils.sw_finder")
Config = cfg.SolidWorksConfig
Finder = finder.SolidWorksFinder


class ConfigurationPersistenceTests(unittest.TestCase):
    def test_invalid_defaults_are_normalized(self):
        config = Config(default_unit="yards", log_level="trace",
                        keep_last_n_checkpoints=0, max_plan_operations=-3,
                        dimension_guard_policy="unknown")
        self.assertEqual(config.default_unit, "mm")
        self.assertEqual(config.log_level, "INFO")
        self.assertEqual(config.keep_last_n_checkpoints, 1)
        self.assertEqual(config.max_plan_operations, 1)
        self.assertEqual(config.dimension_guard_policy, "operation_scoped")

    def test_valid_safety_configuration_is_preserved(self):
        for policy in ("operation_scoped", "session_scoped", "leave_disabled"):
            with self.subTest(policy=policy):
                config = Config(default_unit="inch", log_level="debug",
                                keep_last_n_checkpoints=2, max_plan_operations=5,
                                dimension_guard_policy=policy)
                self.assertEqual(config.default_unit, "inch")
                self.assertEqual(config.get_log_level_int(), logging.DEBUG)
                self.assertEqual(config.keep_last_n_checkpoints, 2)
                self.assertEqual(config.max_plan_operations, 5)
                self.assertEqual(config.dimension_guard_policy, policy)

    def test_missing_config_uses_defaults(self):
        with TemporaryDirectory() as root:
            path = Path(root) / "missing.json"
            self.assertEqual(Config.load(str(path)), Config())
            self.assertFalse(path.exists())

    def test_default_config_path_can_be_used_for_save_and_load(self):
        with TemporaryDirectory() as root:
            path = Path(root) / "nested" / "config.json"
            config = Config(default_unit="cm", startup_timeout=41,
                            dimension_guard_policy="session_scoped")
            with patch.object(Config, "get_config_path", return_value=path):
                self.assertTrue(config.save())
                self.assertEqual(Config.load(), config)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")),
                             config.to_dict())

    def test_explicit_path_round_trip(self):
        with TemporaryDirectory() as root:
            path = Path(root) / "config.json"
            original = Config(exe_path="D:/SW/SLDWORKS.exe", capture_width=1280)
            self.assertTrue(original.save(str(path)))
            self.assertEqual(Config.load(str(path)), original)

    def test_bad_json_falls_back_without_modifying_file(self):
        with TemporaryDirectory() as root:
            path = Path(root) / "config.json"
            path.write_text("{bad json", encoding="utf-8")
            with self.assertLogs(cfg.logger, level="ERROR"):
                self.assertEqual(Config.load(str(path)), Config())
            self.assertEqual(path.read_text(encoding="utf-8"), "{bad json")

    def test_invalid_json_structure_falls_back(self):
        with TemporaryDirectory() as root:
            path = Path(root) / "config.json"
            for invalid in ([], {"nonexistent_setting": 1}):
                with self.subTest(invalid=invalid):
                    path.write_text(json.dumps(invalid), encoding="utf-8")
                    with self.assertLogs(cfg.logger, level="ERROR"):
                        self.assertEqual(Config.load(str(path)), Config())

    def test_save_failure_does_not_destroy_existing_parent_file(self):
        with TemporaryDirectory() as root:
            parent = Path(root) / "not-a-directory"
            parent.write_text("original data", encoding="utf-8")
            with self.assertLogs(cfg.logger, level="ERROR"):
                self.assertFalse(Config().save(str(parent / "config.json")))
            self.assertEqual(parent.read_text(encoding="utf-8"), "original data")

    def test_update_changes_only_known_attributes(self):
        config = Config()
        previous = config.to_dict()
        config.update(startup_timeout=15, unknown_key="do not add")
        previous["startup_timeout"] = 15
        self.assertEqual(config.to_dict(), previous)
        self.assertFalse(hasattr(config, "unknown_key"))
        config.update(log_level="invalid")
        self.assertEqual(config.get_log_level_int(), logging.INFO)

    def test_global_reload_and_save_helpers(self):
        with TemporaryDirectory() as root, patch.object(cfg, "config", Config()):
            initial = Path(root) / "initial.json"
            output = Path(root) / "output.json"
            self.assertTrue(Config(default_unit="ft").save(str(initial)))
            loaded = cfg.reload_config(str(initial))
            self.assertIs(cfg.get_config(), loaded)
            self.assertEqual(loaded.default_unit, "ft")
            self.assertTrue(cfg.save_config(str(output)))
            self.assertEqual(Config.load(str(output)), loaded)


class SolidWorksDiscoveryTests(unittest.TestCase):
    def test_find_prefers_registry_over_filesystem(self):
        with patch.object(finder, "HAS_WINREG", True), patch.object(
                Finder, "_find_from_registry", return_value="registry.exe"), patch.object(
                Finder, "_find_from_common_paths") as common, patch.object(
                Finder, "_search_program_files") as search:
            self.assertEqual(Finder.find(), "registry.exe")
        common.assert_not_called()
        search.assert_not_called()

    def test_find_falls_back_to_common_paths_then_directory_search(self):
        with patch.object(finder, "HAS_WINREG", True), patch.object(
                Finder, "_find_from_registry", return_value=None), patch.object(
                Finder, "_find_from_common_paths", return_value="common.exe") as common, patch.object(
                Finder, "_search_program_files", return_value="search.exe") as search:
            self.assertEqual(Finder.find(), "common.exe")
            search.assert_not_called()
            common.return_value = None
            self.assertEqual(Finder.find(), "search.exe")
            search.return_value = None
            self.assertIsNone(Finder.find())

    def test_find_without_registry_support(self):
        with patch.object(finder, "HAS_WINREG", False), patch.object(
                Finder, "_find_from_registry") as registry, patch.object(
                Finder, "_find_from_common_paths", return_value=None), patch.object(
                Finder, "_search_program_files", return_value=None):
            self.assertIsNone(Finder.find())
        registry.assert_not_called()

    def test_registry_helper_without_registry_support(self):
        with patch.object(finder, "HAS_WINREG", False):
            self.assertIsNone(Finder._find_from_registry())

    def test_registry_skips_missing_versions_and_invalid_executable_paths(self):
        from contextlib import ExitStack

        root = object()
        missing = "2027"
        invalid = "2026"
        working = "2025"
        paths = [(1, "missing-root"), None, (2, "installed")]
        calls = []

        def open_key(key, name):
            calls.append((key, name))
            if name in ("missing-root", missing):
                raise FileNotFoundError(name)
            if name == "installed":
                return nullcontext(root)
            return nullcontext(name)

        def enum_key(key, index):
            self.assertIs(key, root)
            versions = [working, missing, invalid]
            if index >= len(versions):
                raise OSError("No more entries")
            return versions[index]

        registry = NS(OpenKey=open_key, EnumKey=enum_key,
                      QueryValueEx=lambda key, name: (key + ".exe", 1))
        with ExitStack() as stack:
            stack.enter_context(patch.object(finder, "HAS_WINREG", True))
            stack.enter_context(patch.object(finder, "winreg", registry, create=True))
            # WindowsError is an OSError alias on Windows; use that alias in
            # the test so it can also run in a non-Windows mock harness.
            stack.enter_context(patch.object(finder, "WindowsError", OSError, create=True))
            stack.enter_context(patch.object(Finder, "REGISTRY_PATHS", paths))
            stack.enter_context(patch.object(finder.os.path, "exists",
                                             side_effect=lambda path: path == "2025.exe"))
            self.assertEqual(Finder._find_from_registry(), "2025.exe")
        self.assertEqual(calls, [(1, "missing-root"), (2, "installed"),
                                 (root, missing), (root, invalid), (root, working)])

    def test_registry_no_valid_installation(self):
        registry = NS(OpenKey=Mock(side_effect=FileNotFoundError("missing")))
        with patch.object(finder, "HAS_WINREG", True), patch.object(
                finder, "winreg", registry, create=True), patch.object(
                finder, "WindowsError", OSError, create=True), patch.object(
                Finder, "REGISTRY_PATHS", [(1, "missing")]):
            self.assertIsNone(Finder._find_from_registry())

    def test_common_paths_include_versioned_installations(self):
        expected = r"D:\Program Files\SOLIDWORKS Corp\SOLIDWORKS 2026\SLDWORKS.exe"
        with patch.object(finder.os.path, "exists", side_effect=lambda p: p == expected):
            self.assertEqual(Finder._find_from_common_paths(), expected)

    def test_common_paths_return_none_when_all_paths_are_missing(self):
        with patch.object(finder.os.path, "exists", return_value=False):
            self.assertIsNone(Finder._find_from_common_paths())

    def test_directory_search_continues_after_permission_error(self):
        root = r"D:\Program Files"
        folder = os.path.join(root, "SOLIDWORKS Corp")
        install = os.path.join(folder, "SOLIDWORKS")
        with patch.object(finder.os.path, "exists", return_value=True), patch.object(
                finder.os, "listdir", side_effect=[PermissionError("denied"),
                                                   ["Other", "SOLIDWORKS Corp"]]), patch.object(
                finder.os, "walk", return_value=[(folder, [], ["readme.txt"]),
                                               (install, [], ["SLDWORKS.exe"])]) as walk:
            self.assertEqual(Finder._search_program_files(),
                             os.path.join(install, "SLDWORKS.exe"))
        walk.assert_called_once_with(folder)

    def test_directory_search_handles_missing_roots_and_no_matches(self):
        with patch.object(finder.os.path, "exists", side_effect=[False, True, False, False]), patch.object(
                finder.os, "listdir", return_value=["Other", "SOLIDWORKS"]) as listing, patch.object(
                finder.os, "walk", return_value=[("folder", [], ["readme.txt"])]):
            self.assertIsNone(Finder._search_program_files())
        self.assertEqual(listing.call_count, 1)

    def test_installation_relative_template_is_preferred(self):
        with TemporaryDirectory() as root:
            folder = Path(root)
            template_dir = folder / "data" / "templates"
            template_dir.mkdir(parents=True)
            template = template_dir / "Assembly.asmdot"
            template.touch()
            with patch.object(Finder, "find") as find, patch.object(
                    Finder, "PROGRAMDATA_TEMPLATE_PATHS", []):
                self.assertEqual(Path(Finder.find_template("ASSEMBLY",
                    str(folder / "SLDWORKS.exe"))), template)
            find.assert_not_called()

    def test_template_finder_auto_detects_and_uses_programdata_fallback(self):
        with TemporaryDirectory() as root:
            folder = Path(root)
            shared = folder / "shared"
            shared.mkdir()
            template = shared / "Drawing.drwdot"
            template.touch()
            with patch.object(Finder, "find", return_value=str(folder / "SW" / "SLDWORKS.exe")), patch.object(
                    Finder, "PROGRAMDATA_TEMPLATE_PATHS", [str(shared)]):
                self.assertEqual(Path(Finder.find_template("drawing")), template)
                self.assertIsNone(Finder.find_template("assembly"))

    def test_programdata_template_can_be_found_without_executable(self):
        with TemporaryDirectory() as root:
            template = Path(root) / "Part.prtdot"
            template.touch()
            with patch.object(Finder, "find", return_value=None), patch.object(
                    Finder, "PROGRAMDATA_TEMPLATE_PATHS", [root]):
                self.assertEqual(Path(Finder.find_template()), template)

    def test_invalid_template_type_never_searches_filesystem(self):
        with patch.object(Finder, "find") as find, patch.object(
                finder.os.path, "exists") as exists:
            self.assertIsNone(Finder.find_template("unsupported"))
        find.assert_not_called()
        exists.assert_not_called()

    def test_version_decodes_all_four_components(self):
        executable = "SLDWORKS.exe"
        api = NS(GetFileVersionInfo=Mock(return_value={
            "FileVersionMS": (34 << 16) | 5,
            "FileVersionLS": (2 << 16) | 17,
        }))
        with patch.dict(sys.modules, {"win32api": api}), patch.object(
                Finder, "find", return_value=executable), patch.object(
                finder.os.path, "exists", return_value=True):
            self.assertEqual(Finder.get_version(), "34.5.2.17")
        api.GetFileVersionInfo.assert_called_once_with(executable, "\\")

    def test_version_handles_missing_file(self):
        api = NS(GetFileVersionInfo=Mock())
        with patch.dict(sys.modules, {"win32api": api}), patch.object(
                finder.os.path, "exists", return_value=False):
            self.assertIsNone(Finder.get_version("missing.exe"))
        api.GetFileVersionInfo.assert_not_called()

    def test_version_handles_missing_win32api_and_read_error(self):
        with patch.object(finder.os.path, "exists", return_value=True):
            with patch.dict(sys.modules, {"win32api": None}):
                self.assertIsNone(Finder.get_version("SW.exe"))
            api = NS(GetFileVersionInfo=Mock(side_effect=OSError("invalid executable")))
            with patch.dict(sys.modules, {"win32api": api}):
                self.assertIsNone(Finder.get_version("SW.exe"))

    def test_get_install_info_reports_found_installation(self):
        executable = os.path.join("install", "SLDWORKS.exe")
        with patch.object(Finder, "find", return_value=executable), patch.object(
                Finder, "get_version", return_value="34.5.2.17") as version, patch.object(
                Finder, "find_template", side_effect=lambda kind, path: kind + ".template") as template:
            info = finder.get_solidworks_info()
        self.assertTrue(info["found"])
        self.assertEqual(info["exe_path"], executable)
        self.assertEqual(info["install_dir"], "install")
        self.assertEqual(info["version"], "34.5.2.17")
        self.assertEqual(info["templates"], {
            "part": "part.template", "assembly": "assembly.template",
            "drawing": "drawing.template"})
        version.assert_called_once_with(executable)
        self.assertEqual(template.call_args_list, [
            call("part", executable), call("assembly", executable),
            call("drawing", executable)])

    def test_get_install_info_avoids_lookups_when_not_installed(self):
        with patch.object(Finder, "find", return_value=None), patch.object(
                Finder, "get_version") as version, patch.object(
                Finder, "find_template") as template:
            info = Finder.get_install_info()
        self.assertEqual(info, {"found": False, "exe_path": None,
                                "version": None, "install_dir": None,
                                "templates": {"part": None, "assembly": None,
                                              "drawing": None}})
        version.assert_not_called()
        template.assert_not_called()

    def test_public_finder_helpers_delegate(self):
        with patch.object(Finder, "find", return_value="SW.exe") as find, patch.object(
                Finder, "find_template", return_value="template") as template:
            self.assertEqual(finder.find_solidworks(), "SW.exe")
            self.assertEqual(finder.find_template("assembly"), "template")
        find.assert_called_once_with()
        template.assert_called_once_with("assembly")


    def test_import_without_windows_registry(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "_finder_without_registry", finder.__file__)
        isolated = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"winreg": None}):
            with self.assertLogs(isolated.__name__, level="WARNING") as logs:
                spec.loader.exec_module(isolated)
        self.assertFalse(isolated.HAS_WINREG)
        self.assertEqual(isolated.SolidWorksFinder.REGISTRY_PATHS, [None, None, None])
        self.assertIn("registry search disabled", logs.output[0])
        self.assertIsNone(isolated.SolidWorksFinder._find_from_registry())

    def test_registry_exhausts_existing_versions_without_valid_executable(self):
        registry = NS(OpenKey=lambda key, name: nullcontext(name),
                      QueryValueEx=Mock(return_value=("missing.exe", 1)))
        with patch.object(finder, "HAS_WINREG", True), patch.object(
                finder, "winreg", registry, create=True), patch.object(
                Finder, "REGISTRY_PATHS", [(1, "installed"), (2, "empty")]), patch.object(
                Finder, "_get_registry_subkeys", side_effect=[["2026"], []]) as versions, patch.object(
                finder.os.path, "exists", return_value=False):
            self.assertIsNone(Finder._find_from_registry())
        self.assertEqual(versions.call_count, 2)
        registry.QueryValueEx.assert_called_once_with("2026", "SolidWorks Exe")


class ConstantContractTests(unittest.TestCase):
    def test_standard_planes_are_ordered_and_independent(self):
        from solidworks_mcp.constants import SwPlanes
        expected = ["Front Plane", "Top Plane", "Right Plane"]
        planes = SwPlanes.all()
        self.assertEqual(planes, expected)
        for short, full in zip(("FRONT", "TOP", "RIGHT"), expected):
            self.assertEqual(SwPlanes.get(short), full)
        planes.clear()
        self.assertEqual(SwPlanes.all(), expected)

    def test_native_part_extension_is_case_insensitive(self):
        from solidworks_mcp.constants import SwFileTypes
        for extension in (".sldprt", ".SLDPRT", ".SldPrt"):
            self.assertTrue(SwFileTypes.is_valid_part(extension))
        for extension in ("sldprt", ".sldasm", ".slddrw", ".prtdot", ""):
            self.assertFalse(SwFileTypes.is_valid_part(extension))

    def test_export_extension_allowlist(self):
        from solidworks_mcp.constants import SwFileTypes
        for extension in (".step", ".stp", ".stl", ".igs", ".x_t",
                          ".dxf", ".dwg", ".pdf"):
            with self.subTest(extension=extension):
                self.assertTrue(SwFileTypes.is_valid_export(extension))
                self.assertTrue(SwFileTypes.is_valid_export(extension.upper()))
        for extension in (".sldprt", ".sldasm", ".slddrw", ".exe", "step", ""):
            self.assertFalse(SwFileTypes.is_valid_export(extension))
