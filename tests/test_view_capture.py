import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from solidworks_mcp.automation import view
from test_v6 import FakeSolidAutomation


class ViewCaptureTests(unittest.TestCase):
    def setUp(self):
        self.sw=FakeSolidAutomation()
        self.doc=self.sw.doc
        self.doc.GraphicsRedraw2=Mock()
        self.doc.ViewZoomtofit2=Mock()
        self.capture=Mock(return_value={"success":True,"message":"captured","data":{}})
        self.sw._capture_model_image=self.capture
        self.sw.set_view_orientation=Mock(return_value={"success":True})
        self.sw._capture_sw_window=Mock(return_value={"success":True})
        self.sw._find_feature=Mock(return_value=NS(Name="Front Plane"))
        self.sw.resolve_plane_name=Mock(return_value="Front Plane")
        self.manager=Mock()
        self.manager.CreateSectionViewData.return_value=NS()
        self.manager.CreateSectionView.return_value=True
        self.manager.GetSectionViewData.return_value=None
        p=patch.object(view,"typed",return_value=self.manager)
        p.start()
        self.addCleanup(p.stop)

    def test_screenshot_default(self):
        self.assertTrue(self.sw.take_screenshot("test.png")["success"])
        self.doc.ViewZoomtofit2.assert_called_once()
        self.capture.assert_called_once()

    def test_screenshot_orientation_failure(self):
        self.sw.set_view_orientation.return_value={"success":False,"message":"camera failed"}
        self.assertFalse(self.sw.take_screenshot("test.png",orientation="front")["success"])
        self.capture.assert_not_called()

    def test_screenshot_full_window(self):
        self.assertTrue(self.sw.take_screenshot("test.png",full_window=True)["success"])
        self.sw._capture_sw_window.assert_called_once()
        self.capture.assert_not_called()

    def test_screenshot_zoom_failure(self):
        self.sw._collect_zoom_bbox_m=Mock(return_value=(None,"missing"))
        self.assertFalse(self.sw.take_screenshot("test.png",zoom_to_bodies=["missing"])["success"])
        self.capture.assert_not_called()

    def test_screenshot_zoom_success(self):
        self.sw._collect_zoom_bbox_m=Mock(return_value=(([0,0,0],[1,1,1]),None))
        self.sw._apply_zoom_bbox_m=Mock()
        self.assertTrue(self.sw.take_screenshot("test.png",zoom_to_bodies=["Rail"],orientation="front")["success"])
        self.sw._apply_zoom_bbox_m.assert_called_once_with(self.doc,[0,0,0],[1,1,1])
        self.assertFalse(self.sw.set_view_orientation.call_args.kwargs["zoom_to_fit"])

    def test_section_success(self):
        result=self.sw.section_screenshot("test.png",offset=10,flip=True,unit="mm")
        self.assertTrue(result["success"],result)
        data=self.manager.CreateSectionViewData.return_value
        self.assertAlmostEqual(data.FirstOffset,.01)
        self.assertTrue(data.FirstReverseDirection)
        self.assertTrue(result["data"]["section_cleanup"]["verified_off"])

    def test_section_keep(self):
        result=self.sw.section_screenshot("test.png",keep_section=True)
        self.assertTrue(result["success"],result)
        self.manager.RemoveSectionView.assert_not_called()

    def test_section_missing_plane(self):
        self.sw._find_feature.return_value=None
        self.assertFalse(self.sw.section_screenshot("test.png")["success"])
        self.manager.CreateSectionView.assert_not_called()

    def test_section_orientation_failure(self):
        self.sw.set_view_orientation.return_value={"success":False}
        self.assertFalse(self.sw.section_screenshot("test.png",orientation="front")["success"])
        self.manager.CreateSectionView.assert_not_called()

    def test_section_api_failure(self):
        self.manager.CreateSectionView.side_effect=RuntimeError("COM failure")
        result=self.sw.section_screenshot("test.png")
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["api_error"],"COM failure")

    def test_section_cleanup_failure(self):
        self.manager.GetSectionViewData.return_value=NS()
        result=self.sw.section_screenshot("test.png")
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["section_cleanup"]["attempts"],3)

    def test_section_capture_exception_still_cleans_up(self):
        self.capture.side_effect=RuntimeError("capture failed")
        self.assertFalse(self.sw.section_screenshot("test.png")["success"])
        self.manager.RemoveSectionView.assert_called_once()

    def test_cleanup_retry(self):
        self.manager.GetSectionViewData.side_effect=[RuntimeError("busy"),NS(),None]
        result=self.sw._remove_section_view_verified(self.manager,self.doc)
        self.assertTrue(result["verified_off"])
        self.assertEqual(result["attempts"],3)

    def test_cleanup_ignores_false_return(self):
        self.manager.RemoveSectionView.return_value=False
        result=self.sw._remove_section_view_verified(self.manager,self.doc)
        self.assertTrue(result["verified_off"])
        self.assertEqual(result["attempts"],1)
