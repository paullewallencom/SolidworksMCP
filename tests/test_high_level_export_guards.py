"""Offline regression tests for high-level export verification and rollback."""
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from solidworks_mcp.automation.high_level import HighLevelOperations


class ExportGuardTests(unittest.TestCase):
    def setUp(self):
        self.ops = HighLevelOperations()
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def file(self, name, data):
        path = self.root / name
        path.write_bytes(data)
        return str(path)

    def status(self, name, data):
        return {"staged": self.file(name + ".stage", data),
                "target": str(self.root / name),
                "size_bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest()}

    def test_duplicate_targets_rejected_before_mutation(self):
        a = self.status("a", b"new")
        b = dict(a, staged=self.file("other.stage", b"other"))
        with self.assertRaisesRegex(ValueError, "unique"):
            self.ops._commit_export_targets([a, b], True)
        self.assertTrue(Path(a["staged"]).exists())
        self.assertFalse(Path(a["target"]).exists())

    def test_later_missing_stage_restores_existing_target(self):
        a = self.status("a", b"new")
        self.file("a", b"original")
        b = self.status("b", b"new")
        Path(b["staged"]).unlink()
        with self.assertRaisesRegex(RuntimeError, "restored.*missing"):
            self.ops._commit_export_targets([a, b], True)
        self.assertEqual(Path(a["target"]).read_bytes(), b"original")
        self.assertFalse(Path(b["target"]).exists())
        self.assertFalse(a["committed"])
        self.assertFalse(b["committed"])
        self.assertFalse(list(self.root.glob("*.solidworks-mcp-backup-*")))

    def test_overwrite_false_removes_prior_new_target(self):
        a = self.status("a", b"new")
        b = self.status("b", b"new")
        self.file("b", b"original")
        with self.assertRaisesRegex(RuntimeError, "overwrite=false"):
            self.ops._commit_export_targets([a, b], False)
        self.assertFalse(Path(a["target"]).exists())
        self.assertEqual(Path(b["target"]).read_bytes(), b"original")
        self.assertTrue(Path(b["staged"]).exists())

    def test_hash_mismatch_restores_existing_target(self):
        a = self.status("a", b"new")
        self.file("a", b"original")
        a["sha256"] = "0" * 64
        with self.assertRaisesRegex(RuntimeError, "hash mismatch"):
            self.ops._commit_export_targets([a], True)
        self.assertEqual(Path(a["target"]).read_bytes(), b"original")
        self.assertFalse(a["committed"])

    def test_successful_overwrite_removes_backup(self):
        a = self.status("a", b"new")
        self.file("a", b"original")
        self.ops._commit_export_targets([a], True)
        self.assertTrue(a["committed"])
        self.assertEqual(Path(a["target"]).read_bytes(), b"new")
        self.assertFalse(Path(a["staged"]).exists())
        self.assertFalse(list(self.root.glob("*.solidworks-mcp-backup-*")))

    def test_backup_cleanup_failure_does_not_undo_commit(self):
        a = self.status("a", b"new")
        self.file("a", b"original")
        with patch("solidworks_mcp.automation.high_level.os.remove",
                   side_effect=PermissionError("locked")):
            with self.assertLogs("solidworks_mcp.automation.high_level", "WARNING"):
                self.ops._commit_export_targets([a], True)
        self.assertTrue(a["committed"])
        self.assertEqual(Path(a["target"]).read_bytes(), b"new")

    def test_native_signature_requires_both_markers(self):
        prefix = bytes.fromhex("140006000800DF")
        version = bytes.fromhex("00000004")
        for header in (b"xxxx" + version, b"xxxxxxxx" + prefix):
            with self.subTest(header=header):
                path = self.file("part", header.ljust(512, b"\0"))
                with self.assertRaisesRegex(ValueError, "signature"):
                    self.ops._inspect_sldprt(path, timeout_sec=0)

    def test_native_signature_valid(self):
        header = bytes.fromhex("0000000000000004140006000800DF")
        path = self.file("part", header.ljust(512, b"\0"))
        result = self.ops._inspect_sldprt(path, timeout_sec=0)
        self.assertEqual(result["container"], "SOLIDWORKS_NATIVE")
        self.assertEqual(result["native_record_offset"], 8)

    def test_missing_native_file(self):
        with self.assertRaisesRegex(ValueError, "too small"):
            self.ops._inspect_sldprt(str(self.root / "missing"), timeout_sec=0)

    def test_step_requires_structure(self):
        for data in (b"ISO-10303-21;\n#1=THING();\n",
                     b"#1=THING();\nEND-ISO-10303-21;\n",
                     b"ISO-10303-21;\nEND-ISO-10303-21;\n"):
            with self.subTest(data=data):
                path = self.file("step", data.ljust(200, b" "))
                with self.assertRaisesRegex(ValueError, "incomplete"):
                    self.ops._inspect_step(path)

    def test_step_counts_supported_brep_records(self):
        data = (b"ISO-10303-21;\n#1 = MANIFOLD_SOLID_BREP();\n"
                b"#2 = BREP_WITH_VOIDS();\n#3 = FACETED_BREP();\n"
                b"#4 = CLOSED_SHELL();\nEND-ISO-10303-21;\n")
        result = self.ops._inspect_step(self.file("step", data.ljust(200, b" ")))
        self.assertEqual(result["entity_records"], 4)
        self.assertEqual(result["solid_body_count"], 3)
        self.assertEqual(result["closed_shell_count"], 1)

    def test_filename_rejects_paths(self):
        for name in (None, "", ".", "..", "dir/file", "dir\\file"):
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    self.ops._safe_export_filename(name)
        self.assertEqual(self.ops._safe_export_filename(" part.stl "), "part.stl")

    def test_stl_round_trip(self):
        triangle = ((0, 0, 1), (-2, 1, 0), (3, 1, 0), (0, 4, 0))
        for binary in (True, False):
            with self.subTest(binary=binary):
                path = str(self.root / "mesh.stl")
                self.ops._write_stl(path, [triangle], binary, "test part")
                result = self.ops._inspect_stl(path)
                self.assertEqual(result["triangles"], 1)
                self.assertEqual(result["bbox"],
                                 {"min": [-2, 1, 0], "max": [3, 4, 0]})

    def test_stl_rejects_empty_and_truncated_files(self):
        for data in (b"x", b"\0" * 84):
            with self.subTest(size=len(data)):
                with self.assertRaises(ValueError):
                    self.ops._inspect_stl(self.file("mesh.stl", data))

    def test_stl_settings_invalid(self):
        cases = [({}, "bad"), ({"quality": "bad"}, "mm"),
                 ({"deviation_mm": 1}, "mm"),
                 ({"quality": "custom", "deviation_mm": float("nan")}, "mm"),
                 ({"quality": "custom", "angle_tolerance_deg": 31}, "mm"),
                 ({"max_triangles": 0}, "mm"), ({"max_triangles": 20000001}, "mm")]
        for options, unit in cases:
            with self.subTest(options=options, unit=unit):
                with self.assertRaises(ValueError):
                    self.ops._resolve_stl_settings(options, unit)

    def test_stl_custom_settings(self):
        settings = self.ops._resolve_stl_settings(
            {"quality": "custom", "deviation_mm": 0.03,
             "angle_tolerance_deg": 5, "binary": False}, "inches")
        self.assertEqual(settings["unit"], "in")
        self.assertAlmostEqual(settings["meters_to_unit"], 1 / 0.0254)
        self.assertEqual(settings["deviation_mm"], 0.03)
        self.assertFalse(settings["binary"])
        self.assertFalse(settings["preferences_mutated"])

    def test_bbox_translation_policy(self):
        cad = {"bbox": {"min": [0, 0, 0], "max": [10, 20, 30]}}
        mesh = {"bbox": {"min": [5, 5, 5], "max": [15, 25, 35]}}
        with self.assertRaisesRegex(ValueError, "origin"):
            self.ops._verify_stl_bbox(mesh, cad, True)
        result = self.ops._verify_stl_bbox(mesh, cad, False)
        self.assertEqual(result["bbox_verification"]["coordinate_translation"],
                         [5, 5, 5])
        self.assertTrue(result["bbox_verification"]["passed"])

    def test_bbox_extent_mismatch(self):
        cad = {"bbox": {"min": [0, 0, 0], "max": [10, 20, 30]}}
        mesh = {"bbox": {"min": [0, 0, 0], "max": [10, 20, 31]}}
        with self.assertRaisesRegex(ValueError, "extents"):
            self.ops._verify_stl_bbox(mesh, cad, False)
