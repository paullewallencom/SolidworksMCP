import unittest
from unittest.mock import patch
import numpy as np
from solidworks_mcp.automation import deep_vectorization as dv


class DeepVectorizationTests(unittest.TestCase):
    def setUp(self):
        self.mask=np.zeros((100,120),dtype=bool)
        self.mask[20:60,20:60]=True
        self.mask[70:90,80:100]=True
        self.rgb=np.full((100,120,3),255,dtype=np.uint8)
        self.rgb[self.mask]=0

    def test_largest(self):
        self.assertEqual(dv._largest_component(self.mask).sum(),1600)

    def test_keep_all(self):
        np.testing.assert_array_equal(dv._largest_component(self.mask,True),self.mask)

    def test_empty_component(self):
        with self.assertRaises(RuntimeError):
            dv._largest_component(np.zeros_like(self.mask))

    def test_interior_preferred(self):
        mask=self.mask.copy()
        mask[:15,:]=True
        self.assertEqual(dv._largest_component(mask).sum(),1600)

    def test_component_largest(self):
        mask,report=dv._select_components(self.mask,{"component_policy":"largest"},"outer_silhouette")
        self.assertEqual(mask.sum(),1600)
        self.assertEqual(report["discarded"],1)

    def test_component_prompt(self):
        mask,report=dv._select_components(self.mask,{"positive_points_px":[[85,75]]},"outer_silhouette")
        self.assertEqual(mask.sum(),400)
        self.assertEqual(report["selected"],1)

    def test_component_all(self):
        mask,report=dv._select_components(self.mask,{},"all_region_boundaries")
        np.testing.assert_array_equal(mask,self.mask)
        self.assertEqual(report["selected"],2)

    def test_component_guided(self):
        mask,_=dv._select_components(self.mask,{"positive_points_px":[[25,25],[85,75],[-1,0]]},"guided_components")
        np.testing.assert_array_equal(mask,self.mask)

    def test_component_guided_missing(self):
        with self.assertRaises(RuntimeError):
            dv._select_components(self.mask,{},"guided_components")

    def test_component_invalid_policy(self):
        with self.assertRaises(ValueError):
            dv._select_components(self.mask,{"component_policy":"unknown"},"outer_silhouette")

    def test_component_min_area(self):
        with self.assertRaises(RuntimeError):
            dv._select_components(self.mask,{"min_area_px":2000},"outer_silhouette")

    def test_roi(self):
        self.assertEqual(dv._roi_mask((100,120),{"roi_px":[-10,20,30,40]}).sum(),600)

    def test_roi_invalid(self):
        for roi in ([1,2],[200,0,300,20]):
            with self.assertRaises(ValueError):
                dv._roi_mask((100,120),{"roi_px":roi})

    def test_coarse_prompt(self):
        box,positive,negative,mask,threshold=dv._coarse_prompt(self.rgb,{})
        self.assertEqual(mask.sum(),1600)
        self.assertTrue(mask[int(positive[0][1]),int(positive[0][0])])
        self.assertEqual(negative,[])
        self.assertGreaterEqual(threshold,6)

    def test_explicit_prompt(self):
        trace={"mode":"all_region_boundaries","box_px":[1,2,110,95],"positive_points_px":[[25,25]],"negative_points_px":[[0,0]],"background_threshold":20}
        box,pos,neg,mask,threshold=dv._coarse_prompt(self.rgb,trace)
        self.assertEqual(box,[1,2,110,95])
        self.assertEqual(pos,trace["positive_points_px"])
        self.assertEqual(neg,trace["negative_points_px"])
        self.assertEqual(mask.sum(),2000)
        self.assertEqual(threshold,20)

    def test_sam_ranking(self):
        chosen,score,report=dv._select_sam_mask([np.ones_like(self.mask),self.mask],[.99,.9],self.mask)
        np.testing.assert_array_equal(chosen,self.mask)
        self.assertEqual(score,.9)
        self.assertEqual(len(report),2)

    def test_sam_empty(self):
        with self.assertRaises(RuntimeError):
            dv._select_sam_mask([],[],self.mask)

    def test_boundary_identity(self):
        report=dv._boundary_metrics(self.mask,self.mask)
        self.assertEqual(report["iou"],1)
        self.assertEqual(report["max_px"],0)

    def test_boundary_shift(self):
        report=dv._boundary_metrics(self.mask,np.roll(self.mask,3,axis=1))
        self.assertLess(report["iou"],1)
        self.assertAlmostEqual(report["max_px"],3)

    def test_boundary_empty(self):
        with self.assertRaises(RuntimeError):
            dv._boundary_metrics(self.mask,np.zeros_like(self.mask))

    def test_ink_multiple_components(self):
        good=dv._ink_support(self.rgb,self.mask)
        image=self.rgb.copy()
        image[70:90,80:100]=255
        bad=dv._ink_support(image,self.mask)
        self.assertGreater(good["support_ratio"],bad["support_ratio"])
        self.assertEqual(bad["support_ratio"],0)

    def test_ink_tiny_component(self):
        mask=np.zeros_like(self.mask)
        mask[20,20]=True
        with self.assertRaises(RuntimeError):
            dv._ink_support(self.rgb,mask)

    def test_perturbations(self):
        result=dv._perturbations(self.rgb,["jpeg_q90","resample_75","gamma_108"])
        self.assertEqual(len(result),3)
        for image in result.values():
            self.assertEqual(image.shape,self.rgb.shape)
            self.assertEqual(image.dtype,np.uint8)

    def test_unknown_perturbation(self):
        with self.assertRaises(ValueError):
            dv._perturbations(self.rgb,["unknown"])

    def test_quality_gate(self):
        sam={"selected_model_score":1}
        ink={"support_ratio":1,"gradient_offset_abs_p95_px":0}
        consensus={"iou":1,"p95_px":0}
        stability={"jpeg":{"iou":1,"p95_px":0,"outlier_ratio_gt2px":0}}
        passed,thresholds,checks=dv._quality_gate(sam,ink,consensus,stability,{})
        self.assertTrue(passed)
        self.assertTrue(all(checks.values()))
        stability["jpeg"]["iou"]=.5
        self.assertFalse(dv._quality_gate(sam,ink,consensus,stability,{})[0])

    def test_invalid_trace_before_model_load(self):
        with patch.object(dv,"_load_models") as load:
            for trace,error in [({"mode":"unknown"},ValueError),({"mode":"stroke_edges"},NotImplementedError),({"edge_semantics":"unknown"},ValueError),({"alpha_threshold":2},ValueError)]:
                with self.assertRaises(error):
                    dv.vectorize_region(self.rgb,None,trace)
            load.assert_not_called()

    def test_nonfinite_alpha(self):
        with patch.object(dv,"_load_models"),patch.object(dv,"_run_sam",return_value=(self.mask,{})),patch.object(dv,"_run_matte",return_value=(np.full(self.mask.shape,np.nan),None,2)):
            with self.assertRaisesRegex(RuntimeError,"nonfinite"):
                dv.vectorize_region(self.rgb,None)

    def test_pipeline(self):
        alpha=self.mask.astype(np.float32)
        sam={"selected_model_score":1}
        ink={"support_ratio":1,"gradient_offset_abs_p95_px":0}
        with patch.object(dv,"_load_models"),patch.object(dv,"_run_sam",return_value=(self.mask,sam)),patch.object(dv,"_run_matte",return_value=(alpha,alpha,2)),patch.object(dv,"_ink_support",return_value=ink):
            result=dv.vectorize_region(self.rgb,None,{"mode":"all_region_boundaries"})
        self.assertTrue(result.quality["pass"])
        self.assertEqual(result.confidence,1)
        np.testing.assert_array_equal(result.mask,self.mask.astype(np.uint8)*255)
        self.assertEqual(len(result.quality["stability"]),3)

    def test_pipeline_failed_quality(self):
        alpha=self.mask.astype(np.float32)
        with patch.object(dv,"_load_models"),patch.object(dv,"_run_sam",return_value=(self.mask,{"selected_model_score":.5})),patch.object(dv,"_run_matte",return_value=(alpha,alpha,2)),patch.object(dv,"_ink_support",return_value={"support_ratio":1,"gradient_offset_abs_p95_px":0}):
            result=dv.vectorize_region(self.rgb,None,validation={"stability_perturbations":[]})
        self.assertFalse(result.quality["pass"])
        self.assertLess(result.confidence,.75)
        self.assertEqual(np.count_nonzero(result.mask),1600)


    def test_cache_refs_ignore_directories_and_stale_revisions(self):
        import tempfile
        from pathlib import Path
        from types import SimpleNamespace
        import sys
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "models--org--model"
            snapshots = root / "snapshots"
            snapshots.mkdir(parents=True)
            refs = root / "refs"
            refs.mkdir()
            (refs / "nested").mkdir()
            (refs / "empty").write_text("", encoding="utf-8")
            (refs / "stale").write_text("missing", encoding="utf-8")
            with patch.dict(sys.modules, {"huggingface_hub.constants":
                            SimpleNamespace(HF_HUB_CACHE=directory)}):
                self.assertFalse(dv._hf_repo_cached("org/model"))
                (snapshots / "valid").mkdir()
                (refs / "main").write_text("valid", encoding="utf-8")
                self.assertTrue(dv._hf_repo_cached("org/model"))

    def test_background_prompt_does_not_select_component(self):
        selected, report = dv._select_components(
            self.mask, {"positive_points_px": [[0, 0], [85, 75]]},
            "guided_components")
        self.assertEqual(selected.sum(), 400)
        self.assertEqual(report["selected"], 1)
        self.assertFalse(selected[25, 25])

    def test_empty_contour_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "no external contour"):
            dv._contour_points(np.zeros_like(self.mask))

    def test_silhouette_stability_fills_holes(self):
        mask = self.mask.copy()
        mask[30:40, 30:40] = False
        alpha = mask.astype(np.float32)
        with patch.object(dv, "_load_models"), patch.object(
                dv, "_run_sam", return_value=(mask, {"selected_model_score": 1})), patch.object(
                dv, "_run_matte", return_value=(alpha, alpha, 2)), patch.object(
                dv, "_ink_support", return_value={"support_ratio": 1, "gradient_offset_abs_p95_px": 0}):
            result = dv.vectorize_region(self.rgb, None, {"mode": "outer_silhouette"},
                                         {"stability_perturbations": ["gamma_108"]})
        self.assertEqual(np.count_nonzero(result.mask), 1600)
        self.assertEqual(result.quality["stability"]["gamma_108"]["iou"], 1)
