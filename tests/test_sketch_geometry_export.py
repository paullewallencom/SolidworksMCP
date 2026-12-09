"""Check the geometry and metadata delivered by the public sketch exporter."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from test_v6 import FakeAutomation, FakeDimension, FakeDisplayDimension, FakeSegment


class SketchGeometryExportTests(unittest.TestCase):
    def setUp(self):
        self.sw = FakeAutomation()
        self.doc = self.sw.doc
        self.sketch = self.doc.sketch
        self.line = FakeSegment((0.001, 0.002), (0.003, 0.004))
        self.sketch.segments = [self.line]

    def export(self, include=None, output=None):
        result = self.sw.export_sketch_geometry(
            self.doc.feature.Name, unit="mm", include=include,
            output=output if output is not None else {"mode": "inline"})
        self.assertTrue(result["success"], result)
        return result["data"]

    def test_filtered_construction_geometry_does_not_expand_bounds(self):
        guide = FakeSegment((-0.2, -0.3), (0.2, 0.3))
        guide.ConstructionGeometry = True
        self.sketch.segments.append(guide)
        summary = self.export(include={"construction": False})
        self.assertEqual(summary["entity_count"], 1)
        self.assertEqual(summary["entity_types"], {"line": 1})
        self.assertEqual(summary["sketch"]["bbox"], {"min": [1, 2], "max": [3, 4]})
        self.assertEqual(self.export()["sketch"]["bbox"], {"min": [-200, -300], "max": [200, 300]})

    def test_ids_survive_reordering_for_registered_geometry(self):
        other = FakeSegment((0, 0), (0.001, 0))
        pid = self.sw._persist(self.doc, self.line)
        self.assertTrue(pid)
        registered = {"rail_edge": {"persistent_id": pid}}
        with patch.object(self.sw._runtime, "get_entities", return_value=registered):
            for index, order in enumerate(([self.line, other], [other, self.line])):
                self.sketch.segments = order
                entities = self.export()["geometry"]["entities"]
                self.assertEqual(entities[index]["id"], "rail_edge")
                self.assertEqual(entities[index]["persistent_id"], pid)
                self.assertEqual(entities[1 - index]["id"], f"seg_{2 - index:03d}")

    def test_dimension_relation_and_equation_export(self):
        dim = FakeDimension("D1@Sketch1")
        dim.SystemValue = 0.0254
        display = FakeDisplayDimension(dim)
        self.doc.feature.GetFirstDisplayDimension = lambda: display
        self.doc.feature.GetNextDisplayDimension = lambda previous: None
        self.sketch.relations = [SimpleNamespace(GetRelationType=7, GetStatus=3)]
        equations = ['"D1@Sketch1" = 25.4', '"D1@Other" = 2']
        self.doc.GetEquationMgr = lambda: SimpleNamespace(
            GetCount=2, Equation=lambda i: equations[i], Value=lambda i: [25.4, 2][i],
            GlobalVariable=lambda i: False)
        data = self.export()
        geo = data["geometry"]
        self.assertEqual(geo["dimensions"], [{"name": "D1@Sketch1", "system_value_m": 0.0254,
                                              "value": 25.4, "unit": "mm", "driven_state": 2}])
        self.assertEqual(geo["relations"], [{"id": "rel_001", "type": 7, "status": 3}])
        self.assertEqual(geo["equations"], [{"index": 0, "equation": equations[0],
                                            "value": 25.4, "global_variable": False}])
        self.assertEqual(self.export(include={"all_equations": True})["equation_count"], 2)
        omitted = self.export(include={"relations": False, "dimensions": False, "equations": False})
        for key in ("relations", "dimensions", "equations"):
            self.assertEqual(omitted["geometry"][key], [])

    def test_summary_file_preserves_plane_transform_configuration_and_precision(self):
        self.doc.feature.GetParents = lambda: [
            SimpleNamespace(Name="Profile", GetTypeName2="Boss"),
            SimpleNamespace(Name="Top", GetTypeName2="RefPlane")]
        self.doc.ConfigurationManager = SimpleNamespace(ActiveConfiguration=SimpleNamespace(Name="Rover"))
        transform = [1, 0, 0, 0, 1, 0, 0, 0, 1, 0.12345, 0, 0, 1, 0, 0, 0]
        self.sketch.ModelToSketchTransform = SimpleNamespace(ArrayData=transform)
        with tempfile.TemporaryDirectory() as root:
            path = str(Path(root) / "geometry.json")
            data = self.export(output={"path": path, "mode": "summary", "numeric_precision": 3})
            stored = json.loads(Path(path).read_text(encoding="utf-8"))
        self.assertNotIn("geometry", data)
        self.assertEqual(data["path"], path)
        self.assertEqual(stored["sketch"], data["sketch"])
        self.assertEqual(stored["sketch"]["plane"], "Top")
        self.assertEqual(stored["sketch"]["model_to_sketch_transform"], transform[:9] + [0.123] + transform[10:])
        self.assertEqual(stored["document"]["configuration"], "Rover")
        self.assertEqual(len(stored["entities"]), data["entity_count"])

    def test_expired_deadline_preserves_existing_export(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "existing.json"
            path.write_bytes(b"previous export")
            with self.assertRaises(TimeoutError):
                self.export(include={"deadline_monotonic": 0}, output={"path": str(path)})
            self.assertEqual(path.read_bytes(), b"previous export")

    def test_unmatched_bulk_spline_records_are_rejected(self):
        with patch.object(self.sw, "_bulk_spline_records", return_value=[{"unused": True}]):
            with self.assertRaisesRegex(RuntimeError, "unmatched records"):
                self.export(include={"spline_export_mode": "bulk_exact_nurbs"})
