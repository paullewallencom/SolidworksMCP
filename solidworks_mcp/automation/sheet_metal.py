"""
SolidWorks Sheet Metal Operations
----------------------------------
Sheet metal is the one part discipline whose deliverable is not the solid
but the flat pattern: the DXF a laser or turret needs. This module covers
the round trip - build or convert a sheet metal body, add flanges, flatten
it, and export the flat pattern.

Two ways in:
- create_base_flange thickens a sketch into a new sheet metal body;
- convert_to_sheet_metal turns an existing solid (typically imported
  geometry) into one, letting SolidWorks find the bends.

The flat pattern itself is not a mode, it is a feature: SolidWorks keeps a
suppressed 'Flat-Pattern' feature at the end of the tree and unsuppressing
it flattens the model. set_flat_pattern does exactly that, and finds the
feature by its type name rather than its displayed name, which is
localized.

API values verified against the type library:
- swSheetMetalReliefRectangular = 1 .. swSheetMetalReliefTearBend = 5;
- swFlangePositionTypeMaterialInside = 1 .. BendTangent = 6;
- swInsertEdgeFlange* option bits 1..128;
- swExportFlatPatternOption_RemoveBends = 1;
- swSuppressFeature = 0 / swUnSuppressFeature = 1, swThisConfiguration = 1.
"""

import logging
import math
import os
import traceback
from typing import Any, Dict, List, Optional

from ..constants import SwErrors, SwSelectTypeCode
from .com_utils import (array_dispatch, com_get, normalize, null_dispatch,
                        select_by_id2, select_by_ray, typed)

logger = logging.getLogger(__name__)

# swSheetMetalReliefTypes_e
RELIEF_TYPES = {
    "rectangular": 1,
    "tear": 2,
    "obround": 3,
    "none": 4,
    "tear_bend": 5,
}
RELIEF_NAMES = {v: k for k, v in RELIEF_TYPES.items()}

# swThickenDirection_e
THICKEN_DIRECTIONS = {"side1": 0, "side2": 1, "both": 2}

# swFlangePositionType_e
FLANGE_POSITIONS = {
    "material_inside": 1,
    "material_outside": 2,
    "bend_outside": 3,
    "bend_center_line": 4,
    "bend_sharp": 5,
    "bend_tangent": 6,
}

# swFlangeDimType_e - where the flange length is measured from
FLANGE_DIM_TYPES = {
    "outer_virtual_sharp": 1,
    "inner_virtual_sharp": 2,
    "bend_tangent_arc": 3,
}

# swSheetMetalOverlapTypes_e
OVERLAP_TYPES = {"open_butt": 0, "overlap": 1, "underlap": 2}

# swInsertEdgeFlange*_e option bits
EDGE_FLANGE_USE_DEFAULT_RADIUS = 1
EDGE_FLANGE_FLIP_DIR = 2
EDGE_FLANGE_DO_OFFSET = 4
EDGE_FLANGE_REVERSE_OFFSET_DIR = 8
EDGE_FLANGE_TEAR_CLIP = 16
EDGE_FLANGE_TRIM_SIDE_BEND = 32
EDGE_FLANGE_USE_RELIEF_RATIO = 64
EDGE_FLANGE_USE_DEFAULT_RELIEF = 128

# swExportFlatPatternOption_e
EXPORT_FLAT_NONE = 0
EXPORT_FLAT_REMOVE_BENDS = 1

# swEndConditions_e
END_BLIND = 0

# swFeatureSuppressionAction_e / swInConfigurationOpts_e
SUPPRESS_FEATURE = 0
UNSUPPRESS_FEATURE = 1
THIS_CONFIGURATION = 1

# IFeature.GetTypeName2 values. These are the API type names, which stay
# English on a localized SolidWorks; the displayed names do not.
FLAT_PATTERN_TYPE = "FlatPattern"
SHEET_METAL_TYPE = "SheetMetal"

FLAT_PATTERN_EXTENSIONS = (".dxf", ".dwg")


class SheetMetalOperations:
    """
    Mixin: sheet metal bodies, flanges, flat pattern and DXF export.

    Relies on the combined automation class for get_active_doc,
    ensure_features_not_frozen, _result, _units, _typed_fm, _total_faces,
    _get_solid_bodies, _require_part, _walk_features, _find_feature,
    _close_active_sketch, _select_face and _verify_and_finish.
    """

    # ========================================================================
    # Shared helpers
    # ========================================================================

    def _sheet_metal_features(self, doc) -> List[Any]:
        """
        The sheet metal definition features of the part.

        GetSheetMetalFolder is the reliable route: a part can hold several
        sheet metal bodies, each with its own definition feature, and the
        folder is what groups them.
        """
        features = []
        try:
            fm = self._typed_fm(doc)
            folder = com_get(fm, "GetSheetMetalFolder", default=None)
            if folder is not None:
                features = list(com_get(folder, "GetSheetMetals",
                                        default=None) or [])
        except Exception as exc:
            logger.debug(f"GetSheetMetalFolder failed: {exc}")
        if features:
            return features
        # Fall back to walking the tree when the folder is unavailable.
        return [f for f in self._walk_features(doc)
                if com_get(f, "GetTypeName2", default="") == SHEET_METAL_TYPE]

    def _flat_pattern_feature(self, doc):
        """The Flat-Pattern feature, by API type name rather than by label."""
        for feature in self._walk_features(doc):
            if com_get(feature, "GetTypeName2",
                       default="") == FLAT_PATTERN_TYPE:
                return feature
        return None

    def _is_sheet_metal(self, doc) -> bool:
        """True when any solid body of the part is a sheet metal body."""
        for body in self._get_solid_bodies(doc):
            if bool(com_get(body, "IsSheetMetal", default=False)):
                return True
        return bool(self._sheet_metal_features(doc))

    def _require_sheet_metal(self):
        """Get the active part and ensure it holds sheet metal."""
        doc, err = self._require_part()
        if err:
            return None, err
        if not self._is_sheet_metal(doc):
            return None, self._result(False,
                "The active part is not a sheet metal part. Use "
                "create_base_flange or convert_to_sheet_metal first.",
                SwErrors.swInvalidInput)
        return doc, None

    def _sheet_metal_definition(self, feature) -> Dict:
        """Thickness, radius and relief of one sheet metal feature."""
        info = {"feature": com_get(feature, "Name", default=None)}
        definition = com_get(feature, "GetDefinition", default=None)
        if definition is None:
            return info
        definition = typed(definition, "ISheetMetalFeatureData") or definition
        for key, member in (("thickness_m", "Thickness"),
                            ("bend_radius_m", "BendRadius"),
                            ("k_factor", "KFactor"),
                            ("relief_ratio", "ReliefRatio")):
            value = com_get(definition, member, default=None)
            try:
                info[key] = float(value)
            except (TypeError, ValueError):
                info[key] = None
        relief = com_get(definition, "AutoReliefType", default=None)
        info["relief_type"] = RELIEF_NAMES.get(relief, relief)
        return info

    def _selected_objects(self, doc, mark=-1) -> List[Any]:
        """Every currently selected object, in selection order."""
        sel_mgr = com_get(doc, "SelectionManager", default=None)
        if sel_mgr is None:
            return []
        count = com_get(sel_mgr, "GetSelectedObjectCount2", int(mark),
                        default=0) or 0
        objects = []
        for index in range(1, int(count) + 1):
            entity = com_get(sel_mgr, "GetSelectedObject6", index, int(mark),
                             default=None)
            if entity is not None:
                objects.append(entity)
        return objects

    def _select_entities(self, doc, entities, default_type, mark=0,
                         append=False, unit=None):
        """
        Select faces or edges given as names or as rays.

        Returns (descriptions, missing). Each entity is either a name string,
        {"name": ..., "select_type": ...}, or {"ray": {"origin", "direction"}}.
        """
        described, missing = [], []
        for index, entity in enumerate(entities or []):
            if isinstance(entity, str):
                entity = {"name": entity}
            if not isinstance(entity, dict):
                missing.append(entity)
                continue
            first = append or index > 0
            ray = entity.get("ray")
            if ray and default_type == "FACE":
                ok, detail = self._select_face(doc, face_ray=ray, mark=mark,
                                               append=first, unit=unit)
            elif ray:
                ok, detail = self._select_by_ray_typed(
                    doc, ray, SwSelectTypeCode.swSelEDGES, mark, first, unit)
            else:
                name = entity.get("name")
                select_type = entity.get("select_type") or default_type
                ok = select_by_id2(doc, name, select_type, append=first,
                                   mark=mark)
                detail = {"name": name, "select_type": select_type}
            detail = dict(detail or {})
            detail["selected"] = bool(ok)
            detail["mark"] = mark
            described.append(detail)
            if not ok:
                missing.append(detail)
        return described, missing

    def _select_by_ray_typed(self, doc, ray, sel_code, mark, append, unit):
        """Select an entity of one type under a ray, as _select_face does."""
        try:
            origin_m = tuple(self._units.to_meters(c, unit)
                             for c in ray["origin"])
            radius_m = self._units.to_meters(ray.get("radius", 0.01), unit)
            ok = select_by_ray(doc, origin_m, normalize(ray["direction"]),
                               sel_type=int(sel_code), radius_m=radius_m,
                               append=append, mark=mark)
        except Exception as exc:
            logger.debug(f"edge ray selection failed: {exc}")
            return False, {"ray": ray, "error": str(exc)}
        return ok, {"ray": ray}

    # ========================================================================
    # Creating sheet metal
    # ========================================================================

    def create_base_flange(self, thickness: float, bend_radius: float = 1.0,
                           depth: float = 0.0, sketch: str = None,
                           direction: str = "side1",
                           reverse_direction: bool = False,
                           relief_type: str = "rectangular",
                           relief_ratio: float = 0.5,
                           merge: bool = True, feature_name: str = None,
                           auto_verify: bool = True,
                           unit: str = None) -> Dict:
        """
        Thicken a sketch into a sheet metal body (base flange / tab).

        A closed profile becomes a flat tab and ignores depth. An open
        profile is swept along depth, so an L or U shaped sketch becomes a
        bent part in one step - that is the usual way to start.

        Args:
            thickness: Material thickness in user units
            bend_radius: Inside bend radius
            depth: Flange width for an open profile; ignored for a closed one
            sketch: Profile sketch; the last sketch in the tree when omitted
            direction: Which side of the sketch to thicken - side1, side2 or
                both
            reverse_direction: Flip the extrusion direction of an open profile
            relief_type: rectangular, tear, obround, none or tear_bend
            relief_ratio: Auto relief size as a ratio of thickness
        """
        try:
            doc, err = self._require_part()
            if err:
                return err
            self.ensure_features_not_frozen(doc)

            if float(thickness) <= 0:
                return self._result(False, "thickness must be greater than 0",
                                    SwErrors.swInvalidInput)
            side = (direction or "side1").strip().lower()
            if side not in THICKEN_DIRECTIONS:
                return self._result(False,
                    f"Unknown direction '{direction}'. "
                    f"Supported: {sorted(THICKEN_DIRECTIONS)}",
                    SwErrors.swInvalidInput)
            relief = (relief_type or "rectangular").strip().lower()
            if relief not in RELIEF_TYPES:
                return self._result(False,
                    f"Unknown relief_type '{relief_type}'. "
                    f"Supported: {sorted(RELIEF_TYPES)}",
                    SwErrors.swInvalidInput)

            self._close_active_sketch(doc)
            doc.ClearSelection2(True)

            profile = sketch or self._find_last_sketch(doc)
            if not profile:
                return self._result(False,
                    "No profile sketch found. Draw one first, or pass sketch.",
                    SwErrors.swSelectionError)
            if not select_by_id2(doc, profile, "SKETCH"):
                return self._result(False,
                    f"Could not select the profile sketch '{profile}'",
                    SwErrors.swSelectionError, {"sketch": profile})

            bodies_before = len(self._get_solid_bodies(doc))
            faces_before = self._total_faces(doc)

            fm = self._typed_fm(doc)
            feature = fm.InsertSheetMetalBaseFlange2(
                self._units.to_meters(thickness, unit),
                THICKEN_DIRECTIONS[side],
                self._units.to_meters(bend_radius, unit),
                self._units.to_meters(depth or 0.0, unit),
                0.0,                       # ExtrudeDist2
                bool(reverse_direction),
                END_BLIND, END_BLIND,
                0,                         # DirToUse: first direction
                null_dispatch(),           # PCBA: no custom bend allowance
                relief == "rectangular",   # UseDefaultRelief
                RELIEF_TYPES[relief],
                0.0, 0.0,                  # ReliefWidth / ReliefDepth
                float(relief_ratio), True,
                bool(merge), False, True)

            return self._verify_and_finish(
                doc, feature, "Base flange", bodies_before,
                extra={"sketch": profile, "thickness": thickness,
                       "bend_radius": bend_radius, "depth": depth,
                       "relief_type": relief},
                feature_name=feature_name, auto_verify=auto_verify,
                total_faces_before=faces_before)
        except Exception as e:
            logger.error(f"create_base_flange error: {e}\n"
                         f"{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def convert_to_sheet_metal(self, thickness: float,
                               fixed_face: Any = None,
                               bend_radius: float = 1.0,
                               gap: float = 0.5,
                               bend_edges: List[Any] = None,
                               relief_type: str = "rectangular",
                               relief_ratio: float = 0.5,
                               overlap: str = "open_butt",
                               overlap_ratio: float = 0.5,
                               reverse_thickness: bool = False,
                               keep_body: bool = False,
                               feature_name: str = None,
                               auto_verify: bool = True,
                               unit: str = None) -> Dict:
        """
        Convert an existing solid into a sheet metal body.

        This is the route for imported geometry: a STEP of a bent bracket is
        a plain solid with no bend information, and nothing downstream - flat
        pattern, DXF, cost - works until it is converted.

        SolidWorks finds the bends itself when bend_edges is omitted, which
        is what makes the tool usable on geometry whose edges have no names.

        Args:
            thickness: Wall thickness to give the shell, in user units
            fixed_face: The face that stays put when flattening, as a name or
                {"ray": {"origin": [x,y,z], "direction": [x,y,z]}}
            bend_radius: Inside bend radius
            gap: Rip gap between the walls that get separated
            bend_edges: Edges to bend, if SolidWorks should not find them
            relief_type: rectangular, tear, obround, none or tear_bend
            overlap: Corner treatment - open_butt, overlap or underlap
            keep_body: Keep the original solid alongside the sheet metal body
        """
        try:
            doc, err = self._require_part()
            if err:
                return err
            self.ensure_features_not_frozen(doc)

            if float(thickness) <= 0:
                return self._result(False, "thickness must be greater than 0",
                                    SwErrors.swInvalidInput)
            relief = (relief_type or "rectangular").strip().lower()
            if relief not in RELIEF_TYPES:
                return self._result(False,
                    f"Unknown relief_type '{relief_type}'. "
                    f"Supported: {sorted(RELIEF_TYPES)}",
                    SwErrors.swInvalidInput)
            lap = (overlap or "open_butt").strip().lower()
            if lap not in OVERLAP_TYPES:
                return self._result(False,
                    f"Unknown overlap '{overlap}'. "
                    f"Supported: {sorted(OVERLAP_TYPES)}",
                    SwErrors.swInvalidInput)
            if not fixed_face:
                return self._result(False,
                    "fixed_face is required: the face that stays put when "
                    "the part is flattened", SwErrors.swInvalidInput)

            self._close_active_sketch(doc)
            doc.ClearSelection2(True)

            faces, missing = self._select_entities(doc, [fixed_face], "FACE",
                                                   mark=1, unit=unit)
            if missing:
                return self._result(False,
                    "Could not select the fixed face",
                    SwErrors.swSelectionError, {"fixed_face": faces})

            edges = []
            if bend_edges:
                edges, edge_missing = self._select_entities(
                    doc, bend_edges, "EDGE", mark=2, append=True, unit=unit)
                if edge_missing:
                    return self._result(False,
                        f"Could not select {len(edge_missing)} bend edge(s)",
                        SwErrors.swSelectionError, {"bend_edges": edges})

            bodies_before = len(self._get_solid_bodies(doc))
            faces_before = self._total_faces(doc)

            fm = self._typed_fm(doc)
            feature = fm.InsertConvertToSheetMetal2(
                self._units.to_meters(thickness, unit),
                bool(reverse_thickness),
                not bend_edges,            # FindBends
                self._units.to_meters(bend_radius, unit),
                self._units.to_meters(gap, unit),
                RELIEF_TYPES[relief], float(relief_ratio),
                OVERLAP_TYPES[lap], float(overlap_ratio),
                bool(keep_body))

            result = self._verify_and_finish(
                doc, feature, "Convert to sheet metal", bodies_before,
                extra={"thickness": thickness, "bend_radius": bend_radius,
                       "fixed_face": faces, "bend_edges": edges,
                       "found_bends_automatically": not bend_edges,
                       "relief_type": relief, "overlap": lap},
                feature_name=feature_name, auto_verify=auto_verify,
                total_faces_before=faces_before)
            if result["success"]:
                result["data"]["is_sheet_metal"] = self._is_sheet_metal(doc)
            return result
        except Exception as e:
            logger.error(f"convert_to_sheet_metal error: {e}\n"
                         f"{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def create_edge_flange(self, edges: List[Any], length: float = 10.0,
                           angle: float = 90.0,
                           position: str = "material_inside",
                           bend_radius: float = None,
                           length_from: str = "outer_virtual_sharp",
                           flip: bool = False,
                           offset: float = 0.0,
                           trim_side_bends: bool = True,
                           relief_type: str = "rectangular",
                           relief_ratio: float = 0.5,
                           feature_name: str = None,
                           auto_verify: bool = True,
                           unit: str = None) -> Dict:
        """
        Bend a flange off one or more edges of a sheet metal body.

        The profile is left to SolidWorks, so the flange is defined by its
        length and angle rather than by a sketch. Several edges in one call
        become one feature, which is what keeps the tree readable on a box
        with four sides.

        Args:
            edges: Edges to flange, as names or
                {"ray": {"origin": [x,y,z], "direction": [x,y,z]}}
            length: Flange length in user units
            angle: Bend angle in degrees; 90 is a square flange
            position: Where the flange sits relative to the edge -
                material_inside, material_outside, bend_outside,
                bend_center_line, bend_sharp or bend_tangent
            bend_radius: Inside bend radius; the part default when omitted
            length_from: Where length is measured from -
                outer_virtual_sharp, inner_virtual_sharp or bend_tangent_arc
            flip: Bend the other way
            offset: Offset the flange along the edge
            trim_side_bends: Trim neighbouring bends that the flange runs into
        """
        try:
            doc, err = self._require_sheet_metal()
            if err:
                return err
            self.ensure_features_not_frozen(doc)

            if not edges:
                return self._result(False,
                    "edges is required: at least one edge to flange",
                    SwErrors.swInvalidInput)
            place = (position or "material_inside").strip().lower()
            if place not in FLANGE_POSITIONS:
                return self._result(False,
                    f"Unknown position '{position}'. "
                    f"Supported: {sorted(FLANGE_POSITIONS)}",
                    SwErrors.swInvalidInput)
            measure = (length_from or "outer_virtual_sharp").strip().lower()
            if measure not in FLANGE_DIM_TYPES:
                return self._result(False,
                    f"Unknown length_from '{length_from}'. "
                    f"Supported: {sorted(FLANGE_DIM_TYPES)}",
                    SwErrors.swInvalidInput)
            relief = (relief_type or "rectangular").strip().lower()
            if relief not in RELIEF_TYPES:
                return self._result(False,
                    f"Unknown relief_type '{relief_type}'. "
                    f"Supported: {sorted(RELIEF_TYPES)}",
                    SwErrors.swInvalidInput)

            self._close_active_sketch(doc)
            doc.ClearSelection2(True)

            described, missing = self._select_entities(doc, edges, "EDGE",
                                                       unit=unit)
            if missing:
                return self._result(False,
                    f"Could not select {len(missing)} of {len(edges)} edge(s)",
                    SwErrors.swSelectionError, {"edges": described})

            # InsertSheetMetalEdgeFlange2 takes the edges as an array of COM
            # objects, not as a selection, so the selection is only the way
            # to reach them.
            edge_objects = self._selected_objects(doc)
            if len(edge_objects) != len(edges):
                return self._result(False,
                    f"Selected {len(edge_objects)} object(s) for "
                    f"{len(edges)} edge(s); the picks may have landed on "
                    "faces rather than edges",
                    SwErrors.swSelectionError, {"edges": described})

            options = EDGE_FLANGE_USE_RELIEF_RATIO
            if bend_radius is None:
                options |= EDGE_FLANGE_USE_DEFAULT_RADIUS
            if flip:
                options |= EDGE_FLANGE_FLIP_DIR
            if offset:
                options |= EDGE_FLANGE_DO_OFFSET
            if trim_side_bends:
                options |= EDGE_FLANGE_TRIM_SIDE_BEND
            if relief == "rectangular":
                options |= EDGE_FLANGE_USE_DEFAULT_RELIEF

            bodies_before = len(self._get_solid_bodies(doc))
            faces_before = self._total_faces(doc)

            fm = self._typed_fm(doc)
            feature = fm.InsertSheetMetalEdgeFlange2(
                array_dispatch(edge_objects),
                null_dispatch(),           # SketchFeats: auto profile
                options,
                math.radians(float(angle)),
                self._units.to_meters(bend_radius or 0.0, unit),
                FLANGE_POSITIONS[place],
                self._units.to_meters(offset or 0.0, unit),
                RELIEF_TYPES[relief], float(relief_ratio),
                0.0, 0.0,                  # ReliefWidth / ReliefDepth
                FLANGE_DIM_TYPES[measure],
                null_dispatch())           # CustomBendAllowance

            result = self._verify_and_finish(
                doc, feature, "Edge flange", bodies_before,
                extra={"edges": described, "edge_count": len(edge_objects),
                       "length": length, "angle": angle, "position": place,
                       "length_from": measure},
                feature_name=feature_name, auto_verify=auto_verify,
                total_faces_before=faces_before)

            # The flange is created at its default length; the length the
            # caller asked for is a dimension on the new feature.
            if result["success"]:
                applied = self._set_flange_length(
                    doc, result["data"].get("feature_name"), length, unit)
                result["data"]["length_applied"] = applied
                if not applied:
                    result["message"] += (
                        " WARNING: the flange length could not be set; it "
                        "kept the default")
            return result
        except Exception as e:
            logger.error(f"create_edge_flange error: {e}\n"
                         f"{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def _set_flange_length(self, doc, feature_name, length, unit) -> bool:
        """Drive the flange length dimension, then confirm it took."""
        if not feature_name:
            return False
        wanted = self._units.to_meters(length, unit)
        for name in (f"D1@{feature_name}", f"D2@{feature_name}"):
            dimension = com_get(doc, "Parameter", name, default=None)
            if dimension is None:
                continue
            try:
                dimension.SystemValue = wanted
            except Exception as exc:
                logger.debug(f"setting {name} failed: {exc}")
                continue
            com_get(doc, "EditRebuild3", default=False)
            actual = com_get(dimension, "SystemValue", default=None)
            if actual is not None and abs(float(actual) - wanted) < 1e-9:
                return True
        return False

    # ========================================================================
    # Flat pattern
    # ========================================================================

    def set_flat_pattern(self, flatten: bool = True) -> Dict:
        """
        Flatten or fold the sheet metal part.

        The flat pattern is a suppressed feature at the end of the tree, so
        flattening is unsuppressing it. Nothing about the folded model is
        lost either way.

        Args:
            flatten: True flattens, False folds the part back up
        """
        try:
            doc, err = self._require_sheet_metal()
            if err:
                return err

            feature = self._flat_pattern_feature(doc)
            if feature is None:
                return self._result(False,
                    "The part has no flat pattern feature. A sheet metal "
                    "body built from a converted solid may need a rebuild "
                    "first.", SwErrors.swFeatureError)

            name = com_get(feature, "Name", default=FLAT_PATTERN_TYPE)
            before = bool(com_get(feature, "IsSuppressed", default=True))
            action = UNSUPPRESS_FEATURE if flatten else SUPPRESS_FEATURE
            api_error = None
            try:
                typed_feature = typed(feature, "IFeature") or feature
                typed_feature.SetSuppression2(action, THIS_CONFIGURATION,
                                              None)
            except Exception as exc:
                api_error = str(exc)
                logger.debug(f"SetSuppression2 failed: {exc}")

            com_get(doc, "EditRebuild3", default=False)
            suppressed = bool(com_get(feature, "IsSuppressed", default=True))
            if suppressed == bool(flatten):
                return self._result(False,
                    f"'{name}' is still "
                    f"{'folded' if flatten else 'flattened'}",
                    SwErrors.swUnknownError,
                    {"feature": name, "flattened": not suppressed,
                     "api_error": api_error})

            return self._result(True,
                f"Part {'flattened' if flatten else 'folded'}",
                SwErrors.swSuccess,
                {"feature": name, "flattened": not suppressed,
                 "was_flattened": not before})
        except Exception as e:
            logger.error(f"set_flat_pattern error: {e}\n"
                         f"{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def export_flat_pattern(self, filepath: str,
                            remove_bends: bool = False,
                            overwrite: bool = True) -> Dict:
        """
        Export the flat pattern to DXF or DWG.

        This is the file a laser or turret consumes, and the reason sheet
        metal exists as a discipline. The export works from the folded
        model - the part does not have to be flattened first.

        Args:
            filepath: Output path; the extension selects DXF or DWG
            remove_bends: Export the outline only, without bend lines
            overwrite: Replace an existing file
        """
        try:
            doc, err = self._require_sheet_metal()
            if err:
                return err
            if not filepath:
                return self._result(False, "filepath is required",
                                    SwErrors.swInvalidInput)

            path = os.path.abspath(filepath)
            extension = os.path.splitext(path)[1].lower()
            if extension not in FLAT_PATTERN_EXTENSIONS:
                return self._result(False,
                    f"Unsupported extension '{extension}'. "
                    f"Supported: {list(FLAT_PATTERN_EXTENSIONS)}",
                    SwErrors.swInvalidInput)
            if os.path.exists(path) and not overwrite:
                return self._result(False,
                    f"{path} already exists and overwrite is False",
                    SwErrors.swInvalidInput, {"path": path})

            directory = os.path.dirname(path)
            if directory and not os.path.isdir(directory):
                return self._result(False,
                    f"Output directory does not exist: {directory}",
                    SwErrors.swFileNotFoundError)

            existed = os.path.exists(path)
            stamp = os.path.getmtime(path) if existed else None

            part = typed(doc, "IPartDoc") or doc
            api_error = None
            try:
                part.ExportFlatPatternView(
                    path,
                    EXPORT_FLAT_REMOVE_BENDS if remove_bends
                    else EXPORT_FLAT_NONE)
            except Exception as exc:
                api_error = str(exc)
                logger.debug(f"ExportFlatPatternView failed: {exc}")

            # ExportFlatPatternView reports success for a part whose flat
            # pattern failed to build, so the file on disk is what decides.
            if not os.path.exists(path):
                return self._result(False,
                    f"No file was written to {path}. The flat pattern may "
                    "fail to build - check the part for bends that cannot "
                    "be flattened.", SwErrors.swFileSaveError,
                    {"path": path, "api_error": api_error})

            size = os.path.getsize(path)
            if size == 0 or (existed and os.path.getmtime(path) == stamp):
                return self._result(False,
                    f"{path} was not updated by the export",
                    SwErrors.swFileSaveError,
                    {"path": path, "size_bytes": size,
                     "api_error": api_error})

            return self._result(True,
                f"Flat pattern exported to {os.path.basename(path)} "
                f"({size} bytes)", SwErrors.swSuccess,
                {"path": path, "size_bytes": size,
                 "remove_bends": bool(remove_bends),
                 "replaced_existing": existed})
        except Exception as e:
            logger.error(f"export_flat_pattern error: {e}\n"
                         f"{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def get_sheet_metal_info(self, unit: str = None) -> Dict:
        """
        Report the sheet metal parameters of the part.

        Gives the numbers a quote or a nesting run needs: thickness, bend
        radius, K-factor, whether the part is currently flattened, and the
        flat pattern extents.
        """
        try:
            doc, err = self._require_part()
            if err:
                return err

            features = self._sheet_metal_features(doc)
            if not features:
                return self._result(True,
                    "The part is not a sheet metal part", SwErrors.swSuccess,
                    {"is_sheet_metal": False, "bodies": []})

            bodies = []
            for definition in features:
                info = self._sheet_metal_definition(definition)
                for key in ("thickness", "bend_radius"):
                    meters = info.pop(f"{key}_m", None)
                    info[key] = (self._units.from_meters(meters, unit)
                                 if meters is not None else None)
                bodies.append(info)

            flat = self._flat_pattern_feature(doc)
            flattened = (not bool(com_get(flat, "IsSuppressed", default=True))
                         if flat is not None else False)

            extents = None
            if flat is not None:
                box = self._feature_bbox_m(flat)
                if box:
                    mins, maxs = box
                    extents = {
                        "width": self._units.from_meters(
                            maxs[0] - mins[0], unit),
                        "height": self._units.from_meters(
                            maxs[1] - mins[1], unit),
                    }

            return self._result(True,
                f"{len(bodies)} sheet metal body/bodies, "
                f"{'flattened' if flattened else 'folded'}",
                SwErrors.swSuccess,
                {"is_sheet_metal": True, "bodies": bodies,
                 "flat_pattern": com_get(flat, "Name", default=None)
                 if flat is not None else None,
                 "flattened": flattened,
                 "flat_pattern_extents": extents,
                 "unit": unit or self._units.default_unit.value})
        except Exception as e:
            logger.error(f"get_sheet_metal_info error: {e}\n"
                         f"{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)
