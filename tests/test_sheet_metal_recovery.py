import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from pathlib import Path
from tempfile import TemporaryDirectory
from solidworks_mcp.automation import sheet_metal as sm
from test_v6 import FakeSolidAutomation


class SheetMetalRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.sw=FakeSolidAutomation()
        self.doc=self.sw.doc
        self.sw._require_part=Mock(return_value=(self.doc,None))
        self.sw._require_sheet_metal=Mock(return_value=(self.doc,None))
        self.sw.ensure_features_not_frozen=Mock()
        self.sw._close_active_sketch=Mock()
        self.fm=Mock()
        self.sw._typed_fm=Mock(return_value=self.fm)
        self.sw._verify_and_finish=Mock(return_value={"success":True,"data":{"feature_name":"Flange"},"message":"created"})
        for name,value in [("typed",None),("null_dispatch",None),("array_dispatch",None),("select_by_id2",True),("select_by_ray",True)]:
            p=patch.object(sm,name,return_value=value)
            p.start()
            self.addCleanup(p.stop)

    def test_disconnected(self):
        error={"success":False}
        self.sw._require_part.return_value=(None,error)
        self.sw._require_sheet_metal.return_value=(None,error)
        for name,args in [("create_base_flange",(1,)),("convert_to_sheet_metal",(1,)),("create_edge_flange",(["Edge"],)),("set_flat_pattern",()),("export_flat_pattern",("x.dxf",)),("get_sheet_metal_info",())]:
            with self.subTest(name=name):
                self.assertIs(getattr(self.sw,name)(*args),error)

    def test_outer_exceptions(self):
        self.sw._require_part.side_effect=RuntimeError("COM")
        self.sw._require_sheet_metal.side_effect=RuntimeError("COM")
        for name,args in [("create_base_flange",(1,)),("convert_to_sheet_metal",(1,)),("create_edge_flange",(["Edge"],)),("set_flat_pattern",()),("export_flat_pattern",("x.dxf",)),("get_sheet_metal_info",())]:
            with self.subTest(name=name):
                self.assertFalse(getattr(self.sw,name)(*args)["success"])

    def test_folder_exception_falls_back_to_tree(self):
        feature=NS(GetTypeName2="SheetMetal")
        self.sw._typed_fm.side_effect=RuntimeError("folder")
        self.sw._walk_features=lambda d:[NS(GetTypeName2="Boss"),feature]
        self.assertEqual(self.sw._sheet_metal_features(self.doc),[feature])

    def test_definition_missing(self):
        self.assertEqual(self.sw._sheet_metal_definition(NS(Name="Sheet")),{"feature":"Sheet"})

    def test_definition_invalid_values(self):
        info=self.sw._sheet_metal_definition(NS(Name="Sheet",GetDefinition=NS(Thickness="bad",BendRadius=None,KFactor=.4,ReliefRatio=.5,AutoReliefType=99)))
        self.assertIsNone(info["thickness_m"])
        self.assertIsNone(info["bend_radius_m"])
        self.assertEqual(info["relief_type"],99)

    def test_selection_manager_missing(self):
        self.doc.SelectionManager=None
        self.assertEqual(self.sw._selected_objects(self.doc),[])

    def test_selection_skips_null_objects(self):
        obj=object()
        self.doc.SelectionManager=NS(GetSelectedObjectCount2=lambda mark:2,GetSelectedObject6=lambda i,m:obj if i==2 else None)
        self.assertEqual(self.sw._selected_objects(self.doc),[obj])

    def test_invalid_entity_and_edge_ray(self):
        ray={"origin":[0,0,0],"direction":[1,0,0]}
        described,missing=self.sw._select_entities(self.doc,[42,{"ray":ray}],"EDGE",unit="mm")
        self.assertEqual(missing,[42])
        self.assertTrue(described[0]["selected"])

    def test_invalid_ray(self):
        ok,detail=self.sw._select_by_ray_typed(self.doc,{},sm.SwSelectTypeCode.swSelEDGES,0,False,"mm")
        self.assertFalse(ok)
        self.assertIn("error",detail)

    def test_face_ray(self):
        with patch.object(self.sw,"_select_face",return_value=(True,{"face":"A"})):
            described,missing=self.sw._select_entities(self.doc,[{"ray":{"origin":[0,0,0]}}],"FACE")
        self.assertFalse(missing)
        self.assertTrue(described[0]["selected"])

    def test_base_invalid_inputs(self):
        for kw in [dict(thickness=0),dict(thickness=1,direction="bad"),dict(thickness=1,relief_type="bad")]:
            self.assertFalse(self.sw.create_base_flange(**kw)["success"])
        self.fm.InsertSheetMetalBaseFlange2.assert_not_called()

    def test_base_missing_profile(self):
        self.sw.last_sketch=None
        self.assertFalse(self.sw.create_base_flange(1)["success"])

    def test_base_profile_selection_rejected(self):
        sm.select_by_id2.return_value=False
        self.assertFalse(self.sw.create_base_flange(1)["success"])

    def test_convert_invalid_inputs(self):
        for kw in [dict(thickness=0),dict(thickness=1,relief_type="bad"),dict(thickness=1,overlap="bad"),dict(thickness=1)]:
            self.assertFalse(self.sw.convert_to_sheet_metal(**kw)["success"])
        self.fm.InsertConvertToSheetMetal2.assert_not_called()

    def test_convert_face_missing(self):
        sm.select_by_id2.return_value=False
        self.assertFalse(self.sw.convert_to_sheet_metal(1,fixed_face="Face")["success"])

    def test_convert_edge_missing(self):
        sm.select_by_id2.side_effect=[True,False]
        self.assertFalse(self.sw.convert_to_sheet_metal(1,fixed_face="Face",bend_edges=["Edge"])["success"])

    def test_convert_explicit_edges(self):
        self.sw._is_sheet_metal=Mock(return_value=True)
        result=self.sw.convert_to_sheet_metal(1,fixed_face="Face",bend_edges=["Edge"],unit="mm")
        self.assertTrue(result["data"]["is_sheet_metal"])
        self.assertFalse(self.fm.InsertConvertToSheetMetal2.call_args.args[2])

    def test_convert_verification_failure(self):
        self.sw._verify_and_finish.return_value={"success":False}
        self.assertFalse(self.sw.convert_to_sheet_metal(1,fixed_face="Face")["success"])

    def test_edge_invalid_inputs(self):
        for kw in [dict(edges=[]),dict(edges=["E"],position="bad"),dict(edges=["E"],length_from="bad"),dict(edges=["E"],relief_type="bad")]:
            self.assertFalse(self.sw.create_edge_flange(**kw)["success"])

    def test_edge_selection_failure(self):
        sm.select_by_id2.return_value=False
        self.assertFalse(self.sw.create_edge_flange(["E"])["success"])

    def test_edge_selection_count_mismatch(self):
        self.sw._selected_objects=Mock(return_value=[])
        self.assertFalse(self.sw.create_edge_flange(["E"])["success"])

    def test_edge_custom_options_and_length_failure(self):
        self.sw._selected_objects=Mock(return_value=[object()])
        self.sw._set_flange_length=Mock(return_value=False)
        result=self.sw.create_edge_flange(["E"],bend_radius=2,flip=True,offset=3,trim_side_bends=False,relief_type="tear")
        self.assertTrue(result["success"])
        self.assertFalse(result["data"]["length_applied"])
        self.assertEqual(self.fm.InsertSheetMetalEdgeFlange2.call_args.args[2],sm.EDGE_FLANGE_USE_RELIEF_RATIO|sm.EDGE_FLANGE_FLIP_DIR|sm.EDGE_FLANGE_DO_OFFSET)

    def test_length_missing_name(self):
        self.assertFalse(self.sw._set_flange_length(self.doc,None,10,"mm"))

    def test_length_second_dimension(self):
        dim=NS(SystemValue=0)
        self.doc.Parameter=lambda name:dim if name.startswith("D2") else None
        self.assertTrue(self.sw._set_flange_length(self.doc,"Flange",10,"mm"))
        self.assertAlmostEqual(dim.SystemValue,.01)

    def test_length_readonly_dimension(self):
        class ReadOnly:
            @property
            def SystemValue(self):
                return 0
        self.doc.Parameter=lambda name:ReadOnly()
        self.assertFalse(self.sw._set_flange_length(self.doc,"Flange",10,"mm"))

    def test_flat_pattern_missing(self):
        self.sw._flat_pattern_feature=Mock(return_value=None)
        self.assertFalse(self.sw.set_flat_pattern()["success"])

    def test_flat_pattern_api_exception(self):
        self.sw._flat_pattern_feature=Mock(return_value=NS(Name="Flat",IsSuppressed=True,SetSuppression2=Mock(side_effect=RuntimeError("suppression"))))
        result=self.sw.set_flat_pattern()
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["api_error"],"suppression")

    def test_export_invalid_paths(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/"x.dxf"
            path.write_bytes(b"old")
            for name,kw in [("",{}),("x.txt",{}),(str(path),{"overwrite":False}),(str(Path(tmp)/"missing"/"x.dxf"),{})]:
                self.assertFalse(self.sw.export_flat_pattern(name,**kw)["success"])

    def test_export_exception_without_file(self):
        self.doc.ExportFlatPatternView=Mock(side_effect=RuntimeError("export"))
        with TemporaryDirectory() as tmp:
            result=self.sw.export_flat_pattern(str(Path(tmp)/"x.dxf"))
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["api_error"],"export")

    def test_export_empty_file(self):
        self.doc.ExportFlatPatternView=lambda path,options:Path(path).touch()
        with TemporaryDirectory() as tmp:
            self.assertFalse(self.sw.export_flat_pattern(str(Path(tmp)/"x.dxf"))["success"])

    def test_info_missing_flat_pattern_and_definition(self):
        self.sw._sheet_metal_features=Mock(return_value=[NS(Name="Sheet")])
        self.sw._flat_pattern_feature=Mock(return_value=None)
        result=self.sw.get_sheet_metal_info("mm")
        self.assertTrue(result["success"])
        self.assertIsNone(result["data"]["bodies"][0]["thickness"])
        self.assertFalse(result["data"]["flattened"])


class SheetMetalCompletionTests(unittest.TestCase):
    setUp=SheetMetalRecoveryTests.setUp

    def test_require_sheet_metal_propagates_part_error(self):
        error={"success":False,"message":"No active part"}
        self.sw._require_part.return_value=(None,error)
        self.assertEqual(sm.SheetMetalOperations._require_sheet_metal(self.sw),(None,error))

    def test_edge_verification_failure_skips_dimension_mutation(self):
        self.sw._selected_objects=Mock(return_value=[object()])
        error={"success":False,"message":"Feature verification failed"}
        self.sw._verify_and_finish.return_value=error
        self.sw._set_flange_length=Mock()
        self.assertIs(self.sw.create_edge_flange(["Edge"]),error)
        self.sw._set_flange_length.assert_not_called()

    def test_dimension_silent_rejection(self):
        class UnchangedDimension:
            @property
            def SystemValue(self):
                return .005
            @SystemValue.setter
            def SystemValue(self,value):
                pass
        self.doc.Parameter=lambda name:UnchangedDimension()
        self.assertFalse(self.sw._set_flange_length(self.doc,"Flange",10,"mm"))

    def test_dimension_readback_unavailable(self):
        class UnreadableDimension:
            @property
            def SystemValue(self):
                return None
            @SystemValue.setter
            def SystemValue(self,value):
                pass
        self.doc.Parameter=lambda name:UnreadableDimension()
        self.assertFalse(self.sw._set_flange_length(self.doc,"Flange",10,"mm"))

    def test_flat_pattern_without_measurable_extents(self):
        self.sw._sheet_metal_features=Mock(return_value=[NS(Name="Sheet")])
        self.sw._flat_pattern_feature=Mock(return_value=NS(Name="Flat",IsSuppressed=False))
        self.sw._feature_bbox_m=Mock(return_value=None)
        result=self.sw.get_sheet_metal_info("mm")
        self.assertTrue(result["success"])
        self.assertTrue(result["data"]["flattened"])
        self.assertIsNone(result["data"]["flat_pattern_extents"])
