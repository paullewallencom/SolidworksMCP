"""Read-only body enumeration regression tests using existing COM fakes."""
import unittest
from unittest.mock import patch

from test_v6 import FakeBody, FakeSolidDoc, FakeSolidAutomation


class EnumerationBody(FakeBody):
    def __init__(self, name="Body1", face_count=6, visible=True,
                 bbox=(0.0, 0.0, 0.0, 0.02, 0.02, 0.64)):
        super().__init__(name, face_count)
        self.Visible = visible
        self.bbox = bbox

    def GetBodyBox(self):
        return self.bbox


class EnumerationDoc(FakeSolidDoc):
    def __init__(self, bodies=None, doc_type=1):
        super().__init__()
        self.bodies = list(bodies or [])
        self.doc_type = doc_type
        self.enumeration_calls = []

    def GetType(self):
        return self.doc_type

    def GetBodies2(self, body_type, visible_only):
        self.enumeration_calls.append((body_type, visible_only))
        return [b for b in self.bodies if not visible_only or b.Visible]


class BodyEnumerationTests(unittest.TestCase):
    def make_automation(self, bodies=None, doc_type=1):
        doc = EnumerationDoc(bodies, doc_type)
        return FakeSolidAutomation(doc), doc

    def test_empty_part(self):
        sw, doc = self.make_automation()
        result = sw.list_bodies(unit="mm")
        self.assertTrue(result["success"])
        self.assertEqual(result["data"]["count"], 0)
        self.assertEqual(result["data"]["bodies"], [])

    def test_single_body(self):
        sw, doc = self.make_automation([EnumerationBody("Rail", 27)])
        result = sw.list_bodies(unit="mm")
        self.assertTrue(result["success"])
        self.assertEqual(result["data"]["count"], 1)
        body = result["data"]["bodies"][0]
        self.assertEqual(body["name"], "Rail")
        self.assertEqual(body["face_count"], 27)
        self.assertTrue(body["visible"])

    def test_multiple_bodies(self):
        sw, doc = self.make_automation([
            EnumerationBody("Rail1", 27), EnumerationBody("Rail2", 27),
            EnumerationBody("Plate", 6)])
        result = sw.list_bodies(unit="mm")
        self.assertTrue(result["success"])
        self.assertEqual(result["data"]["count"], 3)
        self.assertEqual({b["name"] for b in result["data"]["bodies"]},
                         {"Rail1", "Rail2", "Plate"})

    def test_include_hidden_bodies(self):
        sw, doc = self.make_automation([
            EnumerationBody("Visible"), EnumerationBody("Hidden", visible=False)])
        result = sw.list_bodies(include_hidden=True, unit="mm")
        self.assertTrue(result["success"])
        self.assertEqual(result["data"]["count"], 2)
        self.assertEqual(doc.enumeration_calls, [(0, False)])
        bodies = {b["name"]: b for b in result["data"]["bodies"]}
        self.assertFalse(bodies["Hidden"]["visible"])

    def test_exclude_hidden_bodies(self):
        sw, doc = self.make_automation([
            EnumerationBody("Visible"), EnumerationBody("Hidden", visible=False)])
        result = sw.list_bodies(include_hidden=False, unit="mm")
        self.assertTrue(result["success"])
        self.assertEqual(result["data"]["count"], 1)
        self.assertEqual(doc.enumeration_calls, [(0, True)])
        self.assertEqual(result["data"]["bodies"][0]["name"], "Visible")

    def test_bounding_box_millimeters(self):
        sw, doc = self.make_automation([EnumerationBody(
            bbox=(-0.25, -0.32, 0.347, 0.25, 0.32, 0.367))])
        result = sw.list_bodies(unit="mm")
        self.assertTrue(result["success"])
        self.assertEqual(result["data"]["bbox_unit"], "mm")
        bbox = result["data"]["bodies"][0]["bbox"]
        self.assertEqual(bbox["min"], [-250, -320, 347])
        self.assertEqual(bbox["max"], [250, 320, 367])

    def test_bounding_box_meters(self):
        sw, doc = self.make_automation([EnumerationBody()])
        result = sw.list_bodies(unit="m")
        self.assertTrue(result["success"])
        self.assertEqual(result["data"]["bbox_unit"], "m")
        self.assertEqual(result["data"]["bodies"][0]["bbox"]["max"],
                         [0.02, 0.02, 0.64])

    def test_missing_bounding_box(self):
        sw, doc = self.make_automation([EnumerationBody(bbox=None)])
        result = sw.list_bodies(unit="mm")
        self.assertTrue(result["success"])
        self.assertIsNone(result["data"]["bodies"][0]["bbox"])

    def test_invalid_document_type(self):
        sw, doc = self.make_automation(doc_type=2)
        result = sw.list_bodies(unit="mm")
        self.assertFalse(result["success"])
        self.assertEqual(doc.enumeration_calls, [])

    def test_enumeration_com_failure(self):
        sw, doc = self.make_automation()
        with patch.object(doc, "GetBodies2", side_effect=RuntimeError("COM failure")):
            result = sw.list_bodies(unit="mm")
        # Characterization only: current code masks enumeration errors.
        self.assertTrue(result["success"])
        self.assertEqual(result["data"]["count"], 0)

    def test_face_count_failure(self):
        body = EnumerationBody()
        sw, doc = self.make_automation([body])
        def fail():
            raise RuntimeError("COM failure")
        # Use a real function: com_get distinguishes methods from properties.
        with patch.object(body, "GetFaceCount", new=fail):
            result = sw.list_bodies(unit="mm")
        self.assertTrue(result["success"])
        self.assertIsNone(result["data"]["bodies"][0]["face_count"])

    def test_no_active_document(self):
        sw, doc = self.make_automation()
        error = sw._result(False, "No active document")
        with patch.object(sw, "get_active_doc", return_value=(None, error)):
            result = sw.list_bodies(unit="mm")
        self.assertFalse(result["success"])
        self.assertEqual(result, error)

    def test_single_enumeration_per_direct_call(self):
        sw, doc = self.make_automation([EnumerationBody("Rail1"),
                                        EnumerationBody("Rail2")])
        result = sw.list_bodies(unit="mm")
        self.assertTrue(result["success"])
        self.assertEqual(len(doc.enumeration_calls), 1)


if __name__ == "__main__":
    unittest.main()
