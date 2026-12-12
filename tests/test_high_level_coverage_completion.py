import shutil
import unittest
from pathlib import Path
from unittest.mock import Mock

import numpy as np
import test_high_level_bundle as bundle
import test_high_level_sweep_plan_guards as sweep
from test_v6 import FakeAutomation
from solidworks_mcp.automation.high_level import HighLevelOperations as Ops


class SweepCompletion(unittest.TestCase):
    setUp = sweep.SweepPlanGuards.setUp
    sweep = sweep.SweepPlanGuards.sweep

    def test_explicit_radius_overrides_profile_default(self):
        self.sweep(profile={"sketch_name":"Profile","diameter":4}, min_bend_radius=7)
        operations = self.sw.run_transaction.call_args.kwargs["operations"]
        self.assertEqual(operations[1]["args"]["min_bend_radius"],7)

    def test_near_duplicate_samples_compacted(self):
        sw = FakeAutomation()
        sw._sample_geometry = Mock(return_value=([[0,0],[1e-13,0],[1,0]],None))
        result = sw._path_quality_from_geometry({"entities":[{"type":"line"}]},2)
        self.assertTrue(result["pass"])
        self.assertEqual(result["intersection_count"],0)


class StagingCompletion(unittest.TestCase):
    setUp = bundle.BundleTests.setUp
    write = bundle.BundleTests.write
    run_bundle = bundle.BundleTests.run_bundle

    def test_already_removed_staging_directory(self):
        def fail_after_removal(doc, path):
            shutil.rmtree(Path(path).parent)
            return {"success":False}
        self.sw._save_copy.side_effect = fail_after_removal
        result = self.run_bundle()
        self.assertFalse(result["success"])
        self.assertFalse(self.part.exists())
        self.sw.export_file.assert_not_called()


class DeviationCompletion(unittest.TestCase):
    def test_empty_masks_have_no_deviation_zones(self):
        mask = np.zeros((20,20),dtype=np.uint8)
        self.assertEqual(Ops._mask_deviation_zones(mask,mask,1),[])
