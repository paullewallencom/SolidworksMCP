"""Regression tests for dimensional conversion and formatting."""
import unittest
from solidworks_mcp.utils import units


class UnitConversionGuards(unittest.TestCase):
    def test_enum_and_normalized_aliases(self):
        converter = units.UnitConverter(units.Unit.INCH)
        self.assertIs(converter.default_unit, units.Unit.INCH)
        self.assertAlmostEqual(converter.to_meters(2), .0508)
        self.assertAlmostEqual(converter.to_meters(2, "  FEET "), .6096)

    def test_unknown_default_fallback(self):
        with self.assertLogs(units.__name__, level="WARNING"):
            converter = units.UnitConverter("unknown")
            converter.default_unit = 123
        self.assertIs(converter.default_unit, units.Unit.MILLIMETER)
        self.assertAlmostEqual(converter.to_meters(10), .01)

    def test_explicit_invalid_units(self):
        converter = units.UnitConverter()
        for invalid in ("unknown", 123):
            with self.subTest(unit=invalid):
                with self.assertRaises(ValueError):
                    converter.to_meters(1, invalid)
                with self.assertRaises(ValueError):
                    converter.from_meters(1, invalid)

    def test_cross_unit_conversion(self):
        converter = units.UnitConverter()
        for source, factor in (("m", 1), ("mm", .001), ("cm", .01),
                               ("inch", .0254), ("ft", .3048)):
            with self.subTest(source=source):
                self.assertAlmostEqual(converter.convert(-2, source, "mm"), -2000 * factor)
                self.assertAlmostEqual(converter.convert(2 * factor, "m", source), 2)

    def test_dimension_formatting(self):
        converter = units.UnitConverter("mm")
        self.assertEqual(converter.format_dimension(.0254), "25.40mm")
        self.assertEqual(converter.format_dimension(.0254, "in", 3), "1.000inch")
        with self.assertLogs(units.__name__, level="WARNING"):
            with self.assertRaises(ValueError):
                converter.format_dimension(.0254, "unknown")

    def test_convenience_functions(self):
        for function, value, expected in (
            (units.mm, 50, .05), (units.cm, 5, .05),
            (units.inch, 2, .0508), (units.ft, 2, .6096),
            (units.to_mm, .05, 50), (units.to_inch, .0508, 2),
        ):
            with self.subTest(function=function.__name__):
                self.assertAlmostEqual(function(value), expected)

    def test_global_default_restored(self):
        converter = units.get_converter()
        original = converter.default_unit
        self.addCleanup(setattr, converter, "default_unit", original)
        units.set_default_unit("cm")
        self.assertIs(units.get_converter(), converter)
        self.assertIs(converter.default_unit, units.Unit.CENTIMETER)
        self.assertAlmostEqual(converter.to_meters(2), .02)
        self.assertAlmostEqual(converter.from_meters(.02), 2)

    def test_nonfinite_input_rejected(self):
        converter = units.UnitConverter()
        for value in (float("nan"), float("inf"), -float("inf")):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "finite"):
                    converter.to_meters(value)
