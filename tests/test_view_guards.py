"""View failure paths and bounded geometry regression tests."""
import unittest
import tempfile
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from solidworks_mcp.automation import view as vw
from test_v6 import FakeSolidAutomation


class ViewGuardTests(unittest.TestCase):
    def setUp(self):
        self.sw = FakeSolidAutomation()
        self.doc = self.sw.doc
        self.points = [(0,0,0),(1,1,1)]
        self.identity = [1,0,0,0,1,0,0,0,1,0,0,0,1,0,0,0]

    def test_invalid_orientation_basis(self):
        for data in ([],[float("nan")]+self.identity[1:],[-1]+self.identity[1:]):
            with self.subTest(data=data),self.assertRaises(ValueError):
                self.sw._orientation_basis(data)

    def test_no_active_view(self):
        with self.assertRaisesRegex(RuntimeError,"No active model view"):
            self.sw._active_view_state(NS())

    def test_no_active_sketch(self):
        with self.assertRaisesRegex(RuntimeError,"No active sketch"):
            self.sw._active_sketch_basis(NS())

    def test_assign_missing_view(self):
        with self.assertRaisesRegex(RuntimeError,"No active model view"):
            self.sw._assign_view_basis(NS(),{})

    def test_assign_missing_math_utility(self):
        self.sw._sw_app = NS()
        with self.assertRaisesRegex(RuntimeError,"Typed IMathUtility"):
            self.sw._assign_view_basis(NS(ActiveView=NS()),{})

    def test_assign_transform_missing(self):
        self.sw._sw_app = NS(GetMathUtility=lambda:NS())
        target = self.sw._orientation_basis(self.identity)
        with patch.object(vw,"typed",return_value=NS(CreateTransform=lambda a:None)),patch.object(vw.win32com.client,"VARIANT",return_value=None):
            with self.assertRaisesRegex(RuntimeError,"returned nothing"):
                self.sw._assign_view_basis(NS(ActiveView=NS()),target)

    def test_redraw_failures(self):
        doc = NS(GraphicsRedraw2=Mock(side_effect=RuntimeError("COM")),ActiveView=NS())
        with patch.object(vw,"com_get",side_effect=RuntimeError("COM")):
            self.sw._redraw_view(doc)
        doc.GraphicsRedraw2.assert_called_once()

    def test_sketch_missing_inverse(self):
        doc = NS(SketchManager=NS(ActiveSketch=NS(ModelToSketchTransform=NS())))
        self.assertEqual(self.sw._active_sketch_model_points(doc),[])

    def test_sketch_bad_points_and_segments(self):
        sketch = NS(ModelToSketchTransform=NS(Inverse=NS(ArrayData=self.identity)),
                    GetSketchPoints2=lambda:[NS(X="bad"),NS(X=1,Y=2,Z=3)],
                    GetSketchSegments=lambda:[NS(),NS(GetCenterPoint2=lambda:NS(X="bad"),GetRadius=lambda:2),NS(GetCenterPoint2=lambda:NS(),GetRadius=lambda:0)])
        doc = NS(SketchManager=NS(ActiveSketch=sketch))
        self.assertEqual(self.sw._active_sketch_model_points(doc),[(1,2,3)])
        with patch.object(vw,"transform_point",side_effect=RuntimeError("COM")):
            self.assertEqual(self.sw._active_sketch_model_points(doc),[])

    def test_visible_bodies_ignore_invalid_and_hidden(self):
        doc = NS(GetBodies2=lambda *a:[NS(Visible=False),NS(Visible=True,GetBodyBox=lambda:[0,0,"bad",1,1,1]),NS(Visible=True,GetBodyBox=lambda:[0,0,0,1,1,1])])
        self.assertEqual(len(self.sw._visible_body_model_points(doc)),8)
        with patch.object(vw,"com_get",side_effect=RuntimeError("COM")):
            self.assertEqual(self.sw._visible_body_model_points(doc),[])

    def test_fit_missing_frame(self):
        with self.assertRaisesRegex(RuntimeError,"frame size unavailable"):
            self.sw._fit_measurement(NS(),self.points)

    def test_minimized_frame_state_invalid(self):
        self.sw._sw_app = NS(FrameState="bad")
        self.assertFalse(self.sw._solidworks_window_minimized())

    def test_minimized_fit_failure(self):
        self.sw._fit_target_points = lambda d:(self.points,"active_sketch")
        self.sw._solidworks_window_minimized = lambda:True
        self.sw._zoom_to_points = Mock(side_effect=RuntimeError("COM"))
        result = self.sw._fit_active_working_geometry(self.doc)
        self.assertFalse(result["verified"])
        self.assertFalse(result["verification_applicable"])

    def test_empty_fit_failure(self):
        self.sw._fit_target_points = lambda d:([],"empty_geometry")
        result = self.sw._fit_active_working_geometry(NS(ViewZoomtofit2=Mock(side_effect=RuntimeError("COM"))))
        self.assertFalse(result["verified"])
        self.assertIn("empty_geometry_fit_failed",result["reason"])

    def test_initial_fit_measurement_failure(self):
        self.sw._fit_target_points = lambda d:(self.points,"active_sketch")
        self.sw._solidworks_window_minimized = lambda:False
        self.sw._fit_measurement = Mock(side_effect=RuntimeError("pixels"))
        result = self.sw._fit_active_working_geometry(self.doc)
        self.assertFalse(result["verified"])
        self.assertEqual(result["reason"],"pixels")

    def test_fit_final_scale_correction(self):
        self.sw._fit_target_points = lambda d:(self.points,"active_sketch")
        self.sw._solidworks_window_minimized = lambda:False
        self.sw._sw_app = NS(RunCommand=lambda *a:True)
        self.sw._zoom_to_points = Mock()
        self.sw._redraw_view = Mock()
        failed = {"verified":False,"dominant_fill_ratio":0.2}
        self.sw._fit_measurement = Mock(side_effect=[failed]*7+[{"verified":True}])
        doc = NS(ActiveView=NS(Scale2=1),ViewZoomtofit2=Mock())
        result = self.sw._fit_active_working_geometry(doc)
        self.assertTrue(result["verified"])
        self.assertIn("Scale2(correction)",result["methods"])

    def test_fit_all_operations_fail(self):
        self.sw._fit_target_points = lambda d:(self.points,"active_sketch")
        self.sw._solidworks_window_minimized = lambda:False
        self.sw._zoom_to_points = Mock(side_effect=RuntimeError("zoom"))
        self.sw._sw_app = NS(RunCommand=lambda *a:False)
        self.sw._fit_measurement = Mock(return_value={"verified":False,"dominant_fill_ratio":0})
        result = self.sw._fit_active_working_geometry(NS(ViewZoomtofit2=Mock(side_effect=RuntimeError("fit"))))
        self.assertFalse(result["verified"])
        self.assertEqual(len(result["attempts"]),3)

    def test_named_view_failure(self):
        doc = NS(ShowNamedView2=Mock(side_effect=RuntimeError("COM")))
        self.assertFalse(self.sw._apply_named_view(doc,"front"))

    def test_invalid_custom_vectors(self):
        for direction,up in [([1,2],None),([1,2,float("inf")],None),([1,0,0],[1]),([1,0,0],[0,float("nan"),1])]:
            self.assertFalse(self.sw.set_view_orientation(view_direction=direction,up_direction=up)["success"])

    def test_custom_view_missing_dependencies(self):
        for doc,app in [(NS(),NS()),(NS(ActiveView=NS()),NS())]:
            self.sw.doc = doc
            self.sw._sw_app = app
            self.assertFalse(self.sw.set_view_orientation(view_direction=[0,0,-1])["success"])

    def test_custom_view_missing_typed_utility_or_transform(self):
        self.sw.doc = NS(ActiveView=NS())
        self.sw._sw_app = NS(GetMathUtility=lambda:NS())
        for utility in (None,NS(CreateTransform=lambda a:None)):
            with patch.object(vw,"typed",return_value=utility),patch.object(vw.win32com.client,"VARIANT",return_value=None):
                self.assertFalse(self.sw.set_view_orientation(view_direction=[0,0,-1])["success"])

    def test_disconnected_view_operations(self):
        error = {"success":False}
        self.sw.get_active_doc = lambda:(None,error)
        for name,args in [("set_view_orientation",()),("orient_normal_to_active_sketch",()),("zoom_to",()),("take_screenshot",("unused.png",)),("section_screenshot",("unused.png",))]:
            self.assertIs(getattr(self.sw,name)(*args),error)

    def test_invalid_normal_tolerance(self):
        for value in (0,6):
            self.assertFalse(self.sw.orient_normal_to_active_sketch(angular_tolerance_deg=value)["success"])

    def test_zoom_invalid_bbox(self):
        self.assertFalse(self.sw.zoom_to(bbox={"min":[0],"max":[1]})["success"])

    def test_zoom_body_without_box(self):
        self.sw._find_body = lambda d,n:NS()
        self.assertFalse(self.sw.zoom_to(bodies=["Body"])["success"])

    def test_zoom_feature_without_faces(self):
        self.sw._find_feature = lambda d,n:NS()
        self.sw._feature_bbox_m = lambda f:None
        self.assertFalse(self.sw.zoom_to(feature="Feature")["success"])

    def test_zoom_redraw_failure(self):
        doc = NS(ViewZoomTo2=Mock(),GraphicsRedraw2=Mock(side_effect=RuntimeError("COM")))
        lo,hi = self.sw._apply_zoom_bbox_m(doc,[0,0,0],[1,1,1])
        self.assertEqual(lo,[-0.15]*3)
        self.assertEqual(hi,[1.15]*3)

    def test_screenshot_orientation_failure(self):
        error = {"success":False}
        self.sw.set_view_orientation = Mock(return_value=error)
        self.assertIs(self.sw.take_screenshot("unused.png",orientation="front"),error)

    def test_screenshot_zoom_failure(self):
        self.sw._collect_zoom_bbox_m = lambda *a:(None,"missing")
        self.assertFalse(self.sw.take_screenshot("unused.png",zoom_to_bodies=["missing"])["success"])

    def test_section_cleanup_readback_failure(self):
        mgr = NS(RemoveSectionView=Mock(side_effect=RuntimeError("remove")),GetSectionViewData=Mock(side_effect=RuntimeError("readback")))
        doc = NS(GraphicsRedraw2=Mock(side_effect=RuntimeError("redraw")))
        with patch.object(vw.time,"sleep"):
            result = self.sw._remove_section_view_verified(mgr,doc,max_attempts=2)
        self.assertFalse(result["verified_off"])
        self.assertEqual(result["attempts"],2)
        self.assertEqual(result["verification_error"],"readback")

    def test_window_capture_invalid_frame(self):
        self.sw._sw_app = NS(FrameWidth=0,FrameHeight=0)
        self.assertFalse(self.sw._capture_sw_window("unused.png",False,None,None)["success"])

    def test_window_capture_rgb_conversion_and_jpeg(self):
        from PIL import Image
        self.sw._sw_app = NS(FrameLeft=10,FrameTop=20,FrameWidth=40,FrameHeight=30)
        self.sw._bring_sw_to_front = Mock()
        self.sw._find_sw_frame_window = lambda:None
        with tempfile.TemporaryDirectory() as tmp,patch("PIL.ImageGrab.grab",return_value=Image.new("RGBA",(40,30))) as grab:
            path = Path(tmp)/"nested"/"capture.jpg"
            result = self.sw._capture_sw_window(str(path),True,20,20)
            self.assertTrue(result["success"],result)
            with Image.open(path) as image:
                self.assertEqual(image.mode,"RGB")
                self.assertEqual(image.size,(20,15))
            grab.assert_called_once_with(bbox=(10,20,50,50),all_screens=True)


    def test_frame_discovery_filters_windows(self):
        import win32gui
        import win32process
        def enumerate_windows(cb,arg):
            for hwnd in range(1,8):
                cb(hwnd,arg)
        def rect(hwnd):
            if hwnd == 7:
                raise RuntimeError("invalid handle")
            return (0,0,hwnd*10,hwnd*10)
        with patch.object(win32gui,"EnumWindows",side_effect=enumerate_windows),patch.object(win32gui,"IsWindowVisible",side_effect=lambda h:h!=1),patch.object(win32gui,"GetWindowText",side_effect=lambda h:"Other" if h==2 else "SOLIDWORKS"),patch.object(win32process,"GetWindowThreadProcessId",side_effect=lambda h:(0,h)),patch.object(vw,"_exe_name_for_pid",side_effect=lambda h:"other.exe" if h==3 else "sldworks.exe"),patch.object(win32gui,"GetWindowRect",side_effect=rect):
            self.assertEqual(self.sw._find_sw_frame_window(),6)

    def test_frame_discovery_exception(self):
        import win32gui
        with patch.object(win32gui,"EnumWindows",side_effect=RuntimeError("COM")):
            self.assertIsNone(self.sw._find_sw_frame_window())

    def test_viewport_discovery_exception(self):
        import win32gui
        with patch.object(win32gui,"GetWindowRect",side_effect=RuntimeError("COM")):
            self.assertIsNone(self.sw._sw_viewport_screen_rect(1))

    def test_viewport_capture_rgba_jpeg(self):
        from PIL import Image
        self.sw._find_sw_frame_window = lambda:1
        self.sw._sw_viewport_screen_rect = lambda h:[0,0,40,30]
        self.sw._bring_sw_to_front = Mock()
        self.sw._check_frame_readability = lambda p:None
        with tempfile.TemporaryDirectory() as tmp,patch("PIL.ImageGrab.grab",return_value=Image.new("RGBA",(40,30))):
            path = Path(tmp)/"nested"/"capture.jpg"
            result = self.sw._capture_sw_viewport(str(path),False,None,None)
            self.assertTrue(result["success"],result)
            with Image.open(path) as image:
                self.assertEqual(image.mode,"RGB")
                self.assertEqual(image.size,(40,30))

    def test_viewport_capture_exception(self):
        self.sw._find_sw_frame_window = lambda:1
        self.sw._sw_viewport_screen_rect = lambda h:[0,0,40,30]
        self.sw._bring_sw_to_front = Mock()
        with patch("PIL.ImageGrab.grab",side_effect=RuntimeError("grab failed")):
            self.assertFalse(self.sw._capture_sw_viewport("unused.png",False,None,None)["success"])

    def test_model_capture_creates_directory_and_converts_rgba(self):
        from PIL import Image
        def save(path,*args):
            Image.new("RGBA",(40,30)).save(path)
            return True
        self.sw._check_frame_readability = lambda p:None
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"nested"/"capture.png"
            result = self.sw._capture_model_image(NS(SaveAs3=save),str(path),True,20,20)
            self.assertTrue(result["success"],result)
            with Image.open(path) as image:
                self.assertEqual(image.mode,"RGB")
                self.assertEqual(image.size,(20,15))

    def test_model_capture_compression_error(self):
        def save(path,*args):
            Path(path).write_bytes(b"invalid image")
            return True
        self.sw._check_frame_readability = lambda p:None
        with tempfile.TemporaryDirectory() as tmp:
            result = self.sw._capture_model_image(NS(SaveAs3=save),str(Path(tmp)/"capture.png"),True,None,None)
        self.assertTrue(result["success"])
        self.assertFalse(result["data"]["compressed"])

    def test_model_capture_fallback_install_failure(self):
        def save(path,*args):
            Path(path).write_bytes(b"primary")
            return True
        def fallback(path,*args):
            Path(path).write_bytes(b"fallback")
            return {"success":True,"data":{"frame_unreadable":False}}
        self.sw._check_frame_readability = lambda p:{"frame_unreadable":True}
        self.sw._capture_sw_viewport = fallback
        with tempfile.TemporaryDirectory() as tmp,patch.object(vw.os,"replace",side_effect=OSError("denied")):
            path = Path(tmp)/"capture.png"
            result = self.sw._capture_model_image(NS(SaveAs3=save),str(path),False,None,None)
            self.assertEqual(path.read_bytes(),b"primary")
            self.assertEqual(list(Path(tmp).iterdir()),[path])
        self.assertTrue(result["data"]["frame_unreadable"])

    def test_screenshot_redraw_and_fit_failures(self):
        self.sw.doc = NS(ViewZoomtofit2=Mock(side_effect=RuntimeError("fit")),GraphicsRedraw2=Mock(side_effect=RuntimeError("redraw")))
        self.sw._capture_model_image = Mock(return_value={"success":True})
        self.assertTrue(self.sw.take_screenshot("unused.png")["success"])
        self.sw._capture_model_image.assert_called_once()

    def test_screenshot_capture_exception(self):
        self.sw._capture_model_image = Mock(side_effect=RuntimeError("capture"))
        self.assertFalse(self.sw.take_screenshot("unused.png")["success"])

    def test_section_missing_plane(self):
        self.sw._find_feature = lambda *a:None
        self.assertFalse(self.sw.section_screenshot("unused.png",plane="Missing")["success"])

    def test_section_orientation_failure(self):
        self.sw._find_feature = lambda *a:NS()
        self.sw.set_view_orientation = Mock(return_value={"success":False})
        with patch.object(vw,"typed",return_value=NS()):
            self.assertFalse(self.sw.section_screenshot("unused.png",plane="Custom",orientation="front")["success"])

    def test_section_create_exception(self):
        self.sw._find_feature = lambda *a:NS()
        mgr = NS(CreateSectionViewData=Mock(side_effect=RuntimeError("create")))
        with patch.object(vw,"typed",return_value=mgr):
            result = self.sw.section_screenshot("unused.png",plane="Custom")
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["api_error"],"create")

    def test_section_keep_and_missing_zoom(self):
        self.sw._find_feature = lambda *a:NS()
        self.sw._collect_zoom_bbox_m = lambda *a:(None,"missing")
        self.sw._capture_model_image = Mock(return_value={"success":True,"message":"captured"})
        mgr = NS(CreateSectionViewData=NS,CreateSectionView=lambda d:True,RemoveSectionView=Mock())
        with patch.object(vw,"typed",return_value=mgr):
            result = self.sw.section_screenshot("unused.png",plane="Custom",keep_section=True,zoom_to_bodies=["missing"])
        self.assertTrue(result["success"],result)
        self.assertTrue(result["data"]["section_kept"])
        mgr.RemoveSectionView.assert_not_called()

    def test_section_capture_exception_still_cleans_up(self):
        self.sw._find_feature = lambda *a:NS()
        self.sw._capture_model_image = Mock(side_effect=RuntimeError("capture"))
        mgr = NS(CreateSectionViewData=NS,CreateSectionView=lambda d:True,RemoveSectionView=Mock(),GetSectionViewData=lambda s:None)
        with patch.object(vw,"typed",return_value=mgr),patch.object(vw.time,"sleep"):
            result = self.sw.section_screenshot("unused.png",plane="Custom")
        self.assertFalse(result["success"])
        mgr.RemoveSectionView.assert_called_once()

    def test_bring_window_to_front_by_handle(self):
        import win32gui
        with patch.object(win32gui,"ShowWindow") as show,patch.object(win32gui,"BringWindowToTop") as bring,patch.object(win32gui,"SetForegroundWindow") as foreground,patch.object(vw.time,"sleep"):
            self.sw._bring_sw_to_front(0,0,hwnd=123)
        show.assert_called_once()
        bring.assert_called_once_with(123)
        foreground.assert_called_once_with(123)

    def test_bring_window_to_front_by_origin(self):
        import win32gui
        def enumerate_windows(cb,arg):
            for hwnd in (1,2,3):
                cb(hwnd,arg)
        with patch.object(win32gui,"EnumWindows",side_effect=enumerate_windows),patch.object(win32gui,"IsWindowVisible",side_effect=lambda h:h!=1),patch.object(win32gui,"GetWindowRect",side_effect=[RuntimeError("invalid"),(10,20,100,100)]),patch.object(win32gui,"ShowWindow",side_effect=RuntimeError("denied")) as show,patch.object(vw.time,"sleep"):
            self.sw._bring_sw_to_front(10,20)
        self.assertEqual(show.call_args.args[0],3)

    def test_window_capture_exception(self):
        self.sw._sw_app = NS(FrameWidth=40,FrameHeight=30)
        self.sw._bring_sw_to_front = Mock()
        self.sw._find_sw_frame_window = lambda:None
        with patch("PIL.ImageGrab.grab",side_effect=RuntimeError("grab failed")):
            self.assertFalse(self.sw._capture_sw_window("unused.png",False,None,None)["success"])


    def test_assign_valid_transform(self):
        self.sw._sw_app = NS(GetMathUtility=lambda:NS())
        view = NS()
        transform = object()
        with patch.object(vw,"typed",return_value=NS(CreateTransform=lambda a:transform)),patch.object(vw.win32com.client,"VARIANT",return_value=None):
            self.sw._assign_view_basis(NS(ActiveView=view),self.sw._orientation_basis(self.identity))
        self.assertIs(view.Orientation3,transform)

    def test_empty_geometry_fit_success(self):
        self.sw._fit_target_points = lambda d:([],"empty_geometry")
        self.sw._redraw_view = Mock()
        doc = NS(ViewZoomtofit2=Mock())
        result = self.sw._fit_active_working_geometry(doc)
        self.assertTrue(result["verified"])
        doc.ViewZoomtofit2.assert_called_once()

    def test_fit_first_operation_verified(self):
        self.sw._fit_target_points = lambda d:(self.points,"active_sketch")
        self.sw._solidworks_window_minimized = lambda:False
        self.sw._zoom_to_points = Mock()
        self.sw._redraw_view = Mock()
        self.sw._fit_measurement = Mock(return_value={"verified":True})
        result = self.sw._fit_active_working_geometry(self.doc)
        self.assertTrue(result["verified"])
        self.assertEqual(len(result["attempts"]),1)

    def test_fit_final_correction_preserves_translation(self):
        self.sw._fit_target_points = lambda d:(self.points,"active_sketch")
        self.sw._solidworks_window_minimized = lambda:False
        self.sw._sw_app = NS(RunCommand=lambda *a:True)
        self.sw._zoom_to_points = Mock()
        self.sw._redraw_view = Mock()
        failed = {"verified":False,"dominant_fill_ratio":0.2}
        self.sw._fit_measurement = Mock(side_effect=[failed]*7+[{"verified":True}])
        translation = object()
        doc = NS(ActiveView=NS(Scale2=1,Translation3=translation),ViewZoomtofit2=Mock())
        result = self.sw._fit_active_working_geometry(doc)
        self.assertTrue(result["verified"])
        self.assertIs(doc.ActiveView.Translation3,translation)
        self.assertTrue(result["attempts"][-1]["translation_preserved"])

    def test_fit_final_correction_failure(self):
        self.sw._fit_target_points = lambda d:(self.points,"active_sketch")
        self.sw._solidworks_window_minimized = lambda:False
        self.sw._sw_app = NS(RunCommand=lambda *a:True)
        self.sw._zoom_to_points = Mock()
        self.sw._redraw_view = Mock()
        failed = {"verified":False,"dominant_fill_ratio":0.2}
        self.sw._fit_measurement = Mock(side_effect=[failed]*7+[RuntimeError("readback")])
        result = self.sw._fit_active_working_geometry(NS(ActiveView=NS(Scale2=1),ViewZoomtofit2=Mock()))
        self.assertFalse(result["verified"])
        self.assertEqual(result["attempts"][-1]["error"],"readback")

    def test_named_view_redraw_failure(self):
        doc = NS(ShowNamedView2=lambda *a:None,GraphicsRedraw2=Mock(side_effect=RuntimeError("redraw")))
        self.assertTrue(self.sw._apply_named_view(doc,"front"))

    def test_set_named_view_with_fit_and_redraw_failures(self):
        self.sw.doc = NS(ShowNamedView2=lambda *a:None,ViewZoomtofit2=Mock(side_effect=RuntimeError("fit")),GraphicsRedraw2=Mock(side_effect=RuntimeError("redraw")))
        result = self.sw.set_view_orientation("front")
        self.assertTrue(result["success"])
        self.assertEqual(result["data"]["orientation"],"front")

    def test_set_view_outer_exception(self):
        self.sw.get_active_doc = Mock(side_effect=RuntimeError("COM"))
        self.assertFalse(self.sw.set_view_orientation()["success"])

    def prepare_normal(self,verified=False):
        basis = self.sw._orientation_basis(self.identity)
        target = dict(basis,side="positive",up_axis="y")
        self.sw._active_sketch_basis = lambda d:(NS(Name="Sketch"),dict(basis,x=[1,0,0],y=[0,1,0],normal=[0,0,1]))
        self.sw._active_view_state = Mock(return_value=(None,basis))
        self.sw._normal_to_target = lambda *a:target
        self.sw._normal_to_measurement = Mock(return_value={"verified":verified,"actual_axes":{},"angular_error_deg":0 if verified else 90})
        self.sw._redraw_view = Mock()
        self.sw._assign_view_basis = Mock()

    def test_normal_matrix_failure_without_native(self):
        self.prepare_normal()
        self.sw._assign_view_basis.side_effect = RuntimeError("matrix")
        result = self.sw.orient_normal_to_active_sketch(prefer_native=False,zoom_to_fit=False)
        self.assertFalse(result["success"])
        self.assertEqual(self.sw._assign_view_basis.call_count,2)
        self.assertEqual(result["data"]["attempts"][-1]["error"],"matrix")

    def test_normal_native_command_and_readback_failure(self):
        self.prepare_normal()
        self.sw._sw_app = NS(IsCommandEnabled=lambda *a:True,RunCommand=lambda *a:False)
        self.sw._active_view_state.side_effect = [(None,{}),RuntimeError("readback"),(None,{}),(None,{})]
        original = vw.com_get
        def read(obj,name,*args,**kwargs):
            if name == "RunCommand":
                raise RuntimeError("native")
            return original(obj,name,*args,**kwargs)
        with patch.object(vw,"com_get",side_effect=read):
            result = self.sw.orient_normal_to_active_sketch(zoom_to_fit=False)
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["attempts"][0]["error"],"readback")
        self.assertEqual(result["data"]["native_command"]["return_value"],"error: native")

    def test_normal_native_enabled_read_failure(self):
        self.prepare_normal()
        original = vw.com_get
        def read(obj,name,*args,**kwargs):
            if name == "IsCommandEnabled":
                raise RuntimeError("native")
            return original(obj,name,*args,**kwargs)
        with patch.object(vw,"com_get",side_effect=read):
            result = self.sw.orient_normal_to_active_sketch(zoom_to_fit=False)
        self.assertFalse(result["success"])
        self.assertFalse(result["data"]["native_command"]["enabled"])

    def test_normal_fit_verification_failure(self):
        self.prepare_normal(True)
        self.sw._fit_active_working_geometry = Mock(return_value={"verified":False})
        result = self.sw.orient_normal_to_active_sketch()
        self.assertFalse(result["success"])
        self.assertTrue(result["data"]["normal_to_verified"])

    def test_normal_post_fit_readback_failure(self):
        self.prepare_normal(True)
        self.sw._fit_active_working_geometry = Mock(return_value={"verified":True})
        self.sw._active_view_state.side_effect = [(None,{}),RuntimeError("readback")]
        result = self.sw.orient_normal_to_active_sketch()
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["attempts"][-1]["method"],"post_fit_orientation_readback")

    def test_normal_outer_exception_and_auto_wrapper(self):
        self.sw._active_sketch_basis = Mock(side_effect=RuntimeError("sketch"))
        self.assertFalse(self.sw._auto_normal_to(self.doc)["success"])
        self.sw.orient_normal_to_active_sketch = Mock(return_value={"success":True})
        self.assertTrue(self.sw._auto_normal_to(self.doc)["success"])

    def test_viewport_rgb_existing_directory(self):
        from PIL import Image
        self.sw._find_sw_frame_window = lambda:1
        self.sw._sw_viewport_screen_rect = lambda h:[0,0,40,30]
        self.sw._bring_sw_to_front = Mock()
        self.sw._check_frame_readability = lambda p:None
        with tempfile.TemporaryDirectory() as tmp,patch("PIL.ImageGrab.grab",return_value=Image.new("RGB",(40,30))):
            self.assertTrue(self.sw._capture_sw_viewport(str(Path(tmp)/"capture.png"),False,None,None)["success"])

    def test_missing_pillow_full_window(self):
        import builtins
        original = builtins.__import__
        def importing(name,*args,**kwargs):
            if name == "PIL":
                raise ImportError("Pillow unavailable")
            return original(name,*args,**kwargs)
        with patch("builtins.__import__",side_effect=importing):
            self.assertFalse(self.sw._capture_sw_window("unused.png",False,None,None)["success"])

    def test_missing_pillow_model_compression(self):
        import builtins
        original = builtins.__import__
        def importing(name,*args,**kwargs):
            if name == "PIL":
                raise ImportError("Pillow unavailable")
            return original(name,*args,**kwargs)
        def save(path,*args):
            Path(path).write_bytes(b"image")
        self.sw._check_frame_readability = lambda p:None
        with tempfile.TemporaryDirectory() as tmp,patch("builtins.__import__",side_effect=importing):
            result = self.sw._capture_model_image(NS(SaveAs3=save),str(Path(tmp)/"capture.png"),True,None,None)
        self.assertFalse(result["data"]["compressed"])

    def test_foreground_no_matching_window(self):
        import win32gui
        with patch.object(win32gui,"EnumWindows",side_effect=lambda cb,arg:cb(1,arg)),patch.object(win32gui,"IsWindowVisible",return_value=True),patch.object(win32gui,"GetWindowRect",return_value=(100,100,200,200)),patch.object(win32gui,"ShowWindow") as show:
            self.sw._bring_sw_to_front(0,0)
        show.assert_not_called()

    def test_foreground_enumeration_failure(self):
        import win32gui
        with patch.object(win32gui,"EnumWindows",side_effect=RuntimeError("enumeration")):
            self.sw._bring_sw_to_front(0,0)

    def test_full_window_png(self):
        from PIL import Image
        self.sw._sw_app = NS(FrameWidth=40,FrameHeight=30)
        self.sw._bring_sw_to_front = Mock()
        self.sw._find_sw_frame_window = lambda:None
        with tempfile.TemporaryDirectory() as tmp,patch("PIL.ImageGrab.grab",return_value=Image.new("RGB",(40,30))):
            path = Path(tmp)/"capture.png"
            self.assertTrue(self.sw._capture_sw_window(str(path),False,None,None)["success"])
            with Image.open(path) as image:
                self.assertEqual(image.format,"PNG")


    def test_empty_image_histogram(self):
        from PIL import Image
        with patch("PIL.Image.open") as opened:
            opened.return_value.__enter__.return_value.convert.return_value = Image.new("L",(0,0))
            self.assertIsNone(self.sw._check_frame_readability("unused.png"))

    def test_viewport_ignores_hidden_and_invalid_children(self):
        import win32gui
        self.sw._sw_app = NS(FrameWidth=800,FrameHeight=600)
        def rect(h):
            if h == 3:
                raise RuntimeError("invalid")
            return (0,0,800,600)
        with patch.object(win32gui,"GetWindowRect",side_effect=rect),patch.object(win32gui,"EnumChildWindows",side_effect=lambda h,cb,items:[cb(c,items) for c in (2,3,4)]),patch.object(win32gui,"IsWindowVisible",side_effect=lambda h:h!=2),patch.object(win32gui,"GetClassName",return_value="swMdiClient"),patch.object(win32gui,"GetWindowText",return_value=""):
            self.assertEqual(tuple(self.sw._sw_viewport_screen_rect(1)),(0,0,800,600))

    def test_model_fallback_cleanup_failure(self):
        def save(path,*args):
            Path(path).write_bytes(b"primary")
            return True
        self.sw._check_frame_readability = lambda p:{"frame_unreadable":True}
        self.sw._capture_sw_viewport = lambda *a:{"success":False,"message":"unavailable"}
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(vw.os,"remove",side_effect=OSError("denied")):
                result = self.sw._capture_model_image(NS(SaveAs3=save),str(Path(tmp)/"capture.png"),False,None,None)
            self.assertEqual(result["data"]["viewport_fallback_error"],"unavailable")

    def test_section_missing_typed_manager(self):
        self.sw._find_feature = lambda *a:NS()
        with patch.object(vw,"typed",return_value=None):
            result = self.sw.section_screenshot("unused.png",plane="Custom")
        self.assertFalse(result["success"])
        self.assertIn("IModelViewManager",result["message"])

    def test_section_specific_plane_fallback(self):
        specific = object()
        feature = NS(GetSpecificFeature2=lambda:specific)
        class SectionData:
            @property
            def FirstPlane(self):
                return self.plane
            @FirstPlane.setter
            def FirstPlane(self,value):
                if value is feature:
                    raise RuntimeError("requires specific plane")
                self.plane = value
            @property
            def GraphicsOnlySection(self):
                return False
            @GraphicsOnlySection.setter
            def GraphicsOnlySection(self,value):
                raise RuntimeError("unsupported")
        data = SectionData()
        self.sw._find_feature = lambda *a:feature
        self.sw.set_view_orientation = Mock(return_value={"success":True})
        self.sw._collect_zoom_bbox_m = lambda *a:(([0,0,0],[1,1,1]),None)
        self.sw._apply_zoom_bbox_m = Mock()
        self.sw._capture_model_image = Mock(return_value={"success":True,"message":"captured"})
        mgr = NS(CreateSectionViewData=lambda:data,CreateSectionView=lambda d:True)
        with patch.object(vw,"typed",return_value=mgr):
            result = self.sw.section_screenshot("unused.png",plane="Custom",orientation="front",zoom_bbox={"min":[0,0,0],"max":[1,1,1]},keep_section=True)
        self.assertTrue(result["success"],result)
        self.assertIs(data.FirstPlane,specific)
        self.sw._apply_zoom_bbox_m.assert_called_once_with(self.doc,[0,0,0],[1,1,1])

    def test_section_specific_plane_unavailable(self):
        class SectionData:
            @property
            def FirstPlane(self):
                return None
            @FirstPlane.setter
            def FirstPlane(self,value):
                raise RuntimeError("invalid plane")
        self.sw._find_feature = lambda *a:NS()
        mgr = NS(CreateSectionViewData=SectionData,CreateSectionView=Mock())
        with patch.object(vw,"typed",return_value=mgr):
            result = self.sw.section_screenshot("unused.png",plane="Custom")
        self.assertFalse(result["success"])
        self.assertEqual(result["data"]["api_error"],"invalid plane")
        mgr.CreateSectionView.assert_not_called()

    def test_section_failed_capture_with_fit_disabled(self):
        self.sw._find_feature = lambda *a:NS()
        self.doc.ViewZoomtofit2 = Mock()
        self.sw._capture_model_image = Mock(return_value={"success":False,"message":"capture failed"})
        mgr = NS(CreateSectionViewData=NS,CreateSectionView=lambda d:True,RemoveSectionView=Mock(),GetSectionViewData=lambda s:None)
        with patch.object(vw,"typed",return_value=mgr),patch.object(vw.time,"sleep"):
            result = self.sw.section_screenshot("unused.png",plane="Custom",zoom_to_fit=False)
        self.assertFalse(result["success"])
        self.assertEqual(result["message"],"capture failed")
        self.doc.ViewZoomtofit2.assert_not_called()
        mgr.RemoveSectionView.assert_called_once()
