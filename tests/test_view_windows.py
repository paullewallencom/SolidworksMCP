import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from PIL import Image, ImageGrab
from solidworks_mcp.automation import view
from test_v6 import FakeSolidAutomation


class ViewWindowTests(unittest.TestCase):
    def setUp(self):
        self.sw=FakeSolidAutomation()
        self.sw._sw_app=NS(FrameLeft=-2000,FrameTop=100,FrameWidth=2000,FrameHeight=1600)
        self.rects={1:(-1000,50,0,850),2:(-1000,150,0,800),
                    3:(-1000,150,0,750),4:(-1000,150,-800,750),
                    5:(-100,150,0,750),6:(-1000,50,0,180)}
        self.titles={1:"SOLIDWORKS",2:"",3:"",4:"Tree Container Wnd",5:"Auto Hider",6:"swCmdMgr"}
        self.classes={2:"swMdiClient",3:"AfxGraphics"}
        self.gui=Mock()
        self.gui.GetWindowRect.side_effect=lambda h:self.rects[h]
        self.gui.GetWindowText.side_effect=lambda h:self.titles.get(h,"")
        self.gui.GetClassName.side_effect=lambda h:self.classes.get(h,"Other")
        self.gui.IsWindowVisible.return_value=True
        self.gui.EnumChildWindows.side_effect=lambda h,cb,arg:[cb(c,arg) for c in range(2,7)]
        self.gui.EnumWindows.side_effect=lambda cb,arg:[cb(h,arg) for h in self.rects]
        self.proc=Mock()
        self.proc.GetWindowThreadProcessId.side_effect=lambda h:(0,h)
        p=patch.dict("sys.modules",{"win32gui":self.gui,"win32process":self.proc})
        p.start()
        self.addCleanup(p.stop)

    def test_frame_discovery(self):
        with patch.object(view,"_exe_name_for_pid",return_value="sldworks.exe"):
            self.assertEqual(self.sw._find_sw_frame_window(),1)

    def test_frame_wrong_process(self):
        with patch.object(view,"_exe_name_for_pid",return_value="other.exe"):
            self.assertIsNone(self.sw._find_sw_frame_window())

    def test_frame_hidden(self):
        self.gui.IsWindowVisible.return_value=False
        self.assertIsNone(self.sw._find_sw_frame_window())

    def test_frame_empty(self):
        self.rects[1]=(0,0,0,0)
        with patch.object(view,"_exe_name_for_pid",return_value="sldworks.exe"):
            self.assertIsNone(self.sw._find_sw_frame_window())

    def test_frame_enumeration_failure(self):
        self.gui.EnumWindows.side_effect=RuntimeError("failed")
        self.assertIsNone(self.sw._find_sw_frame_window())

    def test_dpi_and_panel_crop(self):
        self.assertEqual(self.sw._sw_viewport_screen_rect(1),[-1600,360,-200,1500])

    def test_invalid_scale_fallback(self):
        self.sw._sw_app.FrameWidth=10000
        self.assertEqual(self.sw._sw_viewport_screen_rect(1),[-800,180,-100,750])

    def test_missing_mdi(self):
        self.classes[2]="Other"
        self.assertIsNone(self.sw._sw_viewport_screen_rect(1))

    def test_invalid_frame(self):
        self.rects[1]=(0,0,0,0)
        self.assertIsNone(self.sw._sw_viewport_screen_rect(1))

    def test_tiny_viewport(self):
        self.rects[2]=(-1000,150,-950,200)
        self.assertIsNone(self.sw._sw_viewport_screen_rect(1))

    def test_viewport_clipped_to_frame(self):
        self.rects[2]=(-1200,0,200,1000)
        self.classes[3]="Other"
        self.titles.update({4:"",5:"",6:""})
        self.assertEqual(self.sw._sw_viewport_screen_rect(1),[-2000,100,0,1700])

    def test_viewport_capture_missing_window(self):
        with patch.object(self.sw,"_find_sw_frame_window",return_value=None):
            self.assertFalse(self.sw._capture_sw_viewport("unused.png",True,None,None)["success"])

    def test_viewport_capture_missing_rect(self):
        with patch.object(self.sw,"_find_sw_frame_window",return_value=1), patch.object(self.sw,"_sw_viewport_screen_rect",return_value=None):
            self.assertFalse(self.sw._capture_sw_viewport("unused.png",True,None,None)["success"])

    def test_viewport_capture_png(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(self.sw,"_find_sw_frame_window",return_value=1), patch.object(self.sw,"_sw_viewport_screen_rect",return_value=[0,0,400,300]), patch.object(self.sw,"_bring_sw_to_front"), patch.object(self.sw,"_check_frame_readability",return_value={"frame_unreadable":False}), patch.object(ImageGrab,"grab",return_value=Image.new("RGBA",(400,300))) as grab:
            path=Path(tmp)/"nested"/"capture.png"
            result=self.sw._capture_sw_viewport(str(path),True,200,200)
            self.assertTrue(result["success"],result)
            grab.assert_called_once_with(bbox=(0,0,400,300),all_screens=True)
            with Image.open(path) as image:
                self.assertEqual(image.size,(200,150))
                self.assertEqual(image.mode,"RGB")

    def test_full_window_jpeg(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(self.sw,"_find_sw_frame_window",return_value=1), patch.object(self.sw,"_bring_sw_to_front"), patch.object(ImageGrab,"grab",return_value=Image.new("RGB",(400,300))) as grab:
            path=Path(tmp)/"capture.jpg"
            result=self.sw._capture_sw_window(str(path),False,None,None)
            self.assertTrue(result["success"],result)
            grab.assert_called_once_with(bbox=(-2000,100,0,1700),all_screens=True)
            with Image.open(path) as image:
                self.assertEqual(image.format,"JPEG")
                self.assertEqual(image.size,(400,300))

    def test_full_window_invalid_dimensions(self):
        self.sw._sw_app.FrameWidth=0
        self.assertFalse(self.sw._capture_sw_window("unused.png",True,None,None)["success"])

    def test_full_window_capture_failure(self):
        with patch.object(self.sw,"_find_sw_frame_window",return_value=1), patch.object(self.sw,"_bring_sw_to_front"), patch.object(ImageGrab,"grab",side_effect=RuntimeError("capture failed")):
            self.assertFalse(self.sw._capture_sw_window("unused.png",True,None,None)["success"])
