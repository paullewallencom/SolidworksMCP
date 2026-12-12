import sys
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from contextlib import ExitStack
from solidworks_mcp.automation import com_utils as cu


class WindowTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.cache = {"hwnd":0,"pid":0}
        self.stack.enter_context(patch.object(cu,"_SW_MAIN_WINDOW_CACHE",self.cache))
        self.windows = {1:("Frame","SOLIDWORKS",10)}
        self.owners = {}
        self.disabled = set()
        self.hidden = set()
        self.styles = {}
        self.gui = NS(
            EnumWindows=lambda cb,arg:[cb(h,arg) for h in self.windows],
            IsWindow=lambda h:h in self.windows,
            IsWindowVisible=lambda h:h not in self.hidden,
            IsWindowEnabled=lambda h:h not in self.disabled,
            GetClassName=lambda h:self.windows[h][0],
            GetWindowText=lambda h:self.windows[h][1],
            GetWindowRect=lambda h:(0,0,100,100),
            GetWindow=lambda h,flag:self.owners.get(h,0),
            GetWindowLong=lambda h,flag:self.styles.get(h,0),
            EnumChildWindows=lambda h,cb,arg:None,
            GetDlgCtrlID=lambda h:h)
        self.process = NS(GetWindowThreadProcessId=lambda h:(1,self.windows[h][2]),
                          QueryFullProcessImageName=Mock(return_value="C:/SW/SLDWORKS.exe"),
                          GetModuleFileNameEx=Mock(return_value="C:/SW/SLDWORKS.exe"))
        self.api = NS(OpenProcess=Mock(return_value=99),CloseHandle=Mock())
        self.stack.enter_context(patch.dict(sys.modules,{"win32gui":self.gui,
            "win32process":self.process,"win32api":self.api}))
        self.exe = self.stack.enter_context(patch.object(cu,"_exe_name_for_pid",
            side_effect=lambda pid:"sldworks.exe" if pid==10 else "explorer.exe"))

    def scan(self):
        return cu.detect_modal_dialog()

    def test_ready(self):
        result = self.scan()
        self.assertEqual(result["state"],"UI_READY")
        self.assertFalse(result["modal"])
        self.assertEqual(self.cache,{"hwnd":1,"pid":10})

    def test_false_title(self):
        self.windows[1]=("Frame","SOLIDWORKS folder",20)
        result=self.scan()
        self.assertEqual(result["state"],"UI_UNKNOWN")
        self.assertIsNone(result["main_window_hwnd"])

    def test_no_windows(self):
        self.windows.clear()
        self.assertEqual(self.scan()["state"],"UI_UNKNOWN")

    def test_hidden_main(self):
        self.hidden.add(1)
        self.assertEqual(self.scan()["state"],"UI_UNKNOWN")

    def test_verified_nonstandard_title(self):
        self.windows[1]=("Frame","CAD document",10)
        self.assertEqual(self.scan()["main_window_hwnd"],1)

    def test_cached_main(self):
        self.scan()
        self.exe.reset_mock()
        self.assertEqual(self.scan()["main_window_hwnd"],1)
        self.exe.assert_not_called()

    def test_stale_cache(self):
        self.cache.update(hwnd=1,pid=99)
        self.scan()
        self.assertEqual(self.cache,{"hwnd":1,"pid":10})

    def test_cache_missing(self):
        self.cache.update(hwnd=5,pid=10)
        self.assertIsNone(cu._cached_sldworks_main([]))
        self.assertEqual(self.cache,{"hwnd":0,"pid":0})

    def test_disabled_main(self):
        self.disabled.add(1)
        result=self.scan()
        self.assertTrue(result["modal"])
        self.assertEqual(result["state"],"UI_BLOCKED_UNKNOWN_DIALOG")

    def test_known_dialog(self):
        self.windows[2]=("#32770","Save As",10)
        result=self.scan()
        self.assertEqual(result["state"],"UI_BLOCKED_KNOWN_DIALOG")
        self.assertEqual(result["window_details"][0]["classification"],"save_prompt")

    def test_unrelated_dialog(self):
        self.windows[2]=("#32770","Save As",20)
        self.assertFalse(self.scan()["modal"])

    def test_owned_popup(self):
        self.windows[2]=("Custom","Options",10)
        self.owners[2]=1
        self.assertTrue(self.scan()["modal"])

    def test_unowned_window(self):
        self.windows[2]=("Frame","Other",10)
        self.assertFalse(self.scan()["modal"])

    def test_disabled_popup(self):
        self.windows[2]=("Custom","Warning",10)
        self.styles[2]=0x80000000
        self.disabled.add(1)
        self.assertEqual(self.scan()["dialogs"],["Warning"])

    def test_full_scan_exception(self):
        self.gui.EnumWindows=Mock(side_effect=RuntimeError("scan"))
        result=self.scan()
        self.assertEqual(result["state"],"UI_UNKNOWN")
        self.assertEqual(result["inspection_error"],"scan")

    def test_fast_ready(self):
        self.scan()
        result=cu.detect_modal_dialog(include_controls=False)
        self.assertEqual(result["state"],"UI_READY")
        self.assertEqual(result["inspection_level"],"basic")

    def test_fast_disabled(self):
        self.scan()
        self.disabled.add(1)
        self.assertTrue(cu.detect_modal_dialog(False)["modal"])

    def test_fast_owned(self):
        self.scan()
        self.windows[2]=("Custom","Options",10)
        self.owners[2]=1
        self.windows[3]=("Custom","Other",20)
        result=cu.detect_modal_dialog(False)
        self.assertEqual(result["owned_popup_hwnds"],[2])

    def test_fast_fallback(self):
        result=cu.detect_modal_dialog(False)
        self.assertEqual(result["inspection_level"],"basic_fallback_full")

    def test_fast_pid_changed(self):
        self.scan()
        self.windows[1]=("Frame","SOLIDWORKS",20)
        result=cu.detect_modal_dialog(False)
        self.assertEqual(result["state"],"UI_UNKNOWN")
        self.assertEqual(self.cache,{"hwnd":0,"pid":0})

    def test_fast_exception(self):
        self.scan()
        self.gui.EnumWindows=Mock(side_effect=RuntimeError("watchdog"))
        result=cu.detect_modal_dialog(False)
        self.assertEqual(result["state"],"UI_UNKNOWN")
        self.assertEqual(result["inspection_error"],"watchdog")

    def test_owner_cycle(self):
        self.owners.update({2:3,3:2})
        self.assertEqual(cu._window_owner_chain(2,self.gui),[3,2])

    def test_owner_exception(self):
        self.gui.GetWindow=Mock(side_effect=RuntimeError("owner"))
        self.assertEqual(cu._window_owner_chain(2,self.gui),[])

    def test_controls(self):
        self.windows[2]=("Button","x"*600,10)
        self.gui.EnumChildWindows=lambda h,cb,arg:cb(2,arg)
        result=cu._window_controls(1,self.gui)
        self.assertEqual(len(result[0]["text"]),512)
        self.assertEqual(result[0]["control_id"],2)

    def test_control_limit(self):
        self.windows[2]=("Button","OK",10)
        self.gui.EnumChildWindows=lambda h,cb,arg:[cb(2,arg) for _ in range(70)]
        self.assertEqual(len(cu._window_controls(1,self.gui)),64)

    def test_control_exception(self):
        self.gui.EnumChildWindows=lambda h,cb,arg:cb(99,arg)
        self.assertEqual(cu._window_controls(1,self.gui),[])

    def test_control_enumeration_exception(self):
        self.gui.EnumChildWindows=Mock(side_effect=RuntimeError("enum"))
        self.assertEqual(cu._window_controls(1,self.gui),[])

    def test_classification(self):
        for title,body,context,expected in [
            ("Modify","D1@Sketch1","","dimension_modify"),
            ("Modify","12 mm","","dimension_modify"),
            ("Modify","","[Sketch1 of Part1.SLDPRT]","dimension_modify"),
            ("Warning","Rebuild error","","rebuild_error"),
            ("Other","Save document","","save_prompt"),
            ("Modify","unrelated","","unknown")]:
            with self.subTest(title=title,body=body):
                self.assertEqual(cu._classify_dialog({"title":title,
                    "controls":[{"text":body}],"context_text":context})[0],expected)

    def test_process_name(self):
        with patch.object(cu,"_exe_name_for_pid",self.original_exe):
            self.assertEqual(cu._exe_name_for_pid(10),"sldworks.exe")
        self.api.CloseHandle.assert_called_once_with(99)

    def test_process_fallback(self):
        self.api.OpenProcess.side_effect=[RuntimeError("access"),99]
        self.process.QueryFullProcessImageName.side_effect=RuntimeError("query")
        with patch.object(cu,"_exe_name_for_pid",self.original_exe):
            self.assertEqual(cu._exe_name_for_pid(10),"sldworks.exe")
        self.api.CloseHandle.assert_called_once_with(99)

    def test_process_denied(self):
        self.api.OpenProcess.return_value=None
        with patch.object(cu,"_exe_name_for_pid",self.original_exe):
            self.assertIsNone(cu._exe_name_for_pid(10))
        self.api.CloseHandle.assert_not_called()

    def test_process_query_failure(self):
        self.process.QueryFullProcessImageName.side_effect=RuntimeError("query")
        self.process.GetModuleFileNameEx.side_effect=RuntimeError("fallback")
        with patch.object(cu,"_exe_name_for_pid",self.original_exe):
            self.assertIsNone(cu._exe_name_for_pid(10))
        self.api.CloseHandle.assert_called_once_with(99)


    def test_fast_scan_ignores_hidden_owned_popups(self):
        self.scan()
        self.windows[2] = ("Custom", "Hidden", 10)
        self.owners[2] = 1
        self.hidden.add(2)
        self.windows[3] = ("Frame", "Unowned", 10)
        result = cu.detect_modal_dialog(False)
        self.assertEqual(result["state"], "UI_READY")
        self.assertFalse(result["modal"])

    def test_fast_scan_preserves_block_when_another_window_disappears(self):
        self.scan()
        self.windows[2] = ("Custom", "Transient", 10)
        self.windows[3] = ("Custom", "Blocking", 10)
        self.owners[3] = 1
        def process_id(hwnd):
            if hwnd == 2:
                raise RuntimeError("window disappeared")
            return 1, self.windows[hwnd][2]

        self.process.GetWindowThreadProcessId = process_id
        result = cu.detect_modal_dialog(False)
        self.assertTrue(result["modal"])
        self.assertEqual(result["state"], "UI_BLOCKED_UNKNOWN_DIALOG")
        self.assertEqual(result["owned_popup_hwnds"], [3])

    def test_full_scan_preserves_dialog_when_another_window_disappears(self):
        self.windows[2] = ("Custom", "Transient", 10)
        self.windows[3] = ("#32770", "Save As", 10)
        def window_class(hwnd):
            if hwnd == 2:
                raise RuntimeError("window disappeared")
            return self.windows[hwnd][0]

        self.gui.GetClassName = window_class
        result = self.scan()
        self.assertTrue(result["modal"])
        self.assertEqual(result["state"], "UI_BLOCKED_KNOWN_DIALOG")
        self.assertEqual(result["dialogs"], ["Save As"])

    def test_owned_popup_remains_blocking_when_style_and_bounds_unavailable(self):
        self.windows[2] = ("Custom", "Options", 10)
        self.owners[2] = 1
        def bounds(hwnd):
            if hwnd == 2:
                raise RuntimeError("rectangle unavailable")
            return 0, 0, 100, 100

        self.gui.GetWindowRect = bounds
        self.gui.GetWindowLong = Mock(side_effect=RuntimeError("style unavailable"))
        result = self.scan()
        self.assertTrue(result["modal"])
        self.assertEqual(result["state"], "UI_BLOCKED_UNKNOWN_DIALOG")
        detail = result["window_details"][0]
        self.assertEqual(detail["hwnd"], 2)
        self.assertEqual(detail["owner_chain"], [1])
        self.assertIsNone(detail["bounds"])

    def test_main_window_selection_handles_unavailable_candidate_rectangle(self):
        self.windows[2] = ("Frame", "SOLIDWORKS Part", 10)
        def bounds(hwnd):
            if hwnd == 1:
                raise RuntimeError("rectangle unavailable")
            return 0, 0, 800, 600

        self.gui.GetWindowRect = bounds
        result = self.scan()
        self.assertEqual(result["main_window_hwnd"], 2)
        self.assertEqual(self.cache, {"hwnd": 2, "pid": 10})

    def test_process_name_empty_path_still_closes_handle(self):
        self.process.QueryFullProcessImageName.return_value = ""
        with patch.object(cu, "_exe_name_for_pid", self.original_exe):
            self.assertIsNone(cu._exe_name_for_pid(10))
        self.api.CloseHandle.assert_called_once_with(99)

    original_exe = staticmethod(cu._exe_name_for_pid)
