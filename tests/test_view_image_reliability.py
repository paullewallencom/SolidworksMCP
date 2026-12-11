import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from PIL import Image, ImageDraw
from solidworks_mcp.automation import view
from test_v6 import FakeSolidAutomation


class ImageReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.sw=FakeSolidAutomation()
        self.doc=self.sw.doc
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"capture.png"
        self.doc.SaveAs3=Mock(side_effect=self.write_model)
        self.doc.SaveBMP=Mock(return_value=False)

    def write_model(self,path,*args):
        image=Image.new("RGB",(400,300),"white")
        ImageDraw.Draw(image).rectangle((80,60,320,240),fill="gray",outline="black",width=4)
        image.save(path)
        return True

    def capture(self,compress=False,width=None,height=None):
        return self.sw._capture_model_image(self.doc,str(self.path),compress,width,height)

    def test_native_export(self):
        result=self.capture()
        self.assertTrue(result["success"],result)
        self.assertEqual(result["data"]["capture_method"],"save_as3")
        self.assertFalse(result["data"]["frame_unreadable"])

    def test_false_native_return_with_image(self):
        def export(path,*args):
            self.write_model(path)
            return False
        self.doc.SaveAs3.side_effect=export
        self.assertTrue(self.capture()["success"])
        self.doc.SaveBMP.assert_not_called()

    def test_true_native_return_without_image(self):
        self.doc.SaveAs3.side_effect=None
        self.doc.SaveAs3.return_value=True
        self.assertFalse(self.capture()["success"])
        self.doc.SaveBMP.assert_called_once()

    def test_empty_native_export(self):
        def export(path,*args):
            Path(path).touch()
            return True
        self.doc.SaveAs3.side_effect=export
        self.assertFalse(self.capture()["success"])

    def test_stale_file_cannot_be_removed(self):
        self.path.write_bytes(b"old")
        with patch.object(view.os,"remove",side_effect=PermissionError("locked")):
            result=self.capture()
        self.assertFalse(result["success"])
        self.doc.SaveAs3.assert_not_called()
        self.assertEqual(self.path.read_bytes(),b"old")

    def test_stale_file_replaced(self):
        self.path.write_bytes(b"old")
        self.assertTrue(self.capture()["success"])
        self.assertNotEqual(self.path.read_bytes(),b"old")

    def test_non_image_path(self):
        self.path=self.path.with_suffix(".sldprt")
        self.path.write_bytes(b"model")
        self.assertFalse(self.capture()["success"])
        self.assertEqual(self.path.read_bytes(),b"model")
        self.doc.SaveAs3.assert_not_called()

    def test_bmp_fallback(self):
        self.doc.SaveAs3.side_effect=RuntimeError("native failed")
        self.doc.SaveBMP.side_effect=self.write_model
        result=self.capture()
        self.assertTrue(result["success"],result)
        self.assertEqual(result["data"]["capture_method"],"save_bmp")

    def test_bmp_exception(self):
        self.doc.SaveAs3.side_effect=RuntimeError("native failed")
        self.doc.SaveBMP.side_effect=RuntimeError("bmp failed")
        self.assertFalse(self.capture()["success"])

    def test_compression(self):
        result=self.capture(True,200,200)
        self.assertTrue(result["data"]["compressed"])
        with Image.open(self.path) as image:
            self.assertEqual(image.size,(200,150))

    def test_jpeg_compression(self):
        self.path=self.path.with_suffix(".jpg")
        result=self.capture(True,200,200)
        self.assertTrue(result["data"]["compressed"])
        with Image.open(self.path) as image:
            self.assertEqual(image.format,"JPEG")

    def test_blank_readability(self):
        Image.new("RGB",(400,300),"black").save(self.path)
        info=self.sw._check_frame_readability(str(self.path))
        self.assertTrue(info["frame_unreadable"])
        self.assertEqual(info["readability_reason"],"dominant_tones")

    def test_gradient_readability(self):
        image=Image.new("L",(256,256))
        image.putdata([y for y in range(256) for x in range(256)])
        image.save(self.path)
        info=self.sw._check_frame_readability(str(self.path))
        self.assertTrue(info["frame_unreadable"])
        self.assertEqual(info["readability_reason"],"no_central_model_edges")

    def test_corrupt_image_readability(self):
        self.path.write_bytes(b"not an image")
        self.assertIsNone(self.sw._check_frame_readability(str(self.path)))

    def blank_export(self,path,*args):
        Image.new("RGB",(400,300),"white").save(path)
        return True

    def test_readable_viewport_fallback(self):
        self.doc.SaveAs3.side_effect=self.blank_export
        def fallback(path,*args):
            self.write_model(path)
            return {"success":True,"data":{"capture_method":"screen_viewport_fallback","frame_unreadable":False}}
        with patch.object(self.sw,"_capture_sw_viewport",side_effect=fallback):
            result=self.capture()
        self.assertTrue(result["success"],result)
        self.assertEqual(result["data"]["capture_method"],"screen_viewport_fallback")
        self.assertFalse(self.sw._check_frame_readability(str(self.path))["frame_unreadable"])
        self.assertEqual(list(self.path.parent.iterdir()),[self.path])

    def test_unreadable_fallback_preserves_primary(self):
        self.doc.SaveAs3.side_effect=self.blank_export
        def fallback(path,*args):
            self.write_model(path)
            return {"success":True,"data":{"frame_unreadable":True}}
        with patch.object(self.sw,"_capture_sw_viewport",side_effect=fallback):
            result=self.capture()
        self.assertTrue(result["data"]["frame_unreadable"])
        self.assertEqual(result["data"]["capture_method"],"save_as3")
        self.assertEqual(list(self.path.parent.iterdir()),[self.path])

    def test_fallback_failure_warns(self):
        self.doc.SaveAs3.side_effect=self.blank_export
        with patch.object(self.sw,"_capture_sw_viewport",return_value={"success":False,"message":"no window"}):
            result=self.capture()
        self.assertTrue(result["data"]["frame_unreadable"])
        self.assertEqual(result["data"]["viewport_fallback_error"],"no window")
        self.assertIn("UNREADABLE",result["message"])

    def test_empty_fallback_rejected(self):
        self.doc.SaveAs3.side_effect=self.blank_export
        with patch.object(self.sw,"_capture_sw_viewport",return_value={"success":True,"data":{"frame_unreadable":False}}):
            result=self.capture()
        self.assertTrue(result["data"]["frame_unreadable"])
        self.assertEqual(list(self.path.parent.iterdir()),[self.path])

    def test_unverified_fallback_rejected(self):
        self.doc.SaveAs3.side_effect=self.blank_export
        def fallback(path,*args):
            self.write_model(path)
            return {"success":True,"data":{}}
        with patch.object(self.sw,"_capture_sw_viewport",side_effect=fallback):
            result=self.capture()
        self.assertTrue(result["data"]["frame_unreadable"])
        self.assertEqual(result["data"]["capture_method"],"save_as3")
