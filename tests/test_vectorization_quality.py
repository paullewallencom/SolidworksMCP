import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
import numpy as np
from test_v6 import FakeAutomation
from solidworks_mcp.automation.vectorization import ImageSketchOperations as Ops


class OfflineGateTests(unittest.TestCase):
    def setUp(self):
        self.sw=FakeAutomation()
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"vector.json"
        self.payload={"schema":"solidworks-mcp/image-vector/v1","validation_pass":True,"confidence":.99}
        self.path.write_text(json.dumps(self.payload),encoding="utf-8")
        self.analysis={"success":True,"data":{"vector_json":str(self.path)}}
        self.sw.create_parametric_sketch=Mock()

    def run_gate(self,commit=None):
        return self.sw.commit_vector_analysis(self.analysis,"Trace",commit=commit)

    def reject(self,commit=None):
        self.assertFalse(self.run_gate(commit)["success"])
        self.sw.create_parametric_sketch.assert_not_called()

    def test_preview(self):
        self.assertEqual(self.run_gate({"mode":"preview"}),self.analysis)
        self.sw.create_parametric_sketch.assert_not_called()

    def test_analyze(self):
        self.assertEqual(self.run_gate({"mode":"analyze_only"}),self.analysis)

    def test_missing_file(self):
        self.path.unlink()
        self.reject()

    def test_bad_json(self):
        self.path.write_text("{",encoding="utf-8")
        self.reject()

    def test_nonobject_payload(self):
        for value in (None,[],1):
            self.path.write_text(json.dumps(value),encoding="utf-8")
            self.reject()

    def test_bad_schema(self):
        self.path.write_text("{}",encoding="utf-8")
        self.reject()

    def test_bad_mode(self):
        self.reject({"mode":"unknown"})

    def test_invalid_threshold(self):
        for value in (-1,2,float("nan"),float("inf"),None,"bad"):
            self.reject({"min_confidence":value})

    def test_invalid_confidence(self):
        for value in (-1,2,float("nan"),float("inf"),None,"bad"):
            self.analysis["data"]["confidence"]=value
            self.reject()

    def test_low_confidence(self):
        self.analysis["data"]["confidence"]=.1
        self.reject()

    def test_nonboolean_validation(self):
        for value in ("false",1,[],None):
            self.analysis["data"]["validation_pass"]=value
            self.reject()

    def test_force_requires_ack(self):
        self.analysis["data"]["validation_pass"]=False
        self.reject({"mode":"force_commit"})

    def test_failed_analysis(self):
        self.analysis={"success":False}
        self.reject()

    def test_missing_analysis(self):
        self.analysis=None
        self.reject()


class ContourVerificationTests(unittest.TestCase):
    def order(self,parts,tolerance=.01):
        return Ops._order_sampled_contour([{"entity_id":str(i),"points":p} for i,p in enumerate(parts)],tolerance)

    def test_empty(self):
        self.assertEqual(self.order([]),([],[],False))

    def test_invalid_samples(self):
        for part in ([],[[0,0]],[[0,0,0],[1,1,1]],[[0,0],[float("nan"),1]],[0,1]):
            self.assertEqual(self.order([part]),([],[],False))

    def test_invalid_tolerance(self):
        for value in (-1,float("nan"),float("inf")):
            with self.assertRaises(ValueError):
                self.order([[[0,0],[1,0]]],value)

    def test_reversed_and_reordered(self):
        points,owners,connected=self.order([[[0,0],[1,0]],[[3,0],[2,0]],[[2,0],[1,0]]])
        self.assertTrue(connected)
        self.assertEqual(points,[[0,0],[1,0],[2,0],[3,0]])
        self.assertEqual(owners,["0","0","2","1"])

    def test_disconnected(self):
        points,owners,connected=self.order([[[0,0],[1,0]],[[3,0],[4,0]]])
        self.assertFalse(connected)
        self.assertEqual(len(points),2)

    def test_tolerance(self):
        self.assertTrue(self.order([[[0,0],[1,0]],[[1.005,0],[2,0]]])[2])

    def test_open_connected_not_closed(self):
        points,_,connected=self.order([[[0,0],[1,0]],[[1,0],[2,0]]])
        self.assertTrue(connected)
        self.assertNotEqual(points[0],points[-1])


class CommittedSamplingTests(unittest.TestCase):
    def setUp(self):
        self.sw=FakeAutomation()

    def test_reversed_tessellation(self):
        p=self.sw._sample_committed_entity({"evaluation_points":[[2,0],[0,0]]},{"fit_points":[[0,0],[2,0]]})
        np.testing.assert_array_equal(p,[[0,0],[2,0]])

    def test_composite_orientation(self):
        p=self.sw._sample_committed_entity({"commit_conversion":"batched_composite_nurbs","curve_evaluation":{"orientation_reversed":True},"tessellation_points":[[2,0],[0,0]]},{})
        np.testing.assert_array_equal(p,[[0,0],[2,0]])

    def test_invalid_arc(self):
        self.assertEqual(self.sw._sample_committed_entity({},{"type":"arc"}).shape,(0,2))

    def test_invalid_circle(self):
        self.assertEqual(self.sw._sample_committed_entity({"center":[0,0],"radius":0},{"type":"circle"}).shape,(0,2))

    def test_circle(self):
        p=self.sw._sample_committed_entity({"center":[2,3],"radius":4},{"type":"circle"})
        np.testing.assert_allclose(np.linalg.norm(p-[2,3],axis=1),4)

    def test_clockwise_arc(self):
        p=self.sw._sample_committed_entity({"center":[0,0],"start":[1,0],"end":[0,-1]},{"type":"arc","direction":-1})
        np.testing.assert_allclose(p[-1],[0,-1],atol=1e-10)
        self.assertTrue((p[:,1]<=1e-10).all())

    def test_missing_export_id(self):
        with self.assertRaisesRegex(ValueError,"missing entity IDs"):
            self.sw._rasterize_committed_geometry({"entities":[]},[{"entities":[{"id":"a","type":"line"}]}],np.eye(3),(32,32),True)

    def test_deadline(self):
        with self.assertRaises(TimeoutError):
            self.sw._rasterize_committed_geometry({"entities":[{"id":"a","type":"line"}]},[{"entities":[{"id":"a","type":"line"}]}],np.eye(3),(32,32),True,deadline_monotonic=0)
