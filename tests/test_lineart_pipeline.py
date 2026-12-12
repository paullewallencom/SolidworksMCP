import unittest
from unittest.mock import patch
import numpy as np
from solidworks_mcp.automation import lineart_vectorization as la


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.image = np.full((40, 40, 3), 255, np.uint8)
        self.image[20, 5:35] = 0
        self.skeleton = np.zeros((40, 40), bool)
        self.skeleton[20, 5:35] = True
        self.report = dict(balanced_support=1., distance_p95_px=0.,
                           dexined_threshold=.5, teed_threshold=.5,
                           consensus_radius_px=2.)
        self.validation = dict(stability_perturbations=["gamma_108"],
                               min_line_gradient_median=0.)
        self.trace = dict(mode="stroke_centerlines", min_branch_length_px=2)

    def run_pipeline(self, trace=None, validation=None, consensus=None, report=None):
        settings = dict(self.trace)
        settings.update(trace or {})
        checks = dict(self.validation)
        checks.update(validation or {})
        with patch.object(la, "_load_models", return_value={}), patch.object(
                la, "_model_consensus", return_value=(
                    self.skeleton if consensus is None else consensus,
                    self.report if report is None else report)):
            return la.vectorize_line_art(self.image, settings, checks)

    def test_centerline(self):
        result = self.run_pipeline()
        self.assertTrue(result.quality["pass"])
        self.assertEqual(len(result.paths), 1)
        self.assertEqual(result.paths[0]["role"], "stroke_centerline")
        self.assertFalse(result.paths[0]["closed"])
        self.assertEqual(result.confidence, 1.)

    def test_reference_raster(self):
        result = self.run_pipeline()
        self.assertEqual(result.reference.dtype, np.uint8)
        self.assertEqual(set(np.unique(result.reference)), {0, 255})
        np.testing.assert_array_equal(result.reference > 0, self.skeleton)

    def test_visible_ink(self):
        result = self.run_pipeline({"mode": "all_visible_edges"})
        self.assertEqual(result.paths[0]["role"], "visible_edge")
        self.assertEqual(result.quality["applied_trace"]["edge_topology_source"], "ink_centerline")

    def test_visible_ridge(self):
        result = self.run_pipeline({"mode": "all_visible_edges", "edge_topology_source": "ensemble_ridge"})
        self.assertTrue(result.quality["pass"])
        self.assertEqual(result.quality["applied_trace"]["edge_topology_source"], "ensemble_ridge")

    def test_invalid_topology(self):
        with self.assertRaises(ValueError):
            self.run_pipeline({"mode": "all_visible_edges", "edge_topology_source": "bad"})

    def ring(self):
        self.image[:] = 255
        self.image[8:32, 8:32] = 0
        self.image[13:27, 13:27] = 255

    def test_outer_edge(self):
        self.ring()
        result = self.run_pipeline({"mode": "stroke_edges", "stroke_edge_side": "outer_edge"})
        self.assertEqual(len(result.paths), 1)
        self.assertEqual(result.paths[0]["role"], "outer_edge")
        self.assertTrue(result.paths[0]["closed"])

    def test_inner_edge(self):
        self.ring()
        result = self.run_pipeline({"mode": "stroke_edges", "stroke_edge_side": "inner_edge"})
        self.assertEqual(result.paths[0]["role"], "inner_edge")

    def test_both_edges(self):
        self.ring()
        result = self.run_pipeline({"mode": "stroke_edges", "stroke_edge_side": "both"})
        self.assertEqual({p["role"] for p in result.paths}, {"outer_edge", "inner_edge"})

    def test_invalid_edge_side(self):
        with self.assertRaises(ValueError):
            self.run_pipeline({"mode": "stroke_edges"})

    def test_no_paths(self):
        with self.assertRaisesRegex(RuntimeError, "no paths"):
            self.run_pipeline({"min_branch_length_px": 100})

    def test_invalid_path_radius(self):
        with self.assertRaises(ValueError):
            self.run_pipeline({"path_consensus_radius_px": 100})

    def test_model_rejection(self):
        with self.assertRaisesRegex(RuntimeError, "independent model support"):
            self.run_pipeline(consensus=np.roll(self.skeleton, 10, axis=0))

    def test_perturbation_rejection(self):
        shifted = np.roll(self.skeleton, 10, axis=0)
        with patch.object(la, "_load_models", return_value={}), patch.object(
                la, "_model_consensus", side_effect=[
                    (self.skeleton, self.report), (shifted, self.report)]):
            with self.assertRaisesRegex(RuntimeError, "perturbation stability"):
                la.vectorize_line_art(self.image,
                    dict(self.trace, mode="all_visible_edges", edge_topology_source="ensemble_ridge"),
                    self.validation)

    def test_model_quality_failure(self):
        result = self.run_pipeline(report=dict(self.report, balanced_support=.6))
        self.assertFalse(result.quality["pass"])
        self.assertFalse(result.quality["checks"]["independent_model_consensus"])
        self.assertAlmostEqual(result.confidence, .6)

    def test_spatial_quality_failure(self):
        result = self.run_pipeline(report=dict(self.report, distance_p95_px=4.))
        self.assertFalse(result.quality["checks"]["model_spatial_agreement"])

    def test_gradient_quality_failure(self):
        result = self.run_pipeline(validation={"min_line_gradient_median": 100000})
        self.assertFalse(result.quality["checks"]["source_gradient"])

    def test_rejected_path_accounting(self):
        self.image[8, 5:35] = 0
        result = self.run_pipeline()
        self.assertEqual(len(result.paths), 1)
        self.assertEqual(len(result.quality["rejected_paths"]), 1)
        self.assertAlmostEqual(result.quality["rejected_length_ratio"], .5)
        self.assertFalse(result.quality["checks"]["rejected_length"])

    def test_diagnostics(self):
        result = self.run_pipeline()
        self.assertEqual(result.diagnostics[0]["paths"], len(result.paths))
        self.assertEqual(result.diagnostics[0]["score"], result.confidence)

    def test_model_override(self):
        with self.assertRaises(ValueError):
            la.vectorize_line_art(self.image, self.trace, model_config={"model": "other"})

    def test_invalid_ratio_thresholds(self):
        with patch.object(la, "_load_models") as load:
            for key in ("min_path_model_support", "min_path_stability_support",
                        "min_model_consensus", "max_rejected_length_ratio"):
                for value in (-.1, 1.1, float("nan"), float("inf")):
                    with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                        la.vectorize_line_art(self.image, self.trace, {key: value})
            load.assert_not_called()

    def test_invalid_numeric_thresholds(self):
        with patch.object(la, "_load_models") as load:
            for key in ("line_stability_radius_px", "max_model_consensus_p95_px",
                        "min_line_gradient_median"):
                for value in (-1, float("nan"), float("inf")):
                    with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                        la.vectorize_line_art(self.image, self.trace, {key: value})
            load.assert_not_called()

    def test_invalid_probability_maps(self):
        good = self.skeleton.astype(float)
        for bad in (np.zeros((2, 2)), np.full(good.shape, np.nan),
                    np.full(good.shape, np.inf), np.full(good.shape, -1.),
                    np.full(good.shape, 1.1)):
            with self.subTest(shape=bad.shape), patch.object(
                    la, "_infer", side_effect=[good, bad]):
                with self.assertRaisesRegex(RuntimeError, "Invalid line-art model probability"):
                    la._model_consensus(self.image, {}, {})

    def test_disjoint_models(self):
        with patch.object(la, "_infer", side_effect=[
                self.skeleton.astype(float), np.roll(self.skeleton, 10, axis=0).astype(float)]):
            with self.assertRaisesRegex(RuntimeError, "no mutually supported edges"):
                la._model_consensus(self.image, {}, {})
