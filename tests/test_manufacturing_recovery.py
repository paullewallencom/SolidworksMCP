import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from pathlib import Path
from tempfile import TemporaryDirectory
from solidworks_mcp.automation import manufacturing as mf
from test_v6 import FakeSolidAutomation


class ManufacturingRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.sw=FakeSolidAutomation()
        self.doc=self.sw.doc
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.source=self.root/"Part.SLDPRT"
        self.source.touch()
        self.sw._get_doc_path=Mock(return_value=str(self.source))
        self.sw._get_doc_title=Mock(return_value=self.source.name)
        self.sw._sw_app=NS(GetDocuments=lambda:[],ActivateDoc3=Mock(),CloseDoc=Mock())
        for name in ("out_i4","array_string"):
            p=patch.object(mf,name,return_value=None)
            p.start()
            self.addCleanup(p.stop)

    def test_open_documents_filters_null_and_unsaved(self):
        other=object()
        self.sw._sw_app.GetDocuments=lambda:[None,self.doc,other]
        self.sw._get_doc_path.side_effect=[str(self.source),""]
        self.assertEqual(self.sw._open_documents(),{mf.os.path.normcase(str(self.source)):self.doc})

    def test_open_documents_exception(self):
        self.sw._sw_app.GetDocuments=lambda:[self.doc]
        self.sw._get_doc_path.side_effect=RuntimeError("path")
        self.assertEqual(self.sw._open_documents(),{})

    def test_activate_missing_file(self):
        doc,opened,error=self.sw._activate_document(str(self.root/"missing.sldprt"))
        self.assertIsNone(doc)
        self.assertFalse(opened)
        self.assertIn("File not found",error)

    def test_activate_existing_exception(self):
        self.sw._sw_app.GetDocuments=lambda:[self.doc]
        self.sw._sw_app.ActivateDoc3.side_effect=RuntimeError("activate")
        self.assertEqual(self.sw._activate_document(str(self.source)),(self.doc,False,None))

    def test_activate_existing_readback_failure(self):
        self.sw._sw_app.GetDocuments=lambda:[self.doc]
        self.sw.get_active_doc=lambda:(None,{"message":"no active"})
        self.assertEqual(self.sw._activate_document(str(self.source)),(None,False,"no active"))

    def test_open_rejected(self):
        self.sw.open_document=Mock(return_value={"success":False,"message":"open failed"})
        self.assertEqual(self.sw._activate_document(str(self.source)),(None,False,"open failed"))

    def test_open_readback_failure(self):
        self.sw.open_document=Mock(return_value={"success":True})
        self.sw.get_active_doc=lambda:(None,{"message":"no active"})
        self.assertEqual(self.sw._activate_document(str(self.source)),(None,False,"no active"))

    def test_open_success(self):
        self.sw.open_document=Mock(return_value={"success":True})
        self.assertEqual(self.sw._activate_document(str(self.source)),(self.doc,True,None))

    def test_close_exception(self):
        self.sw._sw_app.CloseDoc.side_effect=RuntimeError("close")
        self.sw._close_document_by_path(str(self.source))
        self.sw._sw_app.CloseDoc.assert_called_once_with(self.source.name)

    def test_assembly_filters_components(self):
        self.doc.GetType=lambda:2
        part=str(self.root/"Child.SLDPRT")
        infos=[{"suppressed":True,"path":part},{"path":""},{"path":"sub.sldasm"},{"path":part,"name":"Child"},{"path":part}]
        self.sw._iter_components=Mock(return_value=infos)
        self.sw._component_info=lambda c:c
        self.assertEqual(self.sw._package_targets(self.doc,False),[{"path":part,"kind":"part","component":"Child"}])

    def test_unique_stem_multiple_collisions(self):
        self.assertEqual(self.sw._unique_stem("Part",{"part","part_2"}),"Part_3")

    def test_sibling_missing_directory_and_path(self):
        self.assertIsNone(self.sw._sibling_drawing(""))
        self.assertIsNone(self.sw._sibling_drawing(str(self.root/"missing"/"part.sldprt")))

    def test_sibling_case_insensitive(self):
        drawing=self.root/"PART.SLDDRW"
        drawing.touch()
        self.assertEqual(self.sw._sibling_drawing(str(self.source)),str(drawing))

    def test_pdf_sheet_selection_exception(self):
        self.sw._sw_app.GetExportFileData=Mock(side_effect=RuntimeError("data"))
        self.sw.export_file=Mock(return_value={"success":False})
        self.assertFalse(self.sw._export_pdf(self.doc,str(self.root/"x.pdf"),["Sheet1"]))

    def test_pdf_save_exception_fallback(self):
        self.sw._sw_app.GetExportFileData=lambda t:NS(SetSheets=Mock())
        self.doc.Extension.SaveAs=Mock(side_effect=RuntimeError("save"))
        self.sw.export_file=Mock(return_value={"success":True})
        self.assertTrue(self.sw._export_pdf(self.doc,str(self.root/"x.pdf"),["Sheet1"]))
        self.sw.export_file.assert_called_once()

    def test_pdf_selected_sheet_written(self):
        self.sw._sw_app.GetExportFileData=lambda t:NS(SetSheets=Mock())
        self.doc.Extension.SaveAs=lambda path,*args:Path(path).write_bytes(b"PDF")
        self.sw.export_file=Mock()
        self.assertTrue(self.sw._export_pdf(self.doc,str(self.root/"x.pdf"),["Sheet1"]))
        self.sw.export_file.assert_not_called()

    def test_safe_empty_stem(self):
        self.assertEqual(self.sw._safe_stem(" . "),"sheet")

    def test_part_properties_rejected(self):
        self.sw.get_material=Mock(return_value={"success":False})
        self.sw.get_mass_properties=Mock(return_value={"success":False})
        self.assertEqual(self.sw._part_properties(),{})

    def test_part_properties_exceptions(self):
        self.sw.get_material=Mock(side_effect=RuntimeError("material"))
        self.sw.get_mass_properties=Mock(side_effect=RuntimeError("mass"))
        self.assertEqual(self.sw._part_properties(),{})

    def package_setup(self):
        self.sw._activate_document=Mock(return_value=(self.doc,False,None))
        self.sw._part_properties=Mock(return_value={})
        self.sw._is_sheet_metal=Mock(return_value=False)
        self.sw._sibling_drawing=Mock(return_value=None)
        self.sw.export_file=Mock(return_value={"success":False})
        self.sw._close_document_by_path=Mock()

    def test_package_disconnected(self):
        error={"success":False}
        self.sw.get_active_doc=lambda:(None,error)
        self.assertIs(self.sw.export_manufacturing_package(str(self.root)),error)

    def test_package_unsaved(self):
        self.sw._get_doc_path.return_value=""
        self.assertFalse(self.sw.export_manufacturing_package(str(self.root))["success"])

    def test_package_unknown_format(self):
        self.package_setup()
        self.assertFalse(self.sw.export_manufacturing_package(str(self.root),formats=["bad"])["success"])

    def test_package_no_targets(self):
        self.package_setup()
        self.sw._package_targets=Mock(return_value=[])
        self.assertFalse(self.sw.export_manufacturing_package(str(self.root))["success"])

    def test_package_activation_failure(self):
        self.package_setup()
        self.sw._activate_document.return_value=(None,False,"activation failed")
        result=self.sw.export_manufacturing_package(str(self.root))
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["items"][0]["error"],"activation failed")

    def test_package_existing_step(self):
        self.package_setup()
        (self.root/"Part.step").write_bytes(b"old")
        result=self.sw.export_manufacturing_package(str(self.root),formats=["step"])
        self.assertFalse(result["success"])
        self.sw.export_file.assert_not_called()
        self.assertIn("overwrite",result["data"]["warnings"][0])

    def test_package_flat_failure_and_missing_file(self):
        self.package_setup()
        self.sw._is_sheet_metal.return_value=True
        self.sw.export_flat_pattern=Mock(return_value={"success":False,"message":"flat failed"})
        result=self.sw.export_manufacturing_package(str(self.root),formats=["dxf"])
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["files_missing"],1)
        self.assertEqual(len(result["data"]["warnings"]),2)

    def test_package_drawing_activation_failure(self):
        self.package_setup()
        drawing=str(self.root/"Part.SLDDRW")
        self.sw._sibling_drawing.return_value=drawing
        self.sw._activate_document.side_effect=[(self.doc,False,None),(None,False,"drawing failed"),(self.doc,False,None)]
        result=self.sw.export_manufacturing_package(str(self.root),formats=["pdf"])
        self.assertFalse(result["success"])
        self.assertIn("drawing failed",result["data"]["warnings"][0])

    def test_package_closes_opened_drawing(self):
        self.package_setup()
        drawing=str(self.root/"Part.SLDDRW")
        self.sw._sibling_drawing.return_value=drawing
        self.sw._activate_document.side_effect=[(self.doc,False,None),(self.doc,True,None),(self.doc,False,None)]
        self.sw._export_drawing=Mock(return_value=[])
        self.sw.export_manufacturing_package(str(self.root),formats=["pdf"])
        self.sw._close_document_by_path.assert_called_once_with(drawing)

    def test_package_drawing_without_pdf(self):
        self.package_setup()
        self.doc.GetType=lambda:3
        self.sw._export_drawing=Mock()
        self.assertFalse(self.sw.export_manufacturing_package(str(self.root),formats=["step"])["success"])
        self.sw._export_drawing.assert_not_called()

    def test_package_outer_exception_and_restore_failure(self):
        self.package_setup()
        self.sw._package_targets=Mock(side_effect=RuntimeError("targets"))
        self.sw._activate_document.side_effect=RuntimeError("restore")
        self.assertFalse(self.sw.export_manufacturing_package(str(self.root))["success"])
        self.sw._activate_document.assert_called_once_with(str(self.source))


    def test_package_explicit_empty_formats(self):
        self.package_setup()
        result=self.sw.export_manufacturing_package(str(self.root),formats=[])
        self.assertFalse(result["success"])
        self.assertIn("formats must not be empty",result["message"])
        self.sw.export_file.assert_not_called()

    def test_package_preserves_already_open_drawing(self):
        self.package_setup()
        drawing=str(self.root/"Part.SLDDRW")
        self.sw._sibling_drawing.return_value=drawing
        self.sw._activate_document.return_value=(self.doc,False,None)
        self.sw._export_drawing=Mock(return_value=[])
        result=self.sw.export_manufacturing_package(str(self.root),formats=["pdf"])
        self.assertEqual(result["data"]["items"][0]["drawing"],drawing)
        self.sw._export_drawing.assert_called_once()
        self.sw._close_document_by_path.assert_not_called()
