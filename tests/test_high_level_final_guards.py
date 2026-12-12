import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
from test_v6 import FakeAutomation
from solidworks_mcp.automation.high_level import HighLevelOperations as Ops

MODULE = "solidworks_mcp.automation.high_level."


class ExportRollbackGuards(unittest.TestCase):
    def setUp(self):
        self.sw = FakeAutomation()
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)
        self.target = self.root / "target"
        self.staged = self.root / "staged"
        self.target.write_bytes(b"old")
        self.staged.write_bytes(b"new")
        self.item = dict(target=str(self.target), staged=str(self.staged),
                         size_bytes=3, sha256=self.sw._file_hash(str(self.staged)))

    def test_remove_and_restore_failures_reported(self):
        self.item["sha256"] = "wrong"
        replace = os.replace
        def fail_restore(src, dst):
            if ".solidworks-mcp-backup-" in str(src):
                raise OSError("restore denied")
            return replace(src,dst)
        with patch(MODULE+"os.replace",side_effect=fail_restore), patch(MODULE+"os.remove",side_effect=OSError("remove denied")):
            with self.assertRaisesRegex(RuntimeError,"rollback errors:.*remove denied.*restore denied"):
                self.sw._commit_export_targets([self.item],True)
        self.assertFalse(self.item["committed"])
        self.assertEqual(self.target.read_bytes(),b"new")
        backups = list(self.root.glob("target.solidworks-mcp-backup-*"))
        self.assertEqual(len(backups),1)
        self.assertEqual(backups[0].read_bytes(),b"old")

    def test_missing_installed_target_and_backup(self):
        def lose_files(path):
            self.target.unlink()
            for backup in self.root.glob("target.solidworks-mcp-backup-*"):
                backup.unlink()
            return "wrong"
        with patch.object(self.sw,"_file_hash",side_effect=lose_files):
            with self.assertRaisesRegex(RuntimeError,"Export commit failed"):
                self.sw._commit_export_targets([self.item],True)
        self.assertFalse(self.item["committed"])
        self.assertFalse(self.target.exists())

    def test_native_delayed_flush(self):
        path = self.root / "native"
        path.write_bytes(b"short")
        def flush(_):
            path.write_bytes(bytes.fromhex("D0CF11E0A1B11AE1")+bytes(504))
        with patch(MODULE+"time.sleep",side_effect=flush) as sleep:
            result = Ops._inspect_sldprt(str(path),timeout_sec=2)
        self.assertEqual(result["container"],"CFBF")
        sleep.assert_called_once()


class GeometryCompletion(unittest.TestCase):
    def setUp(self):
        self.sw = FakeAutomation()

    def quality(self, entities, samples, minimum=2):
        self.sw._sample_geometry = Mock(side_effect=[(p,None) for p in samples])
        return self.sw._path_quality_from_geometry({"entities":entities},minimum,allow_sharp_corners=True)

    def test_arc_radius_limit(self):
        result = self.quality([{"type":"arc","radius":1}], [[[1,0],[0,1],[-1,0]]])
        self.assertEqual(result["minimum_arc_radius"],1)
        self.assertFalse(result["pass"])

    def test_spline_radius_and_straight_spline(self):
        result = self.quality([{"type":"spline"}], [[[1,0],[0,1],[-1,0]]])
        self.assertAlmostEqual(result["minimum_spline_radius_estimate"],1)
        self.assertFalse(result["pass"])
        result = self.quality([{"type":"spline"}], [[[0,0],[1,0],[2,0]]])
        self.assertIsNone(result["minimum_spline_radius_estimate"])
        self.assertTrue(result["pass"])

    def test_endpoint_touch_inside_other_entity(self):
        result = self.quality([{"type":"line"},{"type":"line"}],
                              [[[0,0],[2,0]],[[1,0],[1,1]]])
        self.assertFalse(result["is_simple"])
        self.assertFalse(result["pass"])

    def test_nonfinite_projected_pixels(self):
        projected = np.array([[[float("nan"),0],[1,0],[0,1]]])
        with self.assertRaisesRegex(ValueError,"invalid pixels"):
            Ops._rasterize_projected_mesh(projected,np.eye(3),(10,10))

    def test_ascii_stl_ignores_nonvertex_records(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)/"mesh.stl"
            path.write_text("solid mesh\nfacet normal 0 0 1\nouter loop\nvertex 0 0 0\nvertex 1 0 0\nvertex 0 1 0\nendloop\nendfacet\nendsolid mesh\n",encoding="ascii")
            np.testing.assert_array_equal(Ops._load_stl_triangles(str(path)), [[[0,0,0],[1,0,0],[0,1,0]]])

    def test_deviation_zones_suppress_nearby_pixels(self):
        reference = np.zeros((30,30),dtype=np.uint8)
        candidate = reference.copy()
        reference[5:10,5:10] = 255
        candidate[5:10,15:20] = 255
        zones = Ops._mask_deviation_zones(reference,candidate,1,max_zones=8)
        self.assertGreater(len(zones),1)
        for i,a in enumerate(zones):
            self.assertGreater(a["deviation_mm"],0)
            for b in zones[:i]:
                self.assertGreaterEqual(np.linalg.norm(np.subtract(a["pixel"],b["pixel"])),4)
