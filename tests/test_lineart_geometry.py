import unittest
from unittest.mock import patch
import numpy as np
from solidworks_mcp.automation import lineart_vectorization as la


class GraphTests(unittest.TestCase):
    def test_empty(self):
        paths, report = la._graph_paths(np.zeros((12, 12), bool), 1, 10)
        self.assertEqual(paths, [])
        self.assertEqual(report["raw_paths"], 0)

    def test_horizontal(self):
        s = np.zeros((12, 12), bool)
        s[4, 2:9] = True
        paths, _ = la._graph_paths(s, 1, 10)
        self.assertEqual(len(paths), 1)
        self.assertEqual(paths[0]["length_px"], 6)
        self.assertFalse(paths[0]["closed"])

    def test_diagonal(self):
        paths, _ = la._graph_paths(np.eye(8, dtype=bool), 1, 10)
        self.assertAlmostEqual(paths[0]["length_px"], 7 * np.sqrt(2))

    def test_open_corner(self):
        s = np.zeros((5, 5), bool)
        s[1, 1:3] = True
        s[2, 2] = True
        paths, _ = la._graph_paths(s, 1, 10)
        self.assertEqual(len(paths), 1)
        self.assertFalse(paths[0]["closed"])

    def test_closed_square(self):
        s = np.zeros((12, 12), bool)
        s[2:8, 2] = s[2:8, 7] = True
        s[2, 2:8] = s[7, 2:8] = True
        paths, _ = la._graph_paths(s, 1, 10)
        self.assertEqual(len(paths), 1)
        self.assertTrue(paths[0]["closed"])
        self.assertEqual(paths[0]["length_px"], 20)

    def test_short_discard(self):
        s = np.zeros((12, 12), bool)
        s[2, 2:5] = True
        paths, report = la._graph_paths(s, 3, 10)
        self.assertEqual(paths, [])
        self.assertEqual(report["discarded_short_length_px"], 2)

    def test_spur(self):
        s = np.zeros((20, 20), bool)
        s[10, 2:18] = True
        s[9, 10] = True
        paths, report = la._graph_paths(s, 3, 10)
        self.assertEqual(len(paths), 1)
        self.assertEqual(report["pruned_spurs"], 1)
        self.assertEqual(paths[0]["length_px"], 15)

    def test_path_budget(self):
        s = np.zeros((12, 12), bool)
        s[2, 2:9] = s[8, 2:9] = True
        with self.assertRaisesRegex(RuntimeError, "max_paths"):
            la._graph_paths(s, 1, 1)


class RasterTests(unittest.TestCase):
    def setUp(self):
        self.image = np.full((32, 32, 3), 255, np.uint8)
        self.image[8:24, 8:24] = 0
        self.image[12:20, 12:20] = 255

    def test_roi_full(self):
        self.assertTrue(la._roi_mask((10, 12), {}).all())

    def test_roi_clipped(self):
        mask = la._roi_mask((10, 12), {"roi_px": [-3, 2, 20, 5]})
        self.assertEqual(mask.sum(), 36)

    def test_roi_invalid(self):
        for roi in ([1, 2], [20, 20, 30, 30]):
            with self.assertRaises(ValueError):
                la._roi_mask((10, 12), {"roi_px": roi})

    def test_ink_auto(self):
        mask, threshold = la._ink_mask(self.image, {})
        self.assertTrue(mask[9, 9])
        self.assertFalse(mask[16, 16])
        self.assertLessEqual(threshold, 160)

    def test_ink_explicit(self):
        mask, threshold = la._ink_mask(self.image, {"stroke_threshold": 100})
        self.assertEqual(threshold, 100)
        self.assertFalse(mask[0, 0])

    def test_invalid_threshold(self):
        for value in (-1, 255, float("nan")):
            with self.assertRaises(ValueError):
                la._ink_mask(self.image, {"stroke_threshold": value})

    def test_edge_roles(self):
        mask, _ = la._ink_mask(self.image, {})
        for side, count in (("both", 2), ("outer_edge", 1), ("inner_edge", 1)):
            paths, _ = la._stroke_edge_paths(mask, side, 1, 10)
            self.assertEqual(len(paths), count)
            self.assertTrue(all(p["closed"] for p in paths))
            if side != "both":
                self.assertEqual(paths[0]["role"], side)

    def test_edge_budget(self):
        mask, _ = la._ink_mask(self.image, {})
        with self.assertRaises(RuntimeError):
            la._stroke_edge_paths(mask, "both", 1, 1)

    def test_edge_discard(self):
        mask, _ = la._ink_mask(self.image, {})
        paths, report = la._stroke_edge_paths(mask, "both", 1000, 10)
        self.assertEqual(paths, [])
        self.assertEqual(report["discarded_short_paths"], 2)

    def test_raster_line(self):
        raster = la._paths_to_raster([{"points": [[2, 4], [8, 4]]}], (12, 12))
        self.assertEqual(raster.sum(), 7)

    def test_gradient_empty(self):
        self.assertEqual(la._gradient_support(self.image, [])["sample_count"], 0)

    def test_gradient_edge(self):
        report = la._gradient_support(self.image, [{"points": [[8, 10], [8, 11]]}])
        self.assertEqual(report["sample_count"], 2)
        self.assertGreater(report["median"], 0)

    def test_perturbations(self):
        result = la._perturbations(self.image, ["jpeg_q90", "resample_75", "gamma_108"])
        self.assertEqual(len(result), 3)
        for image in result.values():
            self.assertEqual(image.shape, self.image.shape)
            self.assertEqual(image.dtype, np.uint8)

    def test_unknown_perturbation(self):
        with self.assertRaises(ValueError):
            la._perturbations(self.image, ["unknown"])


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.s = np.zeros((20, 20), bool)
        self.s[8, 4:16] = True
        self.image = np.zeros((20, 20, 3), np.uint8)

    def test_identical(self):
        result = la._skeleton_metrics(self.s, self.s, 1)
        self.assertEqual(result["balanced_support"], 1)
        self.assertEqual(result["max_px"], 0)

    def test_shift(self):
        result = la._skeleton_metrics(self.s, np.roll(self.s, 3, axis=0), 1)
        self.assertEqual(result["balanced_support"], 0)
        self.assertEqual(result["p95_px"], 3)

    def test_empty_comparison(self):
        with self.assertRaises(RuntimeError):
            la._skeleton_metrics(self.s, np.zeros_like(self.s), 1)

    def test_model_consensus(self):
        with patch.object(la, "_infer", return_value=self.s.astype(float)):
            result, report = la._model_consensus(self.image, {}, {})
        np.testing.assert_array_equal(result, self.s)
        self.assertEqual(report["balanced_support"], 1)

    def test_empty_model(self):
        with patch.object(la, "_infer", side_effect=[self.s.astype(float), np.zeros_like(self.s, dtype=float)]):
            with self.assertRaises(RuntimeError):
                la._model_consensus(self.image, {}, {})

    def test_invalid_model_settings(self):
        for trace in ({"dexined_threshold": 0}, {"consensus_radius_px": 9}):
            with self.assertRaises(ValueError):
                la._model_consensus(self.image, trace, {})

    def test_path_filter(self):
        paths = [{"points": [[4, 8], [5, 8]]}, {"points": [[4, 18], [5, 18]]}]
        selected, rejected = la._filter_paths_by_stability(paths, [self.s], 1, .8)
        self.assertEqual(len(selected), 1)
        self.assertEqual(len(rejected), 1)
        self.assertEqual(selected[0]["stability_min_support"], 1)
        self.assertEqual(rejected[0]["stability_min_support"], 0)

    def test_invalid_inputs_before_load(self):
        with patch.object(la, "_load_models") as load:
            for trace, validation in (
                ({"mode": "bad"}, {}),
                ({"mode": "stroke_centerlines", "min_branch_length_px": float("nan")}, {}),
                ({"mode": "stroke_centerlines", "max_paths": 0}, {}),
                ({"mode": "stroke_centerlines"}, {"stability_perturbations": []}),
            ):
                with self.assertRaises(ValueError):
                    la.vectorize_line_art(self.image, trace, validation)
            load.assert_not_called()


class GraphTopologyRegressionTests(unittest.TestCase):
    def test_disconnected_loop_and_open_chain(self):
        s = np.zeros((24, 24), bool)
        s[2:8, 2] = s[2:8, 7] = True
        s[2, 2:8] = s[7, 2:8] = True
        s[15, 3:19] = True
        paths, report = la._graph_paths(s, 1, 10)
        self.assertEqual(len(paths), 2)
        self.assertEqual(report["raw_paths"], 2)
        self.assertEqual(sorted(p["length_px"] for p in paths), [15, 20])
        self.assertEqual(sum(p["closed"] for p in paths), 1)

    def test_junction_preserves_all_long_edges(self):
        s = np.zeros((25, 25), bool)
        s[12, 2:23] = True
        s[2:13, 12] = True
        paths, report = la._graph_paths(s, 3, 10)
        self.assertEqual(len(paths), 3)
        self.assertEqual(report["pruned_spurs"], 0)
        self.assertEqual(sum(p["length_px"] for p in paths), 30)
        self.assertTrue(all(not p["closed"] for p in paths))

    def test_empty_contour_is_discarded(self):
        mask = np.zeros((12, 12), bool)
        contour = np.empty((0, 1, 2), dtype=np.int32)
        with patch("cv2.findContours", return_value=([contour], None)):
            paths, report = la._stroke_edge_paths(mask, "both", 1, 10)
        self.assertEqual(paths, [])
        self.assertEqual(report["discarded_short_paths"], 1)

    def test_pruning_budget_preserves_main_chain(self):
        s = np.zeros((20, 20), bool)
        s[10, 2:18] = True
        s[9, 10] = True
        paths, report = la._graph_paths(s, 3, 10, max_pruning_passes=1)
        self.assertEqual(report["pruned_spurs"], 1)
        self.assertEqual(report["skeleton_pixels"], 16)
        self.assertEqual(len(paths), 1)
        self.assertEqual(paths[0]["length_px"], 15)
        self.assertFalse(paths[0]["closed"])
        self.assertEqual(paths, la._graph_paths(s, 3, 10)[0])

    def test_zero_pruning_budget_retains_junction(self):
        s = np.zeros((20, 20), bool)
        s[10, 2:18] = True
        s[9, 10] = True
        paths, report = la._graph_paths(s, 3, 10, max_pruning_passes=0)
        self.assertEqual(report["pruned_spurs"], 0)
        self.assertEqual(report["skeleton_pixels"], 17)
        self.assertEqual(report["discarded_short_paths"], 1)
        self.assertEqual(len(paths), 2)
        self.assertEqual(sum(p["length_px"] for p in paths), 15)
