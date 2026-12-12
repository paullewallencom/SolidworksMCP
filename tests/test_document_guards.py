"""Document persistence and COM failure regression tests."""
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch, PropertyMock
from solidworks_mcp.automation import documents as dm
from test_v6 import FakeSolidAutomation, FakeSolidDoc


class DocumentGuardTests(unittest.TestCase):
    def setUp(self):
        self.doc = FakeSolidDoc()
        self.sw = FakeSolidAutomation(self.doc)
        self.app = NS()
        self.sw._sw_app = self.app
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)/"part.sldprt"
        p = patch.object(type(self.sw),"is_connected",new_callable=PropertyMock,return_value=True)
        self.connected = p.start()
        self.addCleanup(p.stop)
        p = patch.object(dm.win32com.client,"VARIANT",side_effect=lambda kind,value:NS(value=value))
        p.start()
        self.addCleanup(p.stop)

    def test_connection_failure_propagates(self):
        self.connected.return_value = False
        error = {"success":False,"message":"connection failed"}
        self.sw.connect = Mock(return_value=error)
        for name,args in [("create_new_part",()),("create_new_assembly",()),("open_document",(str(self.path),)),("list_open_documents",())]:
            with self.subTest(name=name):
                self.assertIs(getattr(self.sw,name)(*args),error)

    def test_active_document_failure_propagates(self):
        error = {"success":False,"message":"connection failed"}
        self.sw.get_active_doc = lambda:(None,error)
        for name in ("save_document","close_document","get_document_info"):
            self.assertIs(getattr(self.sw,name)(),error)

    def test_template_unsupported(self):
        self.assertEqual(self.sw._resolve_document_template("unknown"),(None,"unsupported"))

    def test_template_configured_missing(self):
        self.sw._config = NS(part_template=str(self.path))
        self.assertEqual(self.sw._resolve_document_template("part"),(None,"configured_path_missing"))

    def test_template_configured_exists(self):
        self.path.touch()
        self.sw._config = NS(part_template=str(self.path))
        self.assertEqual(self.sw._resolve_document_template("part"),(str(self.path),"mcp_config"))

    def test_template_discovered(self):
        self.path.touch()
        self.sw._config = NS()
        with patch.object(dm,"find_template",return_value=str(self.path)):
            self.assertEqual(self.sw._resolve_document_template("part"),(str(self.path),"filesystem_discovery"))

    def test_template_native_preference(self):
        self.path.touch()
        self.sw._config = NS()
        self.app.GetUserPreferenceStringValue = lambda code:str(self.path)
        with patch.object(dm,"find_template",return_value=None),patch.object(dm,"resolve_solidworks_constant",return_value=1):
            self.assertEqual(self.sw._resolve_document_template("part"),(str(self.path),"solidworks_user_preference"))

    def test_template_constant_unavailable(self):
        self.sw._config = NS()
        with patch.object(dm,"find_template",return_value=None),patch.object(dm,"resolve_solidworks_constant",side_effect=LookupError):
            self.assertEqual(self.sw._resolve_document_template("part"),(None,"not_configured"))

    def test_create_template_rejected(self):
        self.sw._resolve_document_template = lambda kind:(str(self.path),"mcp_config")
        self.app.NewDocument = Mock(return_value=None)
        for name in ("create_new_part","create_new_assembly"):
            self.assertFalse(getattr(self.sw,name)()["success"])

    def test_create_view_failure_is_nonfatal(self):
        self.sw._resolve_document_template = lambda kind:(str(self.path),"mcp_config")
        self.app.NewDocument = Mock(return_value=self.doc)
        self.doc.ShowNamedView2 = Mock(side_effect=RuntimeError("view"))
        for name in ("create_new_part","create_new_assembly"):
            self.assertTrue(getattr(self.sw,name)()["success"])

    def test_create_exception(self):
        self.sw._create_from_template = Mock(side_effect=RuntimeError("COM"))
        for name in ("create_new_part","create_new_assembly"):
            self.assertFalse(getattr(self.sw,name)()["success"])

    def test_open_missing_file(self):
        self.app.OpenDoc6 = Mock()
        self.assertFalse(self.sw.open_document(str(self.path))["success"])
        self.app.OpenDoc6.assert_not_called()

    def test_open_all_options(self):
        path = self.path.with_suffix(".sldasm")
        path.touch()
        self.app.OpenDoc6 = Mock(return_value=self.doc)
        result = self.sw.open_document(str(path),True,True,True,True,"Science",True)
        self.assertTrue(result["success"],result)
        self.assertEqual(result["data"]["options"],455)
        self.assertEqual(result["data"]["configuration"],"Science")
        self.assertEqual(self.app.OpenDoc6.call_args.args[:4],(str(path),2,455,"Science"))

    def test_open_com_error_code(self):
        self.path.touch()
        def open_doc(path,kind,options,config,errors,warnings):
            errors.value = 42
            warnings.value = 7
            return self.doc
        self.app.OpenDoc6 = open_doc
        result = self.sw.open_document(str(self.path))
        self.assertFalse(result["success"])
        self.assertEqual(result["data"],{"errors":42,"warnings":7})

    def test_open_exception(self):
        self.path.touch()
        self.app.OpenDoc6 = Mock(side_effect=RuntimeError("COM"))
        self.assertFalse(self.sw.open_document(str(self.path))["success"])

    def test_neutral_import_options_unavailable(self):
        path = self.path.with_suffix(".step")
        path.touch()
        self.app.GetImportFileData = Mock(side_effect=RuntimeError("COM"))
        self.app.LoadFile4 = Mock(return_value=self.doc)
        result = self.sw.open_document(str(path))
        self.assertTrue(result["success"],result)
        self.assertEqual(result["data"]["imported_format"],"step")
        self.assertIsNone(self.app.LoadFile4.call_args.args[2].value)

    def test_neutral_import_error(self):
        self.app.GetImportFileData = lambda path:None
        self.app.LoadFile4 = Mock(return_value=None)
        self.assertFalse(self.sw._import_neutral_file(str(self.path),".stl")["success"])

    def test_save_copy_requires_path(self):
        self.assertFalse(self.sw.save_document(copy=True)["success"])
        self.assertFalse(self.sw.save_document(save_referenced=True)["success"])

    def test_save_wrong_native_extension(self):
        self.doc.SaveAs = Mock()
        self.assertFalse(self.sw.save_document(str(self.path.with_suffix(".sldasm")))["success"])
        self.doc.SaveAs.assert_not_called()

    def test_save_existing_file_protected(self):
        self.path.write_text("original")
        self.doc.SaveAs = Mock()
        self.assertFalse(self.sw.save_document(str(self.path),overwrite=False)["success"])
        self.assertEqual(self.path.read_text(),"original")
        self.doc.SaveAs.assert_not_called()

    def test_save_creates_directory(self):
        path = self.path.parent/"nested"/"part.sldprt"
        def save(p):
            Path(p).write_text("saved")
            return True
        self.doc.SaveAs = save
        self.assertTrue(self.sw.save_document(str(path))["success"])
        self.assertTrue(path.is_file())

    def test_save_fallback_saveas2(self):
        self.doc.SaveAs = Mock(side_effect=RuntimeError("COM"))
        self.doc.Extension.SaveAs = Mock(side_effect=RuntimeError("COM"))
        def save(p,*args):
            Path(p).write_text("saved")
            return True
        self.doc.Extension.SaveAs2 = Mock(side_effect=save)
        result = self.sw.save_document(str(self.path))
        self.assertTrue(result["success"],result)
        self.assertEqual(result["data"]["method"],"Extension.SaveAs2")

    def test_save_all_methods_fail(self):
        self.doc.SaveAs = Mock(return_value=False)
        self.doc.Extension.SaveAs = Mock(return_value=False)
        self.doc.Extension.SaveAs2 = Mock(side_effect=RuntimeError("COM"))
        self.assertFalse(self.sw.save_document(str(self.path))["success"])

    def test_save_success_without_file_rejected(self):
        self.doc.SaveAs = Mock(return_value=True)
        self.assertFalse(self.sw.save_document(str(self.path))["success"])

    def test_save_stale_file_rejected(self):
        self.path.touch()
        self.doc.SaveAs = Mock(return_value=True)
        self.assertFalse(self.sw.save_document(str(self.path))["success"])

    def test_copy_repointed_document_rejected(self):
        self.doc.SaveAs = Mock()
        def save(p,*args):
            Path(p).touch()
            self.doc.GetPathName = lambda:p
            return True
        self.doc.Extension.SaveAs = Mock(side_effect=save)
        self.assertFalse(self.sw.save_document(str(self.path),copy=True)["success"])
        self.doc.SaveAs.assert_not_called()
        self.assertEqual(self.doc.Extension.SaveAs.call_args.args[2],3)

    def test_save_in_place_unsaved(self):
        self.doc.GetPathName = lambda:""
        self.assertFalse(self.sw.save_document()["success"])

    def test_save_typed_scalar(self):
        with patch.object(dm,"typed",return_value=NS(Save3=lambda *a:True)):
            self.assertTrue(self.sw.save_document()["success"])

    def test_save_typed_short_tuple(self):
        with patch.object(dm,"typed",return_value=NS(Save3=lambda *a:(True,))):
            result = self.sw.save_document()
        self.assertTrue(result["success"])
        self.assertEqual(result["data"]["warnings"],0)

    def test_save_dynamic_fallback(self):
        self.doc.Save3 = Mock(return_value=True)
        with patch.object(dm,"typed",return_value=NS(Save3=Mock(side_effect=RuntimeError("COM")))):
            result = self.sw.save_document()
        self.assertTrue(result["success"],result)
        self.assertEqual(result["data"]["method"],"Save3(dynamic)")

    def test_save_dynamic_exception(self):
        self.doc.Save3 = Mock(side_effect=RuntimeError("COM"))
        with patch.object(dm,"typed",return_value=None):
            self.assertFalse(self.sw.save_document()["success"])

    def test_close_save_failure_preserves_document(self):
        self.sw.save_document = Mock(return_value={"success":False,"message":"disk"})
        self.app.CloseDoc = Mock()
        self.assertFalse(self.sw.close_document(save=True)["success"])
        self.app.CloseDoc.assert_not_called()

    def test_close_still_open(self):
        self.app.ActiveDoc = self.doc
        self.app.CloseDoc = Mock()
        self.assertFalse(self.sw.close_document(discard_changes=True)["success"])

    def test_info_diagnostic_failures(self):
        self.doc.SketchManager = None
        self.doc.GetBodies2 = Mock(side_effect=RuntimeError("COM"))
        result = self.sw.get_document_info()
        self.assertTrue(result["success"])
        self.assertIsNone(result["data"]["has_active_sketch"])
        self.assertIsNone(result["data"]["solid_body_count"])

    def test_list_open_documents(self):
        second = NS(GetTitle=lambda:"Assembly",GetType=2,GetNext=lambda:None)
        self.doc.GetNext = lambda:second
        self.app.GetFirstDocument = lambda:self.doc
        result = self.sw.list_open_documents()
        self.assertTrue(result["success"])
        self.assertEqual([d["type"] for d in result["data"]["documents"]],["Part","Assembly"])

    def test_native_template_missing(self):
        self.sw._config = NS()
        self.app.GetUserPreferenceStringValue = lambda code:str(self.path)
        with patch.object(dm,"find_template",return_value=None),patch.object(dm,"resolve_solidworks_constant",return_value=1):
            self.assertEqual(self.sw._resolve_document_template("part"),(None,"not_configured"))

    def test_connection_success_continues_operation(self):
        self.connected.return_value = False
        self.sw.connect = Mock(return_value={"success":True})
        self.sw._resolve_document_template = lambda kind:(str(self.path),"mcp_config")
        self.app.NewDocument = Mock(return_value=self.doc)
        self.app.GetFirstDocument = lambda:None
        self.path.touch()
        self.app.OpenDoc6 = Mock(return_value=self.doc)
        for name,args in [("create_new_part",()),("create_new_assembly",()),("open_document",(str(self.path),)),("list_open_documents",())]:
            with self.subTest(name=name):
                result = getattr(self.sw,name)(*args)
                self.assertTrue(result["success"],result)
        self.assertEqual(self.sw.connect.call_count,4)

    def test_saveas2_returns_false(self):
        self.doc.SaveAs = Mock(return_value=False)
        self.doc.Extension.SaveAs = Mock(return_value=False)
        self.doc.Extension.SaveAs2 = Mock(return_value=False)
        self.assertFalse(self.sw.save_document(str(self.path))["success"])

    def test_save_outer_exception(self):
        self.sw.get_active_doc = Mock(side_effect=RuntimeError("COM"))
        self.assertFalse(self.sw.save_document()["success"])

    def test_close_no_active_document(self):
        self.sw.get_active_doc = lambda:(None,{"success":False,"error_code":int(dm.SwErrors.swNoActiveDocument)})
        self.app.CloseDoc = Mock()
        self.assertTrue(self.sw.close_document()["success"])
        self.app.CloseDoc.assert_not_called()

    def test_close_after_successful_save(self):
        self.sw.save_document = Mock(return_value={"success":True})
        self.app.CloseDoc = Mock()
        self.app.ActiveDoc = None
        self.assertTrue(self.sw.close_document(save=True)["success"])
        self.app.CloseDoc.assert_called_once_with("Part1.SLDPRT")

    def test_close_clean_document(self):
        self.doc.GetSaveFlag = lambda:False
        self.app.CloseDoc = Mock()
        self.app.ActiveDoc = None
        self.assertTrue(self.sw.close_document()["success"])
        self.app.CloseDoc.assert_called_once_with("Part1.SLDPRT")

    def test_close_readback_unavailable(self):
        self.app.CloseDoc = Mock()
        # Missing ActiveDoc raises AttributeError in the direct readback.
        result = self.sw.close_document(discard_changes=True)
        self.assertTrue(result["success"])

    def test_close_com_exception(self):
        self.app.CloseDoc = Mock(side_effect=RuntimeError("COM"))
        self.assertFalse(self.sw.close_document(discard_changes=True)["success"])

    def test_info_feature_count_exception_is_nonfatal(self):
        original = dm.com_get
        def read(obj,name,*args,**kwargs):
            if name == "GetFeatureCount":
                raise RuntimeError("COM")
            return original(obj,name,*args,**kwargs)
        with patch.object(dm,"com_get",side_effect=read):
            result = self.sw.get_document_info()
        self.assertTrue(result["success"])
        self.assertNotIn("feature_count",result["data"])

    def test_info_outer_exception(self):
        self.sw.get_active_doc = Mock(side_effect=RuntimeError("COM"))
        self.assertFalse(self.sw.get_document_info()["success"])

    def test_list_skips_unreadable_document(self):
        second = NS(GetTitle=lambda:"Assembly",GetType=2,GetNext=lambda:None)
        self.doc.GetNext = lambda:second
        self.app.GetFirstDocument = lambda:self.doc
        original = dm.com_get
        def read(obj,name,*args,**kwargs):
            if obj is self.doc and name == "GetTitle":
                raise RuntimeError("COM")
            return original(obj,name,*args,**kwargs)
        with patch.object(dm,"com_get",side_effect=read):
            result = self.sw.list_open_documents()
        self.assertTrue(result["success"])
        self.assertEqual(result["data"]["documents"],[{"title":"Assembly","type":"Assembly"}])

    def test_list_outer_exception(self):
        with patch.object(dm,"com_get",side_effect=RuntimeError("COM")):
            self.assertFalse(self.sw.list_open_documents()["success"])
