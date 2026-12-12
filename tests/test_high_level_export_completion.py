import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace as NS
import tempfile
from pathlib import Path

import test_high_level_bundle as fixtures
from test_v6 import FakeAutomation
from solidworks_mcp.automation.high_level import HighLevelOperations as Ops

MODULE = "solidworks_mcp.automation.high_level."


class ExportCompletion(unittest.TestCase):
    setUp = fixtures.BundleTests.setUp
    write = fixtures.BundleTests.write
    run_bundle = fixtures.BundleTests.run_bundle

    def test_document_failure_preserved(self):
        failure = {"success":False}
        self.sw.get_active_doc.return_value = (None,failure)
        self.assertIs(self.run_bundle(),failure)
        self.sw.record_rebuild.assert_not_called()

    def test_discovered_duplicate_targets(self):
        self.doc.GetBodies2 = lambda *a: [self.body, NS(Name="Other")]
        self.assertFalse(self.run_bundle(naming={"Body":"same","Other":"same"})["success"])
        self.sw._save_copy.assert_not_called()

    def test_discovered_existing_target(self):
        self.mesh.mkdir()
        target = self.mesh / "Body.stl"
        target.write_bytes(b"old")
        self.assertFalse(self.run_bundle()["success"])
        self.assertEqual(target.read_bytes(),b"old")
        self.sw._save_copy.assert_not_called()

    def test_discovered_source_target(self):
        self.source = self.root / "Body.stl"
        self.source.write_bytes(b"original")
        self.sw._get_doc_path.return_value = str(self.source)
        self.assertFalse(self.run_bundle(stl_directory=str(self.root))["success"])
        self.sw._save_copy.assert_not_called()

    def test_explicit_stl_suffix(self):
        self.assertTrue(self.run_bundle(bodies=["Body"],naming={"Body":"custom.stl"})["success"])
        self.assertTrue((self.mesh / "custom.stl").is_file())

    def test_discovered_stl_suffix(self):
        self.assertTrue(self.run_bundle(naming={"Body":"custom.stl"})["success"])
        self.assertTrue((self.mesh / "custom.stl").is_file())

    def test_native_missing_file(self):
        with self.assertRaisesRegex(ValueError,"too small"):
            Ops._inspect_sldprt(str(self.root / "missing"),timeout_sec=0)

    def test_step_too_small(self):
        self.step.write_bytes(b"short")
        with self.assertRaisesRegex(ValueError,"too small"):
            Ops._inspect_step(str(self.step))


class TessellationCompletion(unittest.TestCase):
    def setUp(self):
        self.sw = FakeAutomation()
        self.settings = dict(deviation_mm=.1,angle_tolerance_deg=10,max_triangles=10,
                             meters_to_unit=1,preserve_origin=True,binary=True,
                             backend="solidworks_itessellation")
        self.tess = NS(Tessellate=lambda:True,GetFacetCount=1,
                       GetFacetFins=lambda i:[0,1,2],
                       GetFinVertices=lambda i:[(0,1),(1,2),(2,0)][i],
                       GetVertexPoint=lambda i:[(0,0,0),(1,0,0),(0,1,0)][i],
                       GetVertexNormal=lambda i:[0,0,1])
        self.body = NS(Name="Body",GetTessellation=lambda *a:self.tess)

    def mesh(self):
        with patch(MODULE+"typed",return_value=self.body):
            return self.sw._tessellate_body(self.body,self.settings)

    def test_no_tessellation(self):
        self.body.GetTessellation = lambda *a:None
        with self.assertRaisesRegex(RuntimeError,"no object"):
            self.mesh()

    def test_tessellate_false(self):
        self.tess.Tessellate = lambda:False
        with self.assertRaisesRegex(RuntimeError,"returned false"):
            self.mesh()

    def test_no_facets(self):
        self.tess.GetFacetCount = 0
        with self.assertRaisesRegex(RuntimeError,"no facets"):
            self.mesh()

    def test_facet_budget(self):
        self.tess.GetFacetCount = 11
        with self.assertRaisesRegex(RuntimeError,"max_triangles"):
            self.mesh()

    def test_invalid_fin(self):
        self.tess.GetFinVertices = lambda i:[0]
        with self.assertRaisesRegex(RuntimeError,"two vertices"):
            self.mesh()

    def test_invalid_fin_count(self):
        self.tess.GetFacetFins = lambda i:[0,1]
        with self.assertRaisesRegex(RuntimeError,"three fins"):
            self.mesh()

    def test_invalid_loop(self):
        self.tess.GetFinVertices = lambda i:[0,1]
        with self.assertRaisesRegex(RuntimeError,"three-vertex loop"):
            self.mesh()

    def test_invalid_coordinate(self):
        self.tess.GetVertexPoint = lambda i:[0,0]
        with self.assertRaisesRegex(RuntimeError,"invalid vertex"):
            self.mesh()

    def test_degenerate_triangle(self):
        self.tess.GetVertexPoint = lambda i:[i,0,0]
        with self.assertRaisesRegex(RuntimeError,"degenerate"):
            self.mesh()

    def test_missing_normals_preserve_winding(self):
        self.tess.GetVertexNormal = lambda i:[]
        triangles,_ = self.mesh()
        self.assertEqual(triangles[0][0],(0,0,1))

    def test_opposite_normals_reverse_winding(self):
        self.tess.GetVertexNormal = lambda i:[0,0,-1]
        triangles,_ = self.mesh()
        self.assertEqual(triangles[0][0],(0,0,-1))
        self.assertEqual(triangles[0][2],(0,1,0))

    def test_missing_stl_output(self):
        with tempfile.TemporaryDirectory() as root:
            with patch.object(self.sw,"_tessellate_body",return_value=([],{})), patch.object(self.sw,"_write_stl"):
                with self.assertRaisesRegex(RuntimeError,"produced no file"):
                    self.sw._export_body_stl(None,self.body,str(Path(root)/"out.stl"),self.settings)
