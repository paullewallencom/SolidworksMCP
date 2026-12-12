import hashlib
import subprocess
import sys
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import numpy as np
from solidworks_mcp.automation import lineart_vectorization as la


class InfrastructureTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.addCleanup(la._verified_file.cache_clear)
        la._verified_file.cache_clear()
        self.probe = dict(torch=True, cuda=True, device="Test GPU",
                          torch_cuda_build="12.4", probe="test")

    def probe_cuda(self, version, completed=None, error=None):
        (self.root / "version.py").write_text(version, encoding="utf-8")
        spec = NS(submodule_search_locations=[str(self.root)])
        with patch.object(la.importlib.util, "find_spec", return_value=spec), patch.object(
                la.subprocess, "run", return_value=completed, side_effect=error):
            return la._lightweight_cuda_probe()

    def test_no_torch(self):
        with patch.object(la.importlib.util, "find_spec", return_value=None):
            self.assertFalse(la._lightweight_cuda_probe()["torch"])

    def test_cuda_ready(self):
        result = self.probe_cuda("cuda: str = '12.4'", NS(returncode=0, stdout="\nTest GPU\n"))
        self.assertTrue(result["cuda"])
        self.assertEqual(result["device"], "Test GPU")

    def test_cpu_build(self):
        result = self.probe_cuda("cuda = None", NS(returncode=0, stdout="GPU"))
        self.assertFalse(result["cuda"])

    def test_driver_failure(self):
        result = self.probe_cuda("cuda = '12.4'", NS(returncode=1, stdout="GPU"))
        self.assertFalse(result["cuda"])

    def test_driver_missing(self):
        result = self.probe_cuda("cuda = '12.4'", error=FileNotFoundError())
        self.assertFalse(result["cuda"])

    def test_driver_timeout(self):
        result = self.probe_cuda("cuda = '12.4'", error=subprocess.TimeoutExpired("nvidia-smi", 3))
        self.assertFalse(result["cuda"])

    def test_missing_metadata(self):
        with patch.object(la.importlib.util, "find_spec", return_value=NS(submodule_search_locations=[])), patch.object(
                la.subprocess, "run", return_value=NS(returncode=0, stdout="")):
            result = la._lightweight_cuda_probe()
        self.assertIsNone(result["torch_cuda_build"])
        self.assertFalse(result["cuda"])

    def test_checksum(self):
        path = self.root / "model.pt"
        data = b"x" * (1024 * 1024 + 13)
        path.write_bytes(data)
        stat = path.stat()
        args = (str(path), stat.st_size, stat.st_mtime_ns)
        digest = hashlib.sha256(data).hexdigest().upper()
        self.assertTrue(la._verified_file(*args, digest))
        self.assertFalse(la._verified_file(*args, "0" * 64))
        self.assertTrue(la._verified_file(*args, digest))
        self.assertEqual(la._verified_file.cache_info().hits, 1)

    def report(self, verified=True, error=None):
        with patch.object(la, "_model_directory", return_value=self.root), patch.object(
                la, "_lightweight_cuda_probe", return_value=self.probe), patch.object(
                la, "_verified_file", return_value=verified, side_effect=error):
            return la.capability_report()

    def create_models(self):
        for spec in la.MODEL_SPECS.values():
            (self.root / spec["filename"]).write_bytes(b"test")

    def test_missing_models(self):
        report = self.report()
        self.assertFalse(report["available"])
        self.assertTrue(all(not item["exists"] for item in report["models"].values()))

    def test_verified_models(self):
        self.create_models()
        report = self.report()
        self.assertTrue(report["available"])
        self.assertEqual(set(report["supported_modes"]), la.LINE_ART_MODES)

    def test_bad_checksum(self):
        self.create_models()
        self.assertFalse(self.report(verified=False)["available"])

    def test_unreadable_model(self):
        self.create_models()
        report = self.report(error=PermissionError("denied"))
        self.assertFalse(report["available"])
        self.assertTrue(all(not item["sha256_verified"] for item in report["models"].values()))

    def test_cuda_unavailable(self):
        self.create_models()
        self.probe["cuda"] = False
        self.assertFalse(self.report()["available"])


class LoadingTests(unittest.TestCase):
    def setUp(self):
        self.cache = patch.object(la, "_MODEL_BUNDLE", None)
        self.cache.start()
        self.addCleanup(self.cache.stop)

    def test_unavailable(self):
        with patch.object(la, "capability_report", return_value={"available": False}):
            with self.assertRaisesRegex(RuntimeError, "unavailable"):
                la._load_models()

    def test_cached_models(self):
        model = Mock()
        model.eval.return_value = model
        torch = NS(jit=NS(load=Mock(return_value=model)))
        with patch.dict(sys.modules, {"torch": torch}), patch.object(
                la, "capability_report", return_value={"available": True}) as report:
            first = la._load_models()
            second = la._load_models()
        self.assertIs(first, second)
        self.assertEqual(set(first["models"]), set(la.MODEL_SPECS))
        self.assertEqual(torch.jit.load.call_count, 2)
        self.assertEqual(model.eval.call_count, 2)
        report.assert_called_once()
        for call in torch.jit.load.call_args_list:
            self.assertEqual(call.kwargs["map_location"], "cuda")

    def test_failed_load_not_cached(self):
        torch = NS(jit=NS(load=Mock(side_effect=RuntimeError("load failed"))))
        with patch.dict(sys.modules, {"torch": torch}), patch.object(
                la, "capability_report", return_value={"available": True}):
            with self.assertRaisesRegex(RuntimeError, "load failed"):
                la._load_models()
        self.assertIsNone(la._MODEL_BUNDLE)


class FakeTensor:
    def __init__(self, values):
        self.values = values

    def to(self, device):
        self.device = device
        return self

    def __getitem__(self, index):
        return FakeTensor(self.values[index])

    def float(self):
        return self

    def cpu(self):
        return self

    def numpy(self):
        return self.values


class InferenceTests(unittest.TestCase):
    def check_inference(self, name, multiple):
        image = np.full((19, 23, 3), 128, np.uint8)
        seen = []
        def model(tensor):
            seen.append(tensor)
            return [FakeTensor(np.zeros((1, 1, *tensor.values.shape[2:]), np.float32))]
        torch = NS(from_numpy=FakeTensor, inference_mode=nullcontext,
                   sigmoid=lambda t: FakeTensor(1 / (1 + np.exp(-t.values))))
        result = la._infer(image, name, {"torch": torch, "models": {name: model}})
        self.assertEqual(result.shape, (19, 23))
        np.testing.assert_allclose(result, .5)
        self.assertEqual(seen[0].device, "cuda")
        self.assertEqual(seen[0].values.shape, (1, 3, ((19+multiple-1)//multiple)*multiple,
                                                ((23+multiple-1)//multiple)*multiple))
        np.testing.assert_allclose(seen[0].values[0, :, 0, 0],
                                   128 - np.array(la.MODEL_SPECS[name]["mean_bgr"], np.float32))

    def test_dexined(self):
        self.check_inference("dexined", 16)

    def test_teed(self):
        self.check_inference("teed", 8)
