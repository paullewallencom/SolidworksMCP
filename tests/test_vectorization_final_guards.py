import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
import cv2
import numpy as np
from test_v6 import FakeAutomation
from solidworks_mcp.automation.vectorization import ImageSketchOperations as Ops


class WorkerTests(unittest.TestCase):
    def test_progress(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"progress.jsonl"
            with patch.dict(os.environ,{"SOLIDWORKS_MCP_WORKER_PROGRESS":str(path)}):
                Ops._worker_progress("first",count=2)
                Ops._worker_progress("second")
            records=[json.loads(line) for line in path.read_text().splitlines()]
            self.assertEqual([r["stage"] for r in records],["first","second"])
            self.assertEqual(records[0]["count"],2)
            self.assertEqual(records[0]["pid"],os.getpid())

    def test_progress_failure(self):
        with patch.dict(os.environ,{"SOLIDWORKS_MCP_WORKER_PROGRESS":"unused"}),patch("builtins.open",side_effect=PermissionError):
            Ops._worker_progress("failure")

    def test_restored(self):
        for value in (False,None,1,"false",True):
            self.assertIs(Ops._commit_document_restored({"data":{"error":{"document_restored":value}}}),value is True)


class SegmentationTests(unittest.TestCase):
    def setUp(self):
        self.sw=FakeAutomation()
        self.rgb=np.full((80,80,3),255,dtype=np.uint8)
        self.rgb[20:60,20:60]=0
        self.alpha=np.full((80,80),255,dtype=np.uint8)

    def test_alpha_candidate(self):
        self.alpha[:]=0
        self.alpha[20:60,20:60]=255
        mask,confidence,diagnostics=self.sw._segment_image(self.rgb,self.alpha,"silhouette",{})
        self.assertIn("alpha",[d["name"] for d in diagnostics])
        self.assertGreater(confidence,0)
        self.assertEqual(mask[40,40],255)

    def test_roi(self):
        mask,_,_=self.sw._segment_image(self.rgb,self.alpha,"silhouette",{"roi_px":[10,10,70,70]})
        self.assertFalse(mask[:10].any())
        self.assertFalse(mask[:,70:].any())
        self.assertEqual(mask[40,40],255)

    def test_invalid_roi(self):
        with self.assertRaisesRegex(ValueError,"outside"):
            self.sw._segment_image(self.rgb,self.alpha,"silhouette",{"roi_px":[90,90,100,100]})

    def test_skeleton_candidate(self):
        _,_,diagnostics=self.sw._segment_image(self.rgb,self.alpha,"technical_drawing",{})
        self.assertIn("adaptive_skeleton",[d["name"] for d in diagnostics])

    def test_no_acceptable_mask(self):
        with patch.object(self.sw,"_score_mask",return_value=(-2,{})):
            with self.assertRaisesRegex(ValueError,"foreground"):
                self.sw._segment_image(self.rgb,self.alpha,"silhouette",{})


class ExportVerificationTests(unittest.TestCase):
    def setUp(self):
        self.sw=FakeAutomation()
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"reference.png"
        self.assertTrue(cv2.imwrite(str(self.path),np.zeros((32,32),dtype=np.uint8)))
        self.payload={"reference_raster":str(self.path),"image_shape":[32,32]}
        self.sw._load_geometry_payload=Mock(return_value=({"success":False},None))

    def verify(self,**kwargs):
        return self.sw._validate_committed_geometry("Trace",self.payload,str(self.path.parent/"vector.json"),{},**kwargs)

    def test_missing_reference(self):
        self.path.unlink()
        self.assertFalse(self.verify()["pass"])
        self.sw._load_geometry_payload.assert_not_called()

    def test_wrong_shape(self):
        self.payload["image_shape"]=[64,64]
        self.assertFalse(self.verify()["pass"])
        self.sw._load_geometry_payload.assert_not_called()

    def test_unreadable_reference(self):
        self.path.write_bytes(b"not an image")
        self.assertFalse(self.verify()["pass"])

    def test_deadline(self):
        self.assertTrue(self.verify(deadline_monotonic=0)["budget_exceeded"])
        self.sw._load_geometry_payload.assert_not_called()

    def test_export_timeout(self):
        self.sw._load_geometry_payload.side_effect=TimeoutError("deadline")
        self.assertTrue(self.verify()["budget_exceeded"])

    def test_export_exception(self):
        self.sw._load_geometry_payload.side_effect=RuntimeError("export failed")
        self.assertIn("export failed",self.verify()["error"])

    def test_missing_geometry(self):
        self.assertFalse(self.verify()["pass"])

    def test_raster_timeout(self):
        self.sw._load_geometry_payload.return_value=({"success":True},{"entities":[]})
        with patch.object(self.sw,"_rasterize_committed_geometry",side_effect=TimeoutError("deadline")):
            self.assertTrue(self.verify()["budget_exceeded"])

    def test_raster_exception(self):
        self.sw._load_geometry_payload.return_value=({"success":True},{"entities":[]})
        with patch.object(self.sw,"_rasterize_committed_geometry",side_effect=ValueError("invalid geometry")):
            self.assertIn("invalid geometry",self.verify()["error"])


class SplineFallbackTests(unittest.TestCase):
    def test_closed_duplicate_endpoint(self):
        points=[[0,0],[1,0],[0,1],[0,0]]
        self.assertEqual(Ops._regularized_spline(points,.1,closed=True),points[:-1])

    def test_interpolation_failure(self):
        points=np.column_stack([np.arange(10),np.arange(10)])
        with patch("scipy.interpolate.splprep",side_effect=ValueError("fit failed")):
            result=Ops._regularized_spline(points,.1,max_fit_points=4)
        self.assertEqual(len(result),4)
        np.testing.assert_array_equal([result[0],result[-1]],points[[0,-1]])
