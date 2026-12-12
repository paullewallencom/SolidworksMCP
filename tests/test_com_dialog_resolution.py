import sys
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from solidworks_mcp.automation import com_utils as cu
from solidworks_mcp.automation import base


class DialogResolutionTests(unittest.TestCase):
    def setUp(self):
        self.post = Mock()
        self.con = NS(BM_CLICK=245, WM_KEYDOWN=256, WM_KEYUP=257, VK_RETURN=13)
        p = patch.dict(sys.modules, {"win32api":NS(PostMessage=self.post),
                                    "win32con":self.con})
        p.start()
        self.addCleanup(p.stop)
        self.dialog = {"classification":"dimension_modify","title":"Modify",
                       "class":"#32770","hwnd":10,"text":"D1@Sketch1",
                       "controls":[{"class":"Button","text":"OK","hwnd":20}]}

    def resolve(self, expected="D1@Sketch1", allowed=("dimension_modify",)):
        return cu.resolve_known_dialog(self.dialog,allowed,expected)

    def test_allowed_button(self):
        self.assertTrue(self.resolve()["resolved"])
        self.post.assert_called_once_with(20,245,0,0)

    def test_not_allowed(self):
        self.assertEqual(self.resolve(allowed=())["reason"],"not_allowed")
        self.post.assert_not_called()

    def test_wrong_classification(self):
        self.dialog["classification"]="save_prompt"
        self.assertFalse(self.resolve(allowed=("save_prompt",))["resolved"])
        self.post.assert_not_called()

    def test_missing_identity(self):
        self.assertEqual(self.resolve(expected=None)["reason"],"identity_mismatch")
        self.post.assert_not_called()

    def test_wrong_identity(self):
        self.assertFalse(self.resolve(expected="D2@Sketch1")["resolved"])
        self.post.assert_not_called()

    def test_prefix_identity(self):
        self.dialog["text"]="D1@Sketch10"
        self.assertFalse(self.resolve()["resolved"])
        self.post.assert_not_called()

    def test_suffix_identity(self):
        self.dialog["text"]="AD1@Sketch1"
        self.assertFalse(self.resolve()["resolved"])
        self.post.assert_not_called()

    def test_case_insensitive(self):
        self.assertTrue(self.resolve(expected="d1@sketch1")["resolved"])

    def test_enter_fallback(self):
        self.dialog["controls"]=[]
        self.assertEqual(self.resolve()["method"],"dialog_enter")
        self.assertEqual([c.args for c in self.post.call_args_list],
                         [(10,256,13,0),(10,257,13,0)])

    def test_missing_hwnd(self):
        self.dialog.update(controls=[],hwnd=0)
        self.assertEqual(self.resolve()["reason"],"dialog_hwnd_missing")
        self.post.assert_not_called()

    def test_no_safe_button(self):
        self.dialog.update(title="Other",controls=[{"class":"Button","text":"Cancel","hwnd":20}])
        self.assertEqual(self.resolve()["reason"],"safe_button_not_found")
        self.post.assert_not_called()

    def test_disabled_button_skipped(self):
        self.dialog["controls"][0]["enabled"]=False
        self.dialog["title"]="Other"
        self.assertFalse(self.resolve()["resolved"])
        self.post.assert_not_called()

    def test_hidden_button_skipped(self):
        self.dialog["controls"][0]["visible"]=False
        self.dialog["title"]="Other"
        self.assertFalse(self.resolve()["resolved"])
        self.post.assert_not_called()

    def test_post_failure(self):
        self.post.side_effect=RuntimeError("post failed")
        self.assertEqual(self.resolve()["reason"],"post failed")

    def test_enter_post_failure(self):
        self.dialog["controls"]=[]
        self.post.side_effect=[None,RuntimeError("keyup")]
        self.assertFalse(self.resolve()["resolved"])


class UnknownUiTests(unittest.TestCase):
    def setUp(self):
        self.sw=NS(_runtime=NS(increment=Mock()),_error=Mock(return_value={"success":False}))
        self.ui={"state":"UI_UNKNOWN","modal":False}
        p=patch.object(base,"detect_modal_dialog",return_value=self.ui)
        self.scan=p.start()
        self.addCleanup(p.stop)

    def test_preflight_unknown(self):
        result=base.SolidWorksAutomation.ui_preflight(self.sw,"edit",mutating=True)
        self.assertFalse(result["success"])
        self.assertEqual(self.sw._error.call_args.args[0],"UI_STATE_UNKNOWN")

    def test_postflight_unknown(self):
        partial={"success":True}
        result=base.SolidWorksAutomation.ui_postflight(self.sw,"edit",partial,mutating=True)
        self.assertFalse(result["success"])
        self.assertIs(self.sw._error.call_args.kwargs["details"]["partial_result"],partial)

    def test_readonly_preflight(self):
        self.assertIsNone(base.SolidWorksAutomation.ui_preflight(self.sw,"read"))
        self.scan.assert_not_called()

    def test_readonly_postflight(self):
        result={"success":True}
        self.assertIs(base.SolidWorksAutomation.ui_postflight(self.sw,"read",result),result)
        self.scan.assert_not_called()

    def test_ready_preflight(self):
        self.ui["state"]="UI_READY"
        self.assertIsNone(base.SolidWorksAutomation.ui_preflight(self.sw,"edit",mutating=True))

    def test_ready_postflight(self):
        self.ui["state"]="UI_READY"
        result={"success":True}
        self.assertIs(base.SolidWorksAutomation.ui_postflight(self.sw,"edit",result,mutating=True),result)
