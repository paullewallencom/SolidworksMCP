import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
from solidworks_mcp.automation import com_utils as cu


class TypelibTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        for name in ("_typed_module", "_typed_module_error",
                     "_constants_module", "_constants_module_error"):
            self.stack.enter_context(patch.object(cu, name, None))
        self.find = self.stack.enter_context(patch(
            "solidworks_mcp.utils.find_solidworks", return_value="C:/SW/SLDWORKS.exe"))
        self.exists = self.stack.enter_context(patch.object(cu.os.path, "exists", return_value=True))
        self.load = self.stack.enter_context(patch.object(cu.pythoncom, "LoadTypeLib",
            return_value=NS(GetLibAttr=lambda:("guid",0,0,34,5,0))))
        self.module = object()
        self.ensure = self.stack.enter_context(patch.object(cu.gencache,"EnsureModule",return_value=self.module))

    def test_discovery_executable(self):
        self.assertEqual(cu._find_sldworks_tlb(),os.path.join("C:/SW","sldworks.tlb"))

    def test_discovery_fallback(self):
        self.find.return_value = None
        self.assertTrue(cu._find_sldworks_tlb().endswith("sldworks.tlb"))

    def test_discovery_exception(self):
        self.find.side_effect = RuntimeError("registry")
        self.assertTrue(cu._find_sldworks_tlb().endswith("sldworks.tlb"))

    def test_discovery_missing(self):
        self.exists.return_value = False
        self.assertIsNone(cu._find_sldworks_tlb())

    def test_discovery_second_candidate(self):
        self.exists.side_effect = [False,True]
        self.assertTrue(cu._find_sldworks_tlb().startswith("C:"))

    def test_typed_initialization(self):
        self.assertIs(cu.get_typed_module(),self.module)
        self.ensure.assert_called_once_with("guid",0,34,5)

    def test_typed_cache(self):
        self.assertIs(cu.get_typed_module(),cu.get_typed_module(retry=True))
        self.load.assert_called_once()

    def test_typed_missing(self):
        self.exists.return_value = False
        self.assertIsNone(cu.get_typed_module())
        self.assertIn("not found",cu._typed_module_error)
        self.load.assert_not_called()

    def test_typed_failure_cached(self):
        self.load.side_effect = RuntimeError("temporary")
        self.assertIsNone(cu.get_typed_module())
        self.assertIsNone(cu.get_typed_module())
        self.load.assert_called_once()

    def test_typed_retry(self):
        self.load.side_effect = [RuntimeError("temporary"),self.load.return_value]
        self.assertIsNone(cu.get_typed_module())
        self.assertIs(cu.get_typed_module(retry=True),self.module)
        self.assertIsNone(cu._typed_module_error)

    def test_typed_retry_failure(self):
        self.load.side_effect = [RuntimeError("first"),RuntimeError("second")]
        self.assertIsNone(cu.get_typed_module())
        self.assertIsNone(cu.get_typed_module(retry=True))
        self.assertEqual(cu._typed_module_error,"second")

    def test_makepy_fallback(self):
        self.ensure.side_effect = [None,self.module]
        with patch("win32com.client.makepy.GenerateFromTypeLibSpec") as generate:
            self.assertIs(cu.get_typed_module(),self.module)
            generate.assert_called_once_with(os.path.join("C:/SW","sldworks.tlb"),bForDemand=0)

    def test_makepy_no_module(self):
        self.ensure.return_value = None
        with patch("win32com.client.makepy.GenerateFromTypeLibSpec"):
            self.assertIsNone(cu.get_typed_module())
        self.assertIn("EnsureModule returned None",cu._typed_module_error)

    def test_makepy_exception(self):
        self.ensure.return_value = None
        with patch("win32com.client.makepy.GenerateFromTypeLibSpec",side_effect=RuntimeError("makepy")):
            self.assertIsNone(cu.get_typed_module())
        self.assertEqual(cu._typed_module_error,"makepy")

    def test_constants_initialization(self):
        self.assertIs(cu.get_constants_module(),self.module)
        self.load.assert_called_once_with(os.path.join("C:/SW","swconst.tlb"))
        self.ensure.assert_called_once_with("guid",0,34,5)

    def test_constants_cache(self):
        self.assertIs(cu.get_constants_module(),cu.get_constants_module(retry=True))
        self.load.assert_called_once()

    def test_constants_fallback(self):
        self.find.side_effect = RuntimeError("registry")
        self.assertIs(cu.get_constants_module(),self.module)
        self.assertTrue(self.load.call_args.args[0].endswith("swconst.tlb"))

    def test_constants_missing(self):
        self.exists.return_value = False
        self.assertIsNone(cu.get_constants_module())
        self.assertIn("not found",cu._constants_module_error)

    def test_constants_no_module(self):
        self.ensure.return_value = None
        self.assertIsNone(cu.get_constants_module())
        self.assertIn("Could not generate",cu._constants_module_error)

    def test_constants_failure_cached(self):
        self.load.side_effect = RuntimeError("temporary")
        self.assertIsNone(cu.get_constants_module())
        self.assertIsNone(cu.get_constants_module())
        self.load.assert_called_once()

    def test_constants_retry(self):
        self.load.side_effect = [RuntimeError("temporary"),self.load.return_value]
        self.assertIsNone(cu.get_constants_module())
        self.assertIs(cu.get_constants_module(retry=True),self.module)
        self.assertIsNone(cu._constants_module_error)

    def test_constants_retry_failure(self):
        self.load.side_effect = [RuntimeError("first"),RuntimeError("second")]
        self.assertIsNone(cu.get_constants_module())
        self.assertIsNone(cu.get_constants_module(retry=True))
        self.assertEqual(cu._constants_module_error,"second")

    def test_constant_resolution(self):
        with patch.object(cu.win32com.client,"constants",NS(TestConstant="42")):
            self.assertEqual(cu.resolve_solidworks_constant("TestConstant"),42)

    def test_constant_missing(self):
        with patch.object(cu.win32com.client,"constants",NS()):
            with self.assertRaises(LookupError):
                cu.resolve_solidworks_constant("MissingConstant")

    def test_typed_concurrent(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _:cu.get_typed_module(),range(32)))
        self.assertTrue(all(r is self.module for r in results))
        self.load.assert_called_once()

    def test_constants_concurrent(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _:cu.get_constants_module(),range(32)))
        self.assertTrue(all(r is self.module for r in results))
        self.load.assert_called_once()

    def test_adapter_delegation(self):
        adapter = cu.ComAdapter()
        with patch.object(cu,"typed",return_value="typed") as typed:
            self.assertEqual(adapter.typed("obj","IFoo"),"typed")
            typed.assert_called_once_with("obj","IFoo")
        for name,args in [("null_dispatch",()),("out_i4",(5,)),("array_r8",([1,2],))]:
            with self.subTest(name=name), patch.object(cu,name,return_value="variant") as helper:
                self.assertEqual(getattr(adapter,name)(*args),"variant")
                helper.assert_called_once_with(*args)

    def test_typed_none(self):
        self.assertIsNone(cu.typed(None,"IFoo"))
        self.load.assert_not_called()

    def test_modeler_unavailable(self):
        with patch.object(cu,"typed",return_value=None):
            self.assertIsNone(cu.get_modeler(object()))


    def test_cache_rechecked_after_lock_acquisition(self):
        from contextlib import contextmanager
        for prefix, getter in (("typed", cu.get_typed_module),
                               ("constants", cu.get_constants_module)):
            for failed in (False, True):
                with self.subTest(prefix=prefix, failed=failed):
                    module_name = "_" + prefix + "_module"
                    error_name = module_name + "_error"
                    @contextmanager
                    def acquired():
                        setattr(cu, module_name, None if failed else self.module)
                        setattr(cu, error_name, "other initializer failed" if failed else None)
                        yield
                    with patch.object(cu, module_name, None), patch.object(
                            cu, error_name, None), patch.object(
                            cu, module_name + "_lock", acquired()):
                        self.assertIs(getter(), None if failed else self.module)
                        self.assertEqual(getattr(cu, error_name),
                                         "other initializer failed" if failed else None)
        self.load.assert_not_called()
        self.ensure.assert_not_called()

    def test_constants_fallback_without_discovered_executable(self):
        self.find.return_value = None
        self.assertIs(cu.get_constants_module(), self.module)
        self.load.assert_called_once_with(
            r"C:\Program Files\SOLIDWORKS Corp\SOLIDWORKS\swconst.tlb")

    def test_missing_selection_data(self):
        doc = NS(SelectionManager=NS(CreateSelectData=lambda: None))
        self.assertIsNone(cu.create_select_data(doc, 32))

    def test_owner_chain_respects_depth_limit(self):
        gui = NS(GetWindow=Mock(side_effect=lambda hwnd, flag: hwnd + 1))
        self.assertEqual(cu._window_owner_chain(100, gui, limit=3),
                         [101, 102, 103])
        self.assertEqual(gui.GetWindow.call_count, 3)
        gui.GetWindow.reset_mock()
        self.assertEqual(cu._window_owner_chain(100, gui, limit=0), [])
        gui.GetWindow.assert_not_called()
