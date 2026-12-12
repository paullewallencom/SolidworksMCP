import json
import subprocess
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace as NS

from test_v6 import FakeAutomation
from solidworks_mcp.automation.high_level import HighLevelOperations as Ops

MODULE = "solidworks_mcp.automation.high_level."


class OffsetGuards(unittest.TestCase):
    def setUp(self):
        points = [[0,0],[2,0],[2,2],[0,2],[0,0]]
        self.entities = [{"type":"line","start":a,"end":b}
                         for a,b in zip(points,points[1:])]

    def test_curved_polygon_rejected(self):
        with patch(MODULE+"subprocess.run") as run:
            with self.assertRaisesRegex(ValueError,"line polygons"):
                Ops._offset_profile_entities([{"type":"arc"}],1)
        run.assert_not_called()

    def test_discontinuous_polygon_rejected(self):
        self.entities[1]["start"] = [3,0]
        with patch(MODULE+"subprocess.run") as run:
            with self.assertRaisesRegex(ValueError,"contiguous"):
                Ops._offset_profile_entities(self.entities,1)
        run.assert_not_called()

    def test_open_polygon_rejected(self):
        with patch(MODULE+"subprocess.run") as run:
            with self.assertRaisesRegex(ValueError,"closed"):
                Ops._offset_profile_entities(self.entities[:-1],1)
        run.assert_not_called()

    def test_worker_timeout(self):
        with patch(MODULE+"subprocess.run",side_effect=subprocess.TimeoutExpired("worker",20)):
            with self.assertRaisesRegex(ValueError,"exceeded 20 seconds"):
                Ops._offset_profile_entities(self.entities,1)

    def test_worker_failure_diagnostics(self):
        for stderr,stdout,expected in (("bad polygon","","bad polygon"),("","bad output","bad output"),("","","unknown isolated")):
            with patch(MODULE+"subprocess.run",return_value=NS(returncode=1,stderr=stderr,stdout=stdout)):
                with self.assertRaisesRegex(ValueError,expected):
                    Ops._offset_profile_entities(self.entities,1)

    def test_worker_invalid_payload(self):
        for output in ("not json","{}"):
            with patch(MODULE+"subprocess.run",return_value=NS(returncode=0,stdout=output)):
                with self.assertRaisesRegex(ValueError,"invalid JSON"):
                    Ops._offset_profile_entities(self.entities,1)

    def test_worker_degenerate_polygon(self):
        with patch(MODULE+"subprocess.run",return_value=NS(returncode=0,stdout=json.dumps({"coordinates":[[0,0],[1,0]]}))):
            with self.assertRaisesRegex(ValueError,"degenerate"):
                Ops._offset_profile_entities(self.entities,1)


class InsertGuards(unittest.TestCase):
    def setUp(self):
        self.sw = FakeAutomation()
        self.sw.list_bodies = Mock(return_value={"success":True,"data":{"bodies":[{"name":"Host"}]}})
        self.sw.run_transaction = Mock(return_value={"success":False,"message":"transaction failed"})
        self.sw._offset_profile_entities = Mock(return_value=[{"type":"line"}])

    def insert(self, **kwargs):
        args = dict(insert_sketch={"name":"Insert","unit":"mm"},insert_extrude={},
                    host_body="Host",insert_body="New",clearance=1)
        args.update(kwargs)
        return self.sw.create_multibody_insert(**args)

    def rejected(self, **kwargs):
        result = self.insert(**kwargs)
        self.assertFalse(result["success"])
        self.sw.run_transaction.assert_not_called()
        return result

    def test_invalid_clearance(self):
        for value in (0,-1,float("nan"),float("inf")):
            self.rejected(clearance=value)
        self.sw.list_bodies.assert_not_called()

    def test_invalid_tolerance(self):
        for value in (-1,1,2,float("nan"),float("inf")):
            self.rejected(clearance_tolerance=value)
        self.sw.list_bodies.assert_not_called()

    def test_listing_failure(self):
        failure = {"success":False}
        self.sw.list_bodies.return_value = failure
        self.assertIs(self.rejected(),failure)

    def test_missing_host(self):
        self.rejected(host_body="Missing")
        self.sw._offset_profile_entities.assert_not_called()

    def test_duplicate_insert(self):
        self.rejected(insert_body="Host")
        self.sw._offset_profile_entities.assert_not_called()

    def test_offset_failure(self):
        self.sw._offset_profile_entities.side_effect = ValueError("invalid polygon")
        self.rejected()

    def test_pocket_unit_mismatch(self):
        self.rejected(pocket_sketch={"unit":"in"})

    def test_extrusion_unit_mismatch(self):
        self.rejected(insert_extrude={"unit":"in"})

    def test_cut_unit_mismatch(self):
        self.rejected(pocket_cut={"unit":"in"})

    def test_transaction_failure_preserved(self):
        self.assertIs(self.insert(),self.sw.run_transaction.return_value)
        args,kwargs = self.sw.run_transaction.call_args
        operations = args[1]
        self.assertEqual(kwargs["invariants"]["solid_body_count"],2)
        self.assertEqual(kwargs["invariants"]["required_bodies"],["Host","New"])
        self.assertEqual(operations[4]["args"]["scope_bodies"],["Host"])
        self.assertFalse(operations[1]["args"]["merge"])
        self.assertAlmostEqual(operations[7]["args"]["min_clearance"],.9999)

    def test_explicit_pocket_preserves_validation(self):
        self.insert(pocket_sketch={"name":"Pocket","validation":{"other":True}})
        operations = self.sw.run_transaction.call_args.args[1]
        self.assertEqual(operations[3]["args"]["validation"],
                         {"other":True,"require_closed":True,"closed_contours":1})
        self.sw._offset_profile_entities.assert_not_called()
