"""
SolidWorks Solid Feature Operations (loft, rib, draft, holes)
-------------------------------------------------------------
Everyday part features that had no coverage: loft (boss and cut), rib,
neutral-plane draft, simple hole, and the Hole Wizard.

Built on the same scheme as more_features: typed IFeatureManager, ray-based
selection, and _verify_and_finish, which deletes a feature that SolidWorks
created without any geometry rather than reporting a false success.

Selection marks are the SolidWorks-documented values:
- loft: profiles mark 1, guide curves mark 2, centerline mark 4;
- draft: neutral plane mark 1, faces to draft mark 2;
- rib and simple hole take a single unmarked selection.
"""

import logging
import math
import traceback
from typing import Any, Dict, List, Optional

from ..constants import SwErrors, SwSelectTypeCode
from .com_utils import (com_get, select_by_id2, select_by_ray, typed,
                        normalize)

logger = logging.getLogger(__name__)

# Selection marks
LOFT_PROFILE_MARK = 1
LOFT_GUIDE_MARK = 2
LOFT_CENTERLINE_MARK = 4
DRAFT_NEUTRAL_MARK = 1
DRAFT_FACE_MARK = 2

# swEndConditions_e subset used by the hole tools
END_BLIND = 0
END_THROUGH_ALL = 1

# swLoftTangency_e / swTangencyType_e: no tangency constraint
TANGENCY_NONE = 0

# swDraftType_e: neutral plane
DRAFT_NEUTRAL_PLANE = 0


class SolidFeatureOperations:
    """
    Mixin: loft, rib, draft and hole features.

    Relies on the combined automation class for get_active_doc,
    ensure_features_not_frozen, _result, _units, _typed_fm, _total_faces,
    _get_solid_bodies, _find_last_sketch and _verify_and_finish.
    """

    # ========================================================================
    # Shared helpers
    # ========================================================================

    def _close_active_sketch(self, doc):
        """Close an open sketch so feature selection is not shadowed by it."""
        try:
            if doc.SketchManager.ActiveSketch is not None:
                doc.SketchManager.InsertSketch(True)
        except Exception as exc:
            logger.debug(f"closing active sketch failed: {exc}")

    def _select_named_entity(self, doc, entity: Any, mark: int,
                             append: bool, default_type: str = "SKETCH"):
        """
        Select one entity given either a name string or
        {"name": ..., "select_type": ...}. Returns (ok, description).
        """
        if isinstance(entity, str):
            entity = {"name": entity}
        if not isinstance(entity, dict) or not entity.get("name"):
            return False, {"entity": entity, "error": "Expected a name"}

        name = entity["name"]
        select_type = entity.get("select_type") or default_type
        ok = select_by_id2(doc, name, select_type, append=append, mark=mark)
        if not ok and select_type == "SKETCH":
            # A sketch used as a loft guide is addressed as a sketch segment.
            ok = select_by_id2(doc, name, "EXTSKETCHSEGMENT", append=append,
                               mark=mark)
            if ok:
                select_type = "EXTSKETCHSEGMENT"
        return ok, {"name": name, "select_type": select_type,
                    "mark": mark, "selected": ok}

    def _select_face(self, doc, face_name: str = None, face_ray: Dict = None,
                     mark: int = 0, append: bool = False,
                     unit: str = None):
        """
        Select one face either by name or by ray. A ray selection also
        records the pick point, which is what positions a simple hole.
        """
        if face_ray:
            origin_m = tuple(self._units.to_meters(c, unit)
                             for c in face_ray["origin"])
            radius_m = self._units.to_meters(
                face_ray.get("radius", 0.01), unit)
            ok = select_by_ray(doc, origin_m,
                               normalize(face_ray["direction"]),
                               sel_type=int(SwSelectTypeCode.swSelFACES),
                               radius_m=radius_m, append=append, mark=mark)
            return ok, {"ray": face_ray, "selected": ok, "mark": mark}
        if face_name:
            ok = select_by_id2(doc, face_name, "FACE", append=append,
                               mark=mark)
            return ok, {"name": face_name, "selected": ok, "mark": mark}
        return False, {"error": "Provide face_name or face_ray"}

    # ========================================================================
    # Loft
    # ========================================================================

    def create_loft(self, profiles: List[Any], guide_curves: List[Any] = None,
                    centerline: Any = None, cut: bool = False,
                    closed: bool = False, keep_tangency: bool = False,
                    merge: bool = True, thin: bool = False,
                    thin_thickness: float = 1.0,
                    guide_curve_influence: int = 0,
                    feature_name: str = None, auto_verify: bool = True,
                    unit: str = None) -> Dict:
        """
        Loft between two or more profiles (InsertProtrusionBlend2), or cut a
        loft through the model (InsertCutBlend).

        Profile order is the loft order: the profiles are selected in the
        order given, each with mark 1.

        Args:
            profiles: Two or more profile sketches, as names or
                {"name": ..., "select_type": ...} objects
            guide_curves: Optional guide curves (sketches or edges)
            centerline: Optional centerline sketch
            cut: Remove material instead of adding it
            closed: Close the loft back onto the first profile
            keep_tangency: Maintain tangency between adjacent faces
            merge: Merge the result with existing bodies (boss only)
            thin: Thin-feature loft
            thin_thickness: Wall thickness when thin
            guide_curve_influence: swGuideCurveInfluence_e (boss only)
        """
        try:
            doc, err = self.get_active_doc()
            if err:
                return err
            self.ensure_features_not_frozen(doc)

            profiles = list(profiles or [])
            if len(profiles) < 2:
                return self._result(False,
                    f"A loft needs at least two profiles, got {len(profiles)}",
                    SwErrors.swInvalidInput)

            self._close_active_sketch(doc)
            doc.ClearSelection2(True)

            selections = {"profiles": [], "guide_curves": [],
                          "centerline": None}
            for index, profile in enumerate(profiles):
                ok, described = self._select_named_entity(
                    doc, profile, LOFT_PROFILE_MARK, append=index > 0)
                selections["profiles"].append(described)
                if not ok:
                    doc.ClearSelection2(True)
                    return self._result(False,
                        f"Could not select loft profile "
                        f"{described.get('name')}",
                        SwErrors.swSelectionError, {"selections": selections})

            for guide in (guide_curves or []):
                ok, described = self._select_named_entity(
                    doc, guide, LOFT_GUIDE_MARK, append=True)
                selections["guide_curves"].append(described)
                if not ok:
                    doc.ClearSelection2(True)
                    return self._result(False,
                        f"Could not select guide curve "
                        f"{described.get('name')}",
                        SwErrors.swSelectionError, {"selections": selections})

            if centerline:
                ok, described = self._select_named_entity(
                    doc, centerline, LOFT_CENTERLINE_MARK, append=True)
                selections["centerline"] = described
                if not ok:
                    doc.ClearSelection2(True)
                    return self._result(False,
                        "Could not select the loft centerline",
                        SwErrors.swSelectionError, {"selections": selections})

            thin_m = self._units.to_meters(thin_thickness, unit)
            bodies_before = len(self._get_solid_bodies(doc))
            total_before = self._total_faces(doc)
            fm = self._typed_fm(doc)

            feat = None
            api_error = None
            if cut:
                try:
                    feat = fm.InsertCutBlend(
                        closed,             # Closed
                        keep_tangency,      # KeepTangency
                        False,              # ForceNonRational
                        1.0,                # TessToleranceFactor
                        TANGENCY_NONE,      # StartMatchingType
                        TANGENCY_NONE,      # EndMatchingType
                        thin,               # IsThinBody
                        thin_m, 0.0,        # Thickness1/2
                        0,                  # ThinType
                        True, True)         # UseFeatScope, UseAutoSelect
                except Exception as e:
                    api_error = str(e)
                    logger.debug(f"InsertCutBlend failed: {e}")
            else:
                try:
                    feat = fm.InsertProtrusionBlend2(
                        closed,             # Closed
                        keep_tangency,      # KeepTangency
                        False,              # ForceNonRational
                        1.0,                # TessToleranceFactor
                        TANGENCY_NONE,      # StartMatchingType
                        TANGENCY_NONE,      # EndMatchingType
                        0.0, 0.0,           # Start/EndTangentLength
                        False, False,       # Start/EndTangentDir
                        thin,               # IsThinBody
                        thin_m, 0.0,        # Thickness1/2
                        0,                  # ThinType
                        merge,              # Merge
                        True, True,         # UseFeatScope, UseAutoSelect
                        int(guide_curve_influence))
                except Exception as e:
                    api_error = str(e)
                    logger.debug(f"InsertProtrusionBlend2 failed: {e}")

            return self._verify_and_finish(
                doc, feat, "Loft cut" if cut else "Loft", bodies_before,
                extra={"selections": selections, "profile_count": len(profiles),
                       "cut": bool(cut), "api_error": api_error},
                feature_name=feature_name, auto_verify=auto_verify,
                total_faces_before=total_before)
        except Exception as e:
            logger.error(f"create_loft error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swFeatureError)

    # ========================================================================
    # Rib
    # ========================================================================

    def create_rib(self, sketch_name: str = None, thickness: float = 2.0,
                   both_sides: bool = False,
                   reverse_thickness: bool = False,
                   reverse_material: bool = False,
                   draft_angle: float = 0.0, draft_outward: bool = False,
                   normal_to_sketch: bool = True,
                   draft_from_wall: bool = False,
                   feature_name: str = None, auto_verify: bool = True,
                   unit: str = None) -> Dict:
        """
        Create a rib from an open profile sketch (InsertRib).

        The sketch is an open contour that spans the region to be ribbed; the
        material direction is what usually needs flipping when the result is
        empty, so reverse_material is the first thing to try.

        Args:
            sketch_name: Rib sketch (last sketch if omitted)
            thickness: Rib thickness in user units
            both_sides: Thicken symmetrically about the sketch plane
            reverse_thickness: Flip the single-sided thickness direction
            reverse_material: Flip the extrusion direction into the model
            draft_angle: Draft angle in degrees
            draft_outward: Draft outward instead of inward
            normal_to_sketch: Extrude normal to the sketch plane rather than
                parallel to it
            draft_from_wall: Take the draft reference from the wall interface
        """
        try:
            doc, err = self.get_active_doc()
            if err:
                return err
            self.ensure_features_not_frozen(doc)

            self._close_active_sketch(doc)
            doc.ClearSelection2(True)

            if not sketch_name:
                sketch_name = self._find_last_sketch(doc)
            if not sketch_name:
                return self._result(False, "No rib sketch found",
                                    SwErrors.swSketchError)

            if not select_by_id2(doc, sketch_name, "SKETCH", mark=0):
                return self._result(False,
                    f"Could not select sketch '{sketch_name}'",
                    SwErrors.swSelectionError)

            thickness_m = self._units.to_meters(thickness, unit)
            bodies_before = len(self._get_solid_bodies(doc))
            total_before = self._total_faces(doc)
            fm = self._typed_fm(doc)

            feat = None
            api_error = None
            try:
                feat = fm.InsertRib(
                    bool(both_sides),           # Is2Sided
                    bool(reverse_thickness),    # ReverseThicknessDir
                    thickness_m,                # Thickness
                    0,                          # ReferenceEdgeIndex
                    bool(reverse_material),     # ReverseMaterialDir
                    bool(draft_angle),          # IsDrafted
                    bool(draft_outward),        # DraftOutward
                    math.radians(draft_angle),  # DraftAngle
                    bool(normal_to_sketch),     # IsNormToSketch
                    bool(draft_from_wall))      # IsDraftedFromWall
            except Exception as e:
                api_error = str(e)
                logger.debug(f"InsertRib failed: {e}")

            return self._verify_and_finish(
                doc, feat, "Rib", bodies_before,
                extra={"sketch_name": sketch_name, "thickness": thickness,
                       "reverse_material": bool(reverse_material),
                       "api_error": api_error,
                       "hint": ("An empty rib usually means the material "
                                "direction is flipped; retry with "
                                "reverse_material toggled.")},
                feature_name=feature_name, auto_verify=auto_verify,
                total_faces_before=total_before)
        except Exception as e:
            logger.error(f"create_rib error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swFeatureError)

    # ========================================================================
    # Draft
    # ========================================================================

    def apply_draft(self, angle: float = 3.0,
                    neutral_plane: str = None,
                    neutral_plane_ray: Dict = None,
                    face_names: List[str] = None,
                    face_rays: List[Dict] = None,
                    reverse: bool = False, edge_draft: bool = False,
                    feature_name: str = None, auto_verify: bool = True,
                    unit: str = None) -> Dict:
        """
        Apply a neutral-plane draft to selected faces (InsertMultiFaceDraft).

        The neutral plane is selected with mark 1 and the faces to draft with
        mark 2; that ordering is what distinguishes the two roles, because
        both are ordinary face or plane selections.

        Args:
            angle: Draft angle in degrees
            neutral_plane: Name of the neutral plane or face
            neutral_plane_ray: Ray picking the neutral face instead of a name
            face_names: Names of the faces to draft
            face_rays: Rays picking the faces to draft
            reverse: Flip the draft direction
            edge_draft: Use edge propagation instead of face propagation
        """
        try:
            doc, err = self.get_active_doc()
            if err:
                return err
            self.ensure_features_not_frozen(doc)

            if not neutral_plane and not neutral_plane_ray:
                return self._result(False,
                    "A draft needs neutral_plane or neutral_plane_ray",
                    SwErrors.swInvalidInput)
            if not face_names and not face_rays:
                return self._result(False,
                    "A draft needs face_names or face_rays",
                    SwErrors.swInvalidInput)

            self._close_active_sketch(doc)
            doc.ClearSelection2(True)

            selections = {"neutral": None, "faces": []}
            if neutral_plane_ray:
                ok, described = self._select_face(
                    doc, face_ray=neutral_plane_ray, mark=DRAFT_NEUTRAL_MARK,
                    append=False, unit=unit)
            else:
                ok = select_by_id2(doc, neutral_plane, "PLANE",
                                   mark=DRAFT_NEUTRAL_MARK)
                described = {"name": neutral_plane, "select_type": "PLANE",
                             "selected": ok}
                if not ok:
                    ok = select_by_id2(doc, neutral_plane, "FACE",
                                       mark=DRAFT_NEUTRAL_MARK)
                    described = {"name": neutral_plane, "select_type": "FACE",
                                 "selected": ok}
            selections["neutral"] = described
            if not ok:
                doc.ClearSelection2(True)
                return self._result(False,
                    "Could not select the neutral plane",
                    SwErrors.swSelectionError, {"selections": selections})

            selected_faces = 0
            for name in (face_names or []):
                face_ok, described = self._select_face(
                    doc, face_name=name, mark=DRAFT_FACE_MARK, append=True)
                selections["faces"].append(described)
                selected_faces += int(bool(face_ok))
            if face_rays:
                count, misses = self._select_entities_by_rays(
                    doc, face_rays, int(SwSelectTypeCode.swSelFACES),
                    mark=DRAFT_FACE_MARK, append_first=True, unit=unit)
                selected_faces += count
                selections["faces"].append({"rays": len(face_rays),
                                            "selected": count,
                                            "missed_indices": misses})

            if selected_faces == 0:
                doc.ClearSelection2(True)
                return self._result(False,
                    "No face to draft could be selected",
                    SwErrors.swSelectionError, {"selections": selections})

            bodies_before = len(self._get_solid_bodies(doc))
            total_before = self._total_faces(doc)
            fm = self._typed_fm(doc)

            feat = None
            api_error = None
            try:
                feat = fm.InsertMultiFaceDraft(
                    math.radians(angle),        # Angle
                    bool(reverse),              # FlipDir
                    bool(edge_draft),           # EdgeDraft
                    DRAFT_NEUTRAL_PLANE,        # PropType
                    False,                      # IsStepDraft
                    False)                      # IsBodyDraft
            except Exception as e:
                api_error = str(e)
                logger.debug(f"InsertMultiFaceDraft failed: {e}")

            return self._verify_and_finish(
                doc, feat, "Draft", bodies_before,
                extra={"selections": selections, "angle": angle,
                       "faces_selected": selected_faces,
                       "api_error": api_error},
                feature_name=feature_name, auto_verify=auto_verify,
                total_faces_before=total_before)
        except Exception as e:
            logger.error(f"apply_draft error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swFeatureError)

    # ========================================================================
    # Holes
    # ========================================================================

    def simple_hole(self, diameter: float, depth: float = None,
                    through_all: bool = False, face_name: str = None,
                    face_ray: Dict = None, reverse: bool = False,
                    feature_name: str = None, auto_verify: bool = True,
                    unit: str = None) -> Dict:
        """
        Cut a plain cylindrical hole into a face (SimpleHole2).

        The hole is centred on the selection point, so a face_ray both picks
        the face and positions the hole: the ray hit point becomes the hole
        centre. Selecting by face_name places the hole at the face's own
        parametric origin instead.

        Args:
            diameter: Hole diameter in user units
            depth: Blind depth in user units (ignored when through_all)
            through_all: Cut through the whole model
            face_name: Name of the face to cut into
            face_ray: Ray picking the face and the hole centre
            reverse: Cut in the opposite direction
        """
        try:
            doc, err = self.get_active_doc()
            if err:
                return err
            self.ensure_features_not_frozen(doc)

            if diameter is None or float(diameter) <= 0:
                return self._result(False, "diameter must be positive",
                                    SwErrors.swInvalidInput)
            if not through_all and (depth is None or float(depth) <= 0):
                return self._result(False,
                    "A blind hole needs a positive depth, or set "
                    "through_all=true",
                    SwErrors.swInvalidInput)
            if not face_name and not face_ray:
                return self._result(False,
                    "Provide face_name or face_ray to place the hole",
                    SwErrors.swInvalidInput)

            self._close_active_sketch(doc)
            doc.ClearSelection2(True)

            ok, described = self._select_face(doc, face_name=face_name,
                                              face_ray=face_ray, mark=0,
                                              append=False, unit=unit)
            if not ok:
                doc.ClearSelection2(True)
                return self._result(False,
                    "Could not select the face to cut into",
                    SwErrors.swSelectionError, {"selection": described})

            diameter_m = self._units.to_meters(float(diameter), unit)
            depth_m = (self._units.to_meters(float(depth), unit)
                       if depth is not None else 0.0)
            end_condition = END_THROUGH_ALL if through_all else END_BLIND

            bodies_before = len(self._get_solid_bodies(doc))
            total_before = self._total_faces(doc)
            fm = self._typed_fm(doc)

            feat = None
            api_error = None
            try:
                feat = fm.SimpleHole2(
                    diameter_m,         # Dia
                    True,               # Sd - single direction
                    False,              # Flip
                    bool(reverse),      # Dir
                    end_condition,      # T1 - end condition
                    0,                  # T2
                    depth_m,            # D1 - depth
                    0.0,                # D2
                    False, False,       # Dchk1/2 - draft
                    False, False,       # Ddir1/2 - draft outward
                    0.0, 0.0,           # Dang1/2 - draft angle
                    False, False,       # OffsetReverse1/2
                    False, False,       # TranslateSurface1/2
                    True, True,         # UseFeatScope, UseAutoSelect
                    False, False,       # AssemblyFeatureScope, AutoSelectComponents
                    False)              # PropagateFeatureToParts
            except Exception as e:
                api_error = str(e)
                logger.debug(f"SimpleHole2 failed: {e}")

            return self._verify_and_finish(
                doc, feat, "Simple hole", bodies_before,
                extra={"selection": described, "diameter": diameter,
                       "depth": depth, "through_all": bool(through_all),
                       "api_error": api_error},
                feature_name=feature_name, auto_verify=auto_verify,
                total_faces_before=total_before)
        except Exception as e:
            logger.error(f"simple_hole error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swFeatureError)

    def hole_wizard(self, hole_type: int, size: str, end_type: int = 0,
                    standard_index: int = 0, fastener_type_index: int = 0,
                    diameter: float = None, depth: float = None,
                    face_name: str = None, face_ray: Dict = None,
                    sketch_name: str = None, thread_class: str = "",
                    reverse: bool = False, feature_name: str = None,
                    auto_verify: bool = True, unit: str = None) -> Dict:
        """
        Create a Hole Wizard feature (HoleWizard5).

        Unlike simple_hole, the Hole Wizard is driven by a fastener standard
        rather than by geometry alone. Its standard, fastener-type and size
        indices come from the installed hole tables and differ between
        SolidWorks versions and locales, so they are passed through as raw
        swWzd* enum values instead of being guessed here. A wrong combination
        produces a feature with no geometry, which is then deleted by the
        usual verification rather than reported as success.

        Prefer simple_hole for a plain cylindrical hole.

        Args:
            hole_type: swWzdGeneralHoleTypes_e value
            size: Size designation string from the hole table, e.g. "M6"
            end_type: swEndConditions_e for the hole depth
            standard_index: swStandard_e / hole-table standard index
            fastener_type_index: Fastener type index within that standard
            diameter: Override diameter in user units
            depth: Hole depth in user units
            face_name: Name of the placement face
            face_ray: Ray picking the placement face and the hole centre
            sketch_name: Existing sketch whose points position the holes
            thread_class: Thread class string, when the type needs one
            reverse: Reverse the hole direction
        """
        try:
            doc, err = self.get_active_doc()
            if err:
                return err
            self.ensure_features_not_frozen(doc)

            if not size:
                return self._result(False,
                    "size is required (a designation from the hole table, "
                    "e.g. 'M6')", SwErrors.swInvalidInput)
            if not face_name and not face_ray and not sketch_name:
                return self._result(False,
                    "Provide face_name, face_ray or sketch_name to place "
                    "the hole", SwErrors.swInvalidInput)

            self._close_active_sketch(doc)
            doc.ClearSelection2(True)

            if sketch_name:
                ok = select_by_id2(doc, sketch_name, "SKETCH", mark=0)
                described = {"name": sketch_name, "select_type": "SKETCH",
                             "selected": ok}
            else:
                ok, described = self._select_face(
                    doc, face_name=face_name, face_ray=face_ray, mark=0,
                    append=False, unit=unit)
            if not ok:
                doc.ClearSelection2(True)
                return self._result(False,
                    "Could not select the hole placement reference",
                    SwErrors.swSelectionError, {"selection": described})

            diameter_m = (self._units.to_meters(float(diameter), unit)
                          if diameter is not None else 0.0)
            depth_m = (self._units.to_meters(float(depth), unit)
                       if depth is not None else 0.0)

            bodies_before = len(self._get_solid_bodies(doc))
            total_before = self._total_faces(doc)
            fm = self._typed_fm(doc)

            feat = None
            api_error = None
            try:
                feat = fm.HoleWizard5(
                    int(hole_type),             # GenericHoleType
                    int(standard_index),        # StandardIndex
                    int(fastener_type_index),   # FastenerTypeIndex
                    str(size),                  # SSize
                    int(end_type),              # EndType
                    diameter_m,                 # Diameter
                    depth_m,                    # Depth
                    0.0,                        # Length
                    0.0, 0.0, 0.0, 0.0, 0.0, 0.0,
                    0.0, 0.0, 0.0, 0.0, 0.0, 0.0,   # Value1..Value12
                    str(thread_class),          # ThreadClass
                    bool(reverse),              # RevDir
                    True, True,                 # FeatureScope, AutoSelect
                    False, False,               # AssemblyFeatureScope, AutoSelectComponents
                    False)                      # PropagateFeatureToParts
            except Exception as e:
                api_error = str(e)
                logger.debug(f"HoleWizard5 failed: {e}")

            return self._verify_and_finish(
                doc, feat, "Hole wizard", bodies_before,
                extra={"selection": described, "hole_type": int(hole_type),
                       "size": size, "standard_index": int(standard_index),
                       "fastener_type_index": int(fastener_type_index),
                       "api_error": api_error,
                       "hint": ("A dead Hole Wizard feature almost always "
                                "means the standard/fastener/size triple is "
                                "not present in the installed hole table.")},
                feature_name=feature_name, auto_verify=auto_verify,
                total_faces_before=total_before)
        except Exception as e:
            logger.error(f"hole_wizard error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swFeatureError)
