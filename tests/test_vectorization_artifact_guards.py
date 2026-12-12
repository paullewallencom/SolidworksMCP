import unittest
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import numpy as np
from PIL import Image
from solidworks_mcp.automation.vectorization import ImageSketchOperations
from solidworks_mcp.automation.parametric import ParametricSketchOperations
from solidworks_mcp.automation.base import SolidWorksAutomation


class Harness(ImageSketchOperations, ParametricSketchOperations, SolidWorksAutomation):
    pass


class VectorizationArtifactGuards(unittest.TestCase):
    def setUp(self):
        self.sw=Harness()
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=str(Path(tmp.name)/"input.png")
        self.mask=np.zeros((100,100),dtype=np.uint8)
        self.mask[20:80,20:80]=255
        Image.fromarray(self.mask).convert("RGB").save(self.path)
        self.line={"type":"line","start":[0,0],"end":[1,0],"fit_error_mm":0.}

    def analyze(self, quality=None, entities=None, debug=None, **kwargs):
        quality=dict(quality or {"backend":"sam2_vitmatte","pass":True,
            "alpha":self.mask.astype(float)/255,"trimap":self.mask.copy()})
        result=SimpleNamespace(mask=self.mask,topology_field=self.mask,
            topology_level=(.5 / 255 if self.mask.max() <= 1 else .5),
            confidence=1.,diagnostics=[],quality=quality)
        options={"trace":{"backend":"deep","mode":"all_region_boundaries"},
            "contour_selection":{"roi_px":[0,0,100,100],"min_area_px":10},
            "calibration":{"mode":"mm_per_pixel","value":.1},
            "commit":{"mode":"analyze_only"},
            "debug":debug or {}}
        options.update(kwargs)
        with patch("solidworks_mcp.automation.deep_vectorization.vectorize_region",return_value=result) as segment, patch.object(self.sw,"_fit_loop_hybrid",return_value=(entities if entities is not None else [self.line],0.)):
            response=self.sw.image_to_sketch(self.path,"Sketch1",**options)
        return response,segment

    def test_alpha_write_failure(self):
        with patch("cv2.imwrite",return_value=False):
            result,_=self.analyze()
        self.assertFalse(result["success"])
        self.assertIn("alpha artifact",result["message"])

    def test_trimap_write_failure(self):
        with patch("cv2.imwrite",side_effect=[True,False]):
            result,_=self.analyze()
        self.assertFalse(result["success"])
        self.assertIn("trimap artifact",result["message"])

    def test_segmentation_artifacts_disabled(self):
        result,segment=self.analyze(debug={"save_segmentation_artifacts":False,"save_overlay":False,"save_boundary_map":False,"save_reference_raster":False,"save_vector_json":False})
        self.assertTrue(segment.called)
        trace=segment.call_args.kwargs["trace"]
        self.assertEqual(trace["roi_px"],[0,0,100,100])
        self.assertEqual(trace["min_area_px"],10)
        self.assertFalse(Path(self.path).with_name("Sketch1.alpha.png").exists())

    def test_entity_budget_exceeded(self):
        result,_=self.analyze(entities=[self.line]*100,approximation={"max_entities":1})
        self.assertFalse(result["success"])
        self.assertIn("limit=",result["message"])

    def test_reference_raster_write_failure(self):
        with patch("cv2.imwrite",return_value=False):
            result,_=self.analyze(quality={"backend":"deep","pass":True},debug={"save_overlay":False,"save_boundary_map":False})
        self.assertFalse(result["success"])
        self.assertIn("reference raster",result["message"])

    def test_regularized_refinement_continues(self):
        points=np.column_stack([np.arange(30.),np.sin(np.arange(30.))])
        result=self.sw._regularized_spline(points,1e-12,max_fit_points=12,target_segment_length=100.)
        self.assertGreater(len(result),4)
        self.assertEqual(result[0],points[0].tolist())
        self.assertEqual(result[-1],points[-1].tolist())

    def test_segmentation_artifacts_written(self):
        result,_=self.analyze()
        for suffix in ("alpha.png","trimap.png"):
            self.assertTrue(Path(self.path).with_name("Sketch1."+suffix).is_file())

    def test_binary_reference_raster(self):
        self.mask=self.mask//255
        result,_=self.analyze(quality={"backend":"deep","pass":True})
        raster=Path(self.path).with_name("Sketch1.reference-mask.png")
        self.assertTrue(raster.is_file(), result)
        with Image.open(raster) as image:
            self.assertEqual(np.asarray(image).max(),255)

    def test_force_commit_without_acknowledgment(self):
        with patch.object(self.sw,"create_parametric_sketch") as create:
            result,_=self.analyze(commit={"mode":"force_commit"})
        create.assert_not_called()

    def test_commit_creation_deadline(self):
        import json
        from unittest.mock import Mock
        path=Path(self.path).with_suffix(".json")
        path.write_text(json.dumps({"schema":"solidworks-mcp/image-vector/v1","validation_pass":True,"confidence":1.,"loops":[{"closed":False,"entities":[{**self.line,"id":"a"}]}]}),encoding="utf-8")
        analysis={"success":True,"data":{"vector_json":str(path)}}
        with patch.object(self.sw,"create_parametric_sketch",return_value={"success":True}),patch.object(self.sw,"_estimate_vector_commit_seconds",return_value=1.),patch.object(self.sw,"_rollback_named_sketch",return_value=True) as rollback,patch("solidworks_mcp.automation.vectorization.time.monotonic",side_effect=[0.,100.]):
            result=self.sw.commit_vector_analysis(analysis,"Sketch1",budget={"max_elapsed_sec":10.})
        self.assertFalse(result["success"])
        rollback.assert_called_once_with("Sketch1")

    def test_commit_verification_deadline(self):
        import json
        path=Path(self.path).with_suffix(".json")
        path.write_text(json.dumps({"schema":"solidworks-mcp/image-vector/v1","validation_pass":True,"confidence":1.,"loops":[{"closed":False,"entities":[{**self.line,"id":"a"}]}]}),encoding="utf-8")
        analysis={"success":True,"data":{"vector_json":str(path)}}
        with patch.object(self.sw,"create_parametric_sketch",return_value={"success":True}),patch.object(self.sw,"_estimate_vector_commit_seconds",return_value=1.),patch.object(self.sw,"_validate_committed_geometry",return_value={"pass":True}),patch.object(self.sw,"_rollback_named_sketch",return_value=True) as rollback,patch("solidworks_mcp.automation.vectorization.time.monotonic",side_effect=[0.,2.,100.]):
            result=self.sw.commit_vector_analysis(analysis,"Sketch1",budget={"max_elapsed_sec":10.})
        self.assertFalse(result["success"])
        rollback.assert_called_once_with("Sketch1")

    def test_reverse_raster_write_failure(self):
        reference=Path(self.path).with_name("reference.png")
        Image.fromarray(self.mask).save(reference)
        payload={"reference_raster":str(reference),"image_shape":[100,100],
                 "source":self.path,"scale_mm_per_px":.1}
        roundtrip={"expected_entities":1,"exported_entities":1,"sampled_entities":1,
                   "missing_entity_ids":[],"extra_entity_ids":[],"metadata_mismatches":[]}
        with patch.object(self.sw,"_load_geometry_payload",return_value=({},{"entities":[]})),patch.object(self.sw,"_rasterize_committed_geometry",return_value=(self.mask,roundtrip)),patch.object(self.sw,"_save_overlay"),patch("cv2.imwrite",return_value=False):
            result=self.sw._validate_committed_geometry("Sketch1",payload,self.path,{})
        self.assertFalse(result["pass"])
        self.assertIn("Could not save",result["error"])

    def test_reverse_raster_line_metrics(self):
        reference=Path(self.path).with_name("reference.png")
        Image.fromarray(self.mask).save(reference)
        payload={"reference_raster":str(reference),"image_shape":[100,100],
                 "source":self.path,"scale_mm_per_px":.1,"trace":{"mode":"stroke_edges"}}
        roundtrip={"expected_entities":1,"exported_entities":1,"sampled_entities":1,
                   "missing_entity_ids":[],"extra_entity_ids":[],"metadata_mismatches":[]}
        with patch.object(self.sw,"_load_geometry_payload",return_value=({},{"entities":[]})),patch.object(self.sw,"_rasterize_committed_geometry",return_value=(self.mask,roundtrip)),patch.object(self.sw,"_save_overlay"):
            result=self.sw._validate_committed_geometry("Sketch1",payload,self.path,{})
        self.assertTrue(result["pass"],result)
        self.assertEqual(result["metrics"]["balanced_support"],1.)

    def test_lineart_control_budget(self):
        path={"points":[[20,20],[80,20]],"role":"stroke","closed":False,"length_px":60.}
        result=SimpleNamespace(reference=self.mask,paths=[path],confidence=1.)
        entity={"type":"b_spline","control_points":[[0,0],[1,0],[2,0],[3,0]],"fit_error_mm":0.}
        with patch("solidworks_mcp.automation.lineart_vectorization.vectorize_line_art",return_value=result),patch.object(self.sw,"_fit_open_path_hybrid",return_value=([entity],0.)):
            response=self.sw.image_to_sketch(self.path,"Sketch1",trace={"mode":"stroke_edges"},calibration={"mode":"mm_per_pixel","value":.1},approximation={"max_total_control_points":1},commit={"mode":"analyze_only"})
        self.assertFalse(response["success"])
        self.assertIn("budget",response["message"])

    def test_guided_components_topology(self):
        with patch.object(self.sw,"_extract_topology",wraps=self.sw._extract_topology) as extract:
            self.analyze(trace={"backend":"deep","mode":"guided_components"})
        self.assertEqual(extract.call_args.args[1]["mode"],"all_region_boundaries")

    def test_classical_custom_trace_preserves_topology_selection(self):
        with patch.object(self.sw,"_segment_image",return_value=(self.mask,1.,[])),patch.object(self.sw,"_extract_topology",wraps=self.sw._extract_topology) as extract:
            result=self.sw.image_to_sketch(self.path,"Sketch1",trace={"backend":"classical","mode":"custom"},contour_selection={"mode":"largest_external_only"},calibration={"mode":"mm_per_pixel","value":.1},commit={"mode":"analyze_only"})
        self.assertTrue(extract.called,result)
        self.assertEqual(extract.call_args.args[1]["mode"],"largest_external_only")
