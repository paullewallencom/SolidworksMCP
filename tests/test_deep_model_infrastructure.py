import sys
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, MagicMock, patch

import numpy as np
from solidworks_mcp.automation import deep_vectorization as dv
from solidworks_mcp.automation import lineart_vectorization as lv


class DeepModelInfrastructureTests(unittest.TestCase):
    def setUp(self):
        self.mask=np.zeros((100,120),dtype=bool)
        self.mask[20:60,20:60]=True
        self.rgb=np.full((100,120,3),255,dtype=np.uint8)
        self.rgb[self.mask]=0
        self.torch=NS(cuda=NS(is_available=Mock(return_value=True)),
                      bfloat16="bf16",inference_mode=nullcontext,
                      autocast=lambda *a,**k:nullcontext())
        self.transformers=NS(**{name:Mock() for name in
            ("Sam2Model","Sam2Processor","VitMatteForImageMatting","VitMatteImageProcessor")})

    def test_cache_discovery(self):
        with tempfile.TemporaryDirectory() as tmp,patch.dict(sys.modules,{"huggingface_hub.constants":NS(HF_HUB_CACHE=tmp)}):
            root=Path(tmp)/"models--org--model"
            self.assertFalse(dv._hf_repo_cached("org/model"))
            (root/"snapshots"/"revision").mkdir(parents=True)
            self.assertTrue(dv._hf_repo_cached("org/model"))
            (root/"refs").mkdir()
            (root/"refs"/"main").write_text("revision",encoding="utf-8")
            self.assertTrue(dv._hf_repo_cached("org/model"))

    def test_cache_empty(self):
        with tempfile.TemporaryDirectory() as tmp,patch.dict(sys.modules,{"huggingface_hub.constants":NS(HF_HUB_CACHE=tmp)}):
            (Path(tmp)/"models--org--model"/"snapshots").mkdir(parents=True)
            self.assertFalse(dv._hf_repo_cached("org/model"))

    def test_cache_import_error(self):
        with patch.dict(sys.modules,{"huggingface_hub.constants":None}):
            self.assertFalse(dv._hf_repo_cached("org/model"))

    def test_capability_ready(self):
        with patch("importlib.util.find_spec",return_value=object()),patch.object(lv,"_lightweight_cuda_probe",return_value={"cuda":True,"device":"fake"}),patch.object(lv,"capability_report",return_value={"available":True}),patch.object(dv,"_hf_repo_cached",return_value=True):
            report=dv.capability_report()
        self.assertTrue(report["available"])
        self.assertTrue(report["line_art_backend_ready"])

    def test_capability_probe_failure(self):
        with patch("importlib.util.find_spec",return_value=None),patch.object(lv,"_lightweight_cuda_probe",side_effect=RuntimeError("probe")),patch.object(dv,"_hf_repo_cached",return_value=False):
            report=dv.capability_report()
        self.assertFalse(report["available"])
        self.assertEqual(report["readiness_probe"],"unavailable")

    def test_load_and_reuse(self):
        with patch.dict(sys.modules,{"torch":self.torch,"transformers":self.transformers}),patch.object(dv,"_MODEL_BUNDLE",None):
            first=dv._load_models("sam","matte")
            second=dv._load_models("sam","matte")
            self.assertIs(first,second)
            self.transformers.Sam2Processor.from_pretrained.assert_called_once_with("sam",local_files_only=True)
            self.transformers.Sam2Model.from_pretrained.assert_called_once_with("sam",local_files_only=True,dtype="bf16")
            self.assertIsNot(first,dv._load_models("sam2","matte"))

    def test_load_requires_cuda(self):
        self.torch.cuda.is_available.return_value=False
        with patch.dict(sys.modules,{"torch":self.torch,"transformers":self.transformers}),patch.object(dv,"_MODEL_BUNDLE",None):
            with self.assertRaisesRegex(RuntimeError,"CUDA"):
                dv._load_models("sam","matte")

    def test_load_cache_failure(self):
        self.transformers.Sam2Processor.from_pretrained.side_effect=OSError("missing")
        with patch.dict(sys.modules,{"torch":self.torch,"transformers":self.transformers}),patch.object(dv,"_MODEL_BUNDLE",None):
            with self.assertRaisesRegex(RuntimeError,"local cache"):
                dv._load_models("sam","matte")
            self.assertIsNone(dv._MODEL_BUNDLE)

    def sam_bundle(self):
        processor=Mock()
        processor.return_value.to.return_value={"original_sizes":[[100,120]]}
        processor.post_process_masks.return_value=[[NS(numpy=lambda:np.array([self.mask]))]]
        model=Mock(device="cuda")
        model.return_value.iou_scores.detach.return_value.float.return_value.cpu.return_value.numpy.return_value=np.array([[[.99]]])
        return {"torch":self.torch,"sam_processor":processor,"sam_model":model}

    def test_sam_prompt_modes(self):
        for mode in ("combined","point","box"):
            with self.subTest(mode=mode):
                bundle=self.sam_bundle()
                mask,report=dv._run_sam(self.rgb,bundle,{},prompt_mode=mode)
                np.testing.assert_array_equal(mask,self.mask)
                self.assertEqual(report["prompt_mode"],mode)
                kwargs=bundle["sam_processor"].call_args.kwargs
                self.assertEqual("input_points" in kwargs,mode!="box")
                self.assertEqual("input_boxes" in kwargs,mode!="point")

    def test_sam_multi_component(self):
        rgb=self.rgb.copy()
        rgb[70:90,80:100]=0
        original=dv._run_sam
        def route(image,bundle,trace,prompt_mode="combined"):
            if trace.get("_single_component"):
                mask=np.zeros_like(self.mask)
                x,y=map(int,trace["positive_points_px"][0])
                if x<70:
                    mask[20:60,20:60]=True
                else:
                    mask[70:90,80:100]=True
                return mask,{"selected_model_score":.95}
            return original(image,bundle,trace,prompt_mode)
        with patch.object(dv,"_run_sam",side_effect=route):
            mask,report=original(rgb,{},{"mode":"all_region_boundaries"})
        self.assertEqual(mask.sum(),2000)
        self.assertEqual(len(report["component_runs"]),2)

    def test_sam_component_limit(self):
        rgb=self.rgb.copy()
        rgb[70:90,80:100]=0
        with self.assertRaisesRegex(RuntimeError,"max_components"):
            dv._run_sam(rgb,{},{"mode":"all_region_boundaries","max_components":1})

    def test_sam_no_eligible_components(self):
        with self.assertRaisesRegex(RuntimeError,"no components"):
            dv._run_sam(self.rgb,{},{"mode":"all_region_boundaries","min_area_px":9999})

    def test_matte_trimap_and_clamping(self):
        processor=Mock()
        processor.return_value.to.return_value={}
        model=Mock(device="cuda")
        alpha=MagicMock()
        alpha.__getitem__.return_value.float.return_value.cpu.return_value.numpy.return_value=np.full(self.mask.shape,.4,dtype=np.float32)
        model.return_value.alphas=alpha
        bundle={"torch":self.torch,"matte_processor":processor,"matte_model":model}
        for trace in ({},{"trimap_radius_px":1}):
            result,trimap,radius=dv._run_matte(self.rgb,self.mask,bundle,trace)
            self.assertGreaterEqual(radius,2)
            self.assertEqual(result[40,40],1)
            self.assertEqual(result[0,0],0)
            self.assertEqual(set(np.unique(trimap)),{0,128,255})

    def test_empty_stability_cannot_pass(self):
        passed,_,checks=dv._quality_gate({"selected_model_score":1},{"support_ratio":1,"gradient_offset_abs_p95_px":0},{"iou":1,"p95_px":0},{},{})
        self.assertFalse(passed)
        for name in ("perturbation_iou","perturbation_p95","perturbation_outliers"):
            self.assertFalse(checks[name])
