"""
SolidWorks Additional Feature Operations
----------------------------------------
Backlog features built on the same scheme as advanced_features: typed
IFeatureManager + GetFaces auto-verification + ray-based selection.

Tools: revolve_boss / revolve_cut, shell, reference_plane, reference_axis,
linear_pattern, circular_pattern, mirror_feature, fillet_edges / chamfer_edges
(edge selection by ray), export_file.

Selection marks for patterns/mirror are the SolidWorks-documented values and
were confirmed live on SW2026.
"""

import os
import math
import logging
import traceback
from typing import Dict, List, Optional

import win32com.client
import pythoncom

from ..constants import SwErrors, SwSelectTypeCode, SwFeatureMarks
from .com_utils import (com_get, feature_face_count, select_by_id2,
                        select_by_ray, typed, detect_modal_dialog, normalize)

logger = logging.getLogger(__name__)

# swRefPlaneReferenceConstraints_e
_REFPLANE_DISTANCE = 8
_REFPLANE_FLIP = 256            # swRefPlaneReferenceConstraint_OptionFlip

_REFPLANE_ANGLE = 16


class MoreFeatureOperations:
    """
    Mixin: additional feature types. Relies on the combined automation class
    for get_active_doc, ensure_features_not_frozen, _result, _units,
    _find_feature, _find_body, _get_solid_bodies, _find_last_sketch.
    """

    # ========================================================================
    # Shared helpers
    # ========================================================================

    def _typed_fm(self, doc):
        """Typed IFeatureManager (mandatory for feature-creating calls)."""
        fm = typed(doc.FeatureManager, "IFeatureManager")
        return fm if fm is not None else doc.FeatureManager

    def _total_faces(self, doc) -> int:
        """Sum of face counts across all solid bodies."""
        return sum(com_get(b, "GetFaceCount", default=0)
                   for b in self._get_solid_bodies(doc))

    def _verify_and_finish(self, doc, feat, op, bodies_before, extra=None,
                           feature_name=None, auto_verify=True,
                           total_faces_before=None):
        """
        Shared post-op: dead-feature check, optional rename, result dict.

        Verification: a feature is alive if its own GetFaces > 0 OR the
        total model face count changed. Patterns/mirror report GetFaces
        unreliably (0 even when they added geometry, like GetTypeName2), so
        the total-face delta is the authoritative signal for them.
        """
        if feat is None:
            modal = detect_modal_dialog()
            return self._result(False,
                f"{op} failed (API returned None)"
                + (". A modal dialog is blocking SolidWorks!"
                   if modal.get("modal") else ""),
                SwErrors.swFeatureError,
                {"modal_dialog": modal, **(extra or {})})

        feat_name = com_get(feat, "Name", default="<unknown>")
        faces = feature_face_count(feat)
        bodies_after = len(self._get_solid_bodies(doc))
        total_after = (self._total_faces(doc)
                       if total_faces_before is not None else None)
        geometry_changed = (total_faces_before is not None
                            and total_after != total_faces_before)
        alive = (faces > 0) or geometry_changed

        if auto_verify and not alive:
            deleted = self._delete_feature_object(doc, feat, feat_name)
            return self._result(False,
                f"{op} created a DEAD feature '{feat_name}' (no geometry "
                f"change) - {'deleted' if deleted else 'DELETE FAILED'}. "
                f"Check selection/parameters.",
                SwErrors.swFeatureError,
                {"feature_name": feat_name, "dead_feature_deleted": deleted,
                 **(extra or {})})

        # Safe rename: reads back the ACTUAL name, auto-suffixes on
        # collision (SW silently keeps the default name otherwise).
        rename_warning = None
        if feature_name:
            feat_name, rename_warning = self._rename_feature_safe(
                doc, feat, feature_name)

        detail = f"{faces} face(s)" if faces > 0 else "geometry updated"
        warn_note = f" WARNING: {rename_warning}" if rename_warning else ""
        return self._result(True,
            f"{op} '{feat_name}': {detail}, "
            f"bodies {bodies_before} -> {bodies_after}{warn_note}",
            SwErrors.swSuccess,
            {"feature_name": feat_name, "requested_name": feature_name,
             "rename_warning": rename_warning, "face_count": faces,
             "total_faces_before": total_faces_before,
             "total_faces_after": total_after,
             "bodies_before": bodies_before, "bodies_after": bodies_after,
             **(extra or {})})

    def _partial_selection_error(self, doc, label, requested, selected,
                                 misses):
        """
        Error result when only some rays hit. A fillet/chamfer/shell on a
        subset of the intended entities is a wrong model that still
        'succeeds', so partial selections fail unless explicitly allowed.
        """
        doc.ClearSelection2(True)
        return self._result(False,
            f"{label}: only {selected} of {requested} rays hit an entity "
            f"(missed ray indices {misses}); nothing was created. Fix the "
            f"rays or pass require_all_selections=false to accept a "
            f"partial selection",
            SwErrors.swSelectionError,
            {"requested": requested, "selected": selected,
             "missed_indices": misses})

    def _select_entities_by_rays(self, doc, rays, sel_type_code, mark=0,
                                 append_first=False, unit=None):
        """
        Select multiple entities (edges/faces) by rays. Returns
        (count_selected, misses list).
        """
        selected = 0
        misses = []
        for i, ray in enumerate(rays):
            try:
                origin_m = tuple(self._units.to_meters(c, unit)
                                 for c in ray["origin"])
                direction = ray["direction"]
                radius_m = self._units.to_meters(ray.get("radius", 0.01), unit)
                append = append_first or selected > 0
                ok = select_by_ray(doc, origin_m, normalize(direction),
                                   sel_type=sel_type_code, radius_m=radius_m,
                                   append=append, mark=mark)
                if ok:
                    selected += 1
                else:
                    misses.append(i)
            except Exception as e:
                misses.append(i)
                logger.debug(f"ray[{i}] select failed: {e}")
        return selected, misses

    # ========================================================================
    # Revolve
    # ========================================================================

    def revolve_boss(self, sketch_name: str = None, angle: float = 360.0,
                     axis_name: str = None, reverse: bool = False,
                     merge: bool = True, thin: bool = False,
                     thin_thickness: float = 1.0,
                     feature_name: str = None, auto_verify: bool = True,
                     unit: str = None, both_directions: bool = False,
                     angle2: float = None, mid_plane: bool = False,
                     thin_type: str = "one_direction",
                     thin_thickness2: float = None,
                     _is_cut: bool = False) -> Dict:
        """
        Revolve a profile sketch (FeatureRevolve2). The sketch must contain a
        centerline (sketch_contour type 'centerline') OR provide axis_name
        (a named axis / sketch segment) which is selected with the profile.

        both_directions + angle2: revolve angle in the second direction too.
        mid_plane: revolve symmetrically, angle split across both sides.
        thin_type: one_direction (default), opposite, mid_plane or
            two_direction (then thin_thickness2 is the second wall).

        Args:
            sketch_name: Profile sketch (last sketch if omitted)
            angle: Revolve angle in degrees (360 = full)
            axis_name: Optional axis entity name (else sketch centerline)
            reverse: Reverse revolve direction
            merge: Merge with existing bodies
            thin: Thin-feature revolve
            thin_thickness: Wall thickness if thin
        """
        try:
            import math
            doc, err = self.get_active_doc()
            if err:
                return err
            self.ensure_features_not_frozen(doc)

            thin_types = {"one_direction": 0, "opposite": 1, "mid_plane": 2,
                          "two_direction": 3}   # swThinWallType_e
            if thin_type not in thin_types:
                return self._result(False,
                    f"thin_type must be one of {sorted(thin_types)}",
                    SwErrors.swInvalidInput, {"thin_type": thin_type})
            if thin_type == "two_direction" and not thin_thickness2:
                return self._result(False,
                    "thin_type 'two_direction' needs thin_thickness2",
                    SwErrors.swInvalidInput)
            if both_directions and mid_plane:
                return self._result(False,
                    "both_directions and mid_plane are mutually exclusive",
                    SwErrors.swInvalidInput)
            if angle2 is not None and not both_directions:
                return self._result(False,
                    "angle2 needs both_directions=true",
                    SwErrors.swInvalidInput)
            if both_directions and not angle2:
                return self._result(False,
                    "both_directions needs a positive angle2",
                    SwErrors.swInvalidInput)
            if both_directions and float(angle) + float(angle2) > 360.0:
                return self._result(False,
                    "angle + angle2 must not exceed 360",
                    SwErrors.swInvalidInput,
                    {"angle": angle, "angle2": angle2})

            try:
                if doc.SketchManager.ActiveSketch is not None:
                    doc.SketchManager.InsertSketch(True)
            except Exception:
                pass
            doc.ClearSelection2(True)

            if not sketch_name:
                sketch_name = self._find_last_sketch(doc)
            if not sketch_name:
                return self._result(False, "No profile sketch found",
                                  SwErrors.swSketchError)

            if not select_by_id2(doc, sketch_name, "SKETCH", mark=0):
                return self._result(False,
                    f"Could not select sketch '{sketch_name}'",
                    SwErrors.swSelectionError)

            if axis_name:
                # Append the axis (sketch segment / ref axis) with mark 0
                if not (select_by_id2(doc, axis_name, "EXTSKETCHSEGMENT",
                                      append=True, mark=4)
                        or select_by_id2(doc, axis_name, "AXIS",
                                         append=True, mark=4)):
                    doc.ClearSelection2(True)
                    return self._result(False, f"Could not select axis '{axis_name}'", SwErrors.swSelectionError)

            angle_rad = math.radians(angle)
            angle2_rad = math.radians(angle2) if both_directions else 0.0
            thin_m = self._units.to_meters(thin_thickness, unit)
            thin2_m = (self._units.to_meters(thin_thickness2, unit)
                       if thin_thickness2 else 0.0)
            dir1_type = 6 if mid_plane else 0   # swEndCondMidPlane / Blind
            dir2_type = 0
            bodies_before = len(self._get_solid_bodies(doc))
            total_before = self._total_faces(doc)
            fm = self._typed_fm(doc)

            feat = None
            api_error = None
            try:
                feat = fm.FeatureRevolve2(
                    not both_directions,  # SingleDir
                    True,               # IsSolid
                    thin,               # IsThin
                    bool(_is_cut),      # IsCut
                    reverse,            # ReverseDir
                    False,              # BothDirectionUpToSameEntity
                    dir1_type, dir2_type,  # Dir1Type, Dir2Type
                    angle_rad, angle2_rad,  # Dir1Angle, Dir2Angle
                    False, False,       # OffsetReverse1/2
                    0.0, 0.0,           # OffsetDistance1/2
                    thin_types[thin_type],  # ThinType
                    thin_m, thin2_m,    # ThinThickness1/2
                    merge,              # Merge
                    True, True)         # UseFeatScope, UseAutoSelect
            except Exception as e:
                api_error = str(e)
                logger.debug(f"FeatureRevolve2 failed: {e}")

            return self._verify_and_finish(
                doc, feat, "Revolve cut" if _is_cut else "Revolve",
                bodies_before,
                extra={"sketch_name": sketch_name, "angle": angle,
                       "angle2": angle2, "mid_plane": mid_plane,
                       "thin_type": thin_type if thin else None,
                       "api_error": api_error},
                feature_name=feature_name, auto_verify=auto_verify,
                total_faces_before=total_before)
        except Exception as e:
            logger.error(f"Revolve error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swFeatureError)

    def revolve_cut(self, sketch_name: str = None, angle: float = 360.0,
                    axis_name: str = None, reverse: bool = False,
                    thin: bool = False, thin_thickness: float = 1.0,
                    feature_name: str = None, auto_verify: bool = True,
                    unit: str = None, both_directions: bool = False,
                    angle2: float = None, mid_plane: bool = False,
                    thin_type: str = "one_direction",
                    thin_thickness2: float = None) -> Dict:
        """
        Revolved cut: remove material by revolving the profile sketch about
        its centerline/axis. Same parameters as revolve_boss (no merge).
        """
        return self.revolve_boss(
            sketch_name=sketch_name, angle=angle, axis_name=axis_name,
            reverse=reverse, merge=True, thin=thin,
            thin_thickness=thin_thickness, feature_name=feature_name,
            auto_verify=auto_verify, unit=unit,
            both_directions=both_directions, angle2=angle2,
            mid_plane=mid_plane, thin_type=thin_type,
            thin_thickness2=thin_thickness2, _is_cut=True)

    # ========================================================================
    # Shell
    # ========================================================================

    def shell(self, thickness: float = 2.0, face_rays: List[Dict] = None,
              outward: bool = False, feature_name: str = None,
              auto_verify: bool = True, unit: str = None,
              require_all_selections: bool = True) -> Dict:
        """
        Hollow out the body, removing the faces hit by face_rays
        (IModelDoc2.InsertFeatureShell). With no face_rays a closed hollow
        body is created.

        Args:
            thickness: Wall thickness
            face_rays: Rays selecting faces to remove
                       [{"origin":[x,y,z],"direction":[dx,dy,dz]}]
            outward: Thicken outward instead of inward
        """
        try:
            doc, err = self.get_active_doc()
            if err:
                return err
            self.ensure_features_not_frozen(doc)
            doc.ClearSelection2(True)

            removed = 0
            if face_rays:
                removed, misses = self._select_entities_by_rays(
                    doc, face_rays, int(SwSelectTypeCode.swSelFACES),
                    mark=0, unit=unit)
                if removed == 0:
                    return self._result(False,
                        "No faces selected for shell (all rays missed)",
                        SwErrors.swSelectionError)
                if misses and require_all_selections:
                    return self._partial_selection_error(
                        doc, "Shell", len(face_rays), removed, misses)

            thick_m = self._units.to_meters(thickness, unit)
            bodies_before = len(self._get_solid_bodies(doc))
            total_before = self._total_faces(doc)

            feat = None
            api_error = None
            # InsertFeatureShell returns a BOOL (not the feature). Fetch the
            # newest feature and verify it is the Shell.
            try:
                doc.InsertFeatureShell(thick_m, bool(outward))
                feat = com_get(doc, "FeatureByPositionReverse", 0, default=None)
                if feat is not None and com_get(
                        feat, "GetTypeName2", default="") != "Shell":
                    feat = None  # shell not created
            except Exception as e:
                api_error = str(e)
                logger.debug(f"InsertFeatureShell failed: {e}")

            return self._verify_and_finish(
                doc, feat, "Shell", bodies_before,
                extra={"faces_removed": removed, "thickness": thickness,
                       "api_error": api_error},
                feature_name=feature_name, auto_verify=auto_verify,
                total_faces_before=total_before)
        except Exception as e:
            logger.error(f"Shell error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swFeatureError)

    # ========================================================================
    # Reference geometry
    # ========================================================================

    def _select_plane_or_face(self, doc, name: str = None, ray: Dict = None,
                              unit: str = None, append: bool = False) -> bool:
        """Select a plane/face by name (localized plane names resolved) or ray."""
        if ray:
            origin_m = tuple(self._units.to_meters(c, unit)
                             for c in ray["origin"])
            return bool(select_by_ray(
                doc, origin_m, normalize(ray["direction"]),
                sel_type=int(SwSelectTypeCode.swSelFACES), append=append,
                mark=0))
        if not name:
            return False
        resolved = self.resolve_plane_name(doc, name) or name
        return bool(select_by_id2(doc, resolved, "PLANE", append=append,
                                  mark=0)
                    or select_by_id2(doc, name, "FACE", append=append,
                                     mark=0))

    def _mid_plane(self, doc, source, source_ray, second_source,
                   second_source_ray, feature_name, unit) -> Dict:
        """Plane halfway between two parallel planes/faces (measured + verified)."""
        if not (source or source_ray) or not (second_source
                                               or second_source_ray):
            return self._result(False,
                "mid_plane needs source (or source_ray) and second_source "
                "(or second_source_ray)", SwErrors.swInvalidInput)

        def select_both():
            doc.ClearSelection2(True)
            return (self._select_plane_or_face(doc, source, source_ray, unit)
                    and self._select_plane_or_face(
                        doc, second_source, second_source_ray, unit,
                        append=True))

        if not select_both():
            doc.ClearSelection2(True)
            return self._result(False,
                "Could not select both plane/face entities",
                SwErrors.swSelectionError)
        measured = self.measure(unit="m")
        distance = (measured.get("data") or {}).get("distance")
        if not measured.get("success") or distance is None \
                or distance <= 1e-9:
            doc.ClearSelection2(True)
            return self._result(False,
                "Could not measure a positive distance between the two "
                "entities (they must be distinct and parallel)",
                SwErrors.swInvalidInput, {"measure": measured.get("data")})
        half = distance / 2.0

        attempts = []
        for reverse in (False, True):
            # ray coordinates are in the caller's unit, so keep that unit
            created = self.reference_plane(
                source=source, source_ray=source_ray,
                offset=self._units.from_meters(half, unit),
                reverse=reverse, unit=unit, mode="offset",
                feature_name=feature_name)
            if not created.get("success"):
                return created
            new_name = created["data"]["feature_name"]
            # Verify: the new plane must be half the distance from the
            # second entity.
            doc.ClearSelection2(True)
            ok = (select_by_id2(doc, new_name, "PLANE", mark=0)
                  and self._select_plane_or_face(
                      doc, second_source, second_source_ray, unit,
                      append=True))
            check = self.measure(unit="m") if ok else {}
            got = (check.get("data") or {}).get("distance")
            attempts.append({"reverse": reverse, "distance_to_second": got})
            if check.get("success") and got is not None and abs(got - half) <= max(1e-7, half * 1e-4):
                doc.ClearSelection2(True)
                created["data"]["mode"] = "mid_plane"
                created["data"]["distance_between_m"] = distance
                created["message"] = (f"Reference plane '{new_name}' "
                                      f"(mid_plane, {half * 1000:g} mm from "
                                      f"each)")
                return created
            # wrong side: remove it and try the other direction
            deleted = self.delete_feature(new_name)
            if not deleted.get("success"):
                doc.ClearSelection2(True)
                return self._result(False, "Unverified mid-plane could not be removed",
                    SwErrors.swFeatureError, {"feature_name": new_name, "attempts": attempts})
        doc.ClearSelection2(True)
        return self._result(False,
            "Mid-plane could not be verified on either side; nothing kept",
            SwErrors.swFeatureError, {"attempts": attempts})

    def reference_plane(self, source: str = None, source_ray: Dict = None,
                        offset: float = 10.0, reverse: bool = False,
                        feature_name: str = None, unit: str = None,
                        mode: str = "offset",
                        second_source: str = None,
                        second_source_ray: Dict = None) -> Dict:
        """
        Create a reference plane.

        Args:
            source: Name of the source plane (e.g. "Front Plane"; localized
                default plane names are resolved)
            source_ray: Ray to pick a planar face instead of a named plane
            offset: Offset distance (mode 'offset')
            reverse: Offset/rotate to the other side
            mode: 'offset' (default) or 'mid_plane' (halfway between two
                parallel planes/faces: source and second_source /
                second_source_ray). SolidWorks' own mid-plane constraint
                is rejected by InsertRefPlane, so the half distance is
                measured and an offset plane is created and verified.
        """
        try:
            doc, err = self.get_active_doc()
            if err:
                return err
            self.ensure_features_not_frozen(doc)
            doc.ClearSelection2(True)

            mode = (mode or "offset").lower()
            if mode not in ("offset", "mid_plane"):
                return self._result(False,
                    "mode must be 'offset' or 'mid_plane'",
                    SwErrors.swInvalidInput, {"mode": mode})
            if mode == "mid_plane":
                return self._mid_plane(doc, source, source_ray, second_source,
                                       second_source_ray, feature_name, unit)
            if not self._select_plane_or_face(doc, source, source_ray, unit):
                return self._result(False,
                    "Could not select the source plane/face",
                    SwErrors.swSelectionError)

            offset_m = self._units.to_meters(offset, unit)
            # A negative distance is silently clamped to 0 by InsertRefPlane
            # (the plane lands ON the source); flip with the OptionFlip bit
            # and a positive distance instead.
            flip = bool(reverse) != (offset_m < 0)
            offset_m = abs(offset_m)
            args = (_REFPLANE_DISTANCE | (_REFPLANE_FLIP if flip else 0),
                    offset_m, 0, 0.0, 0, 0.0)
            fm = self._typed_fm(doc)
            feat = None
            api_error = None
            try:
                feat = fm.InsertRefPlane(*args)
            except Exception as e:
                api_error = str(e)
                logger.debug(f"InsertRefPlane failed: {e}")

            if feat is None:
                modal = detect_modal_dialog()
                return self._result(False,
                    f"Reference plane failed (offset={offset})"
                    + (f": {api_error}" if api_error else ""),
                    SwErrors.swFeatureError,
                    {"api_error": api_error, "modal_dialog": modal})

            name = com_get(feat, "Name", default="<plane>")
            rename_warning = None
            if feature_name:
                name, rename_warning = self._rename_feature_safe(
                    doc, feat, feature_name)
            return self._result(True,
                (f"Reference plane '{name}' at offset {offset}"
                 f"{unit or self._units.default_unit.value}"
                 if mode == "offset" else
                 f"Reference plane '{name}' ({mode})")
                + (f" WARNING: {rename_warning}" if rename_warning else ""),
                SwErrors.swSuccess,
                {"feature_name": name, "requested_name": feature_name,
                 "rename_warning": rename_warning, "offset": offset,
                 "mode": mode})
        except Exception as e:
            logger.error(f"Reference plane error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swFeatureError)

    def reference_axis(self, entity_names: List[str] = None,
                       feature_name: str = None) -> Dict:
        """
        Create a reference axis (IModelDoc2.InsertAxis2). Select the defining
        entities first by name: two planes, two points, a cylindrical face,
        or an edge.

        Args:
            entity_names: Entities defining the axis. Each is "name:type",
                          type one of PLANE/FACE/EDGE/VERTEX (default PLANE).
                          Example: ["Front Plane:PLANE", "Right Plane:PLANE"]
        """
        try:
            doc, err = self.get_active_doc()
            if err:
                return err
            self.ensure_features_not_frozen(doc)
            doc.ClearSelection2(True)

            entity_names = entity_names or []
            sel = 0
            for spec in entity_names:
                if ":" in spec:
                    nm, ty = spec.rsplit(":", 1)
                else:
                    nm, ty = spec, "PLANE"
                if select_by_id2(doc, nm, ty.upper(), append=(sel > 0), mark=0):
                    sel += 1
                else:
                    doc.ClearSelection2(True)
                    return self._result(False, f"Could not select axis entity {spec}", SwErrors.swSelectionError)
            if sel == 0:
                return self._result(False,
                    "No defining entities selected for the axis",
                    SwErrors.swSelectionError)

            feat = None
            api_error = None
            # InsertAxis2 returns a BOOL, not the feature. Fetch the newest
            # feature and confirm it is the RefAxis.
            try:
                inserted = doc.InsertAxis2(True)
                if not inserted:
                    return self._result(False, "InsertAxis2 rejected the request", SwErrors.swFeatureError)
                last = com_get(doc, "FeatureByPositionReverse", 0, default=None)
                if last is not None and com_get(
                        last, "GetTypeName2", default="") == "RefAxis":
                    feat = last
            except Exception as e:
                api_error = str(e)
                logger.debug(f"InsertAxis2 failed: {e}")

            if feat is None:
                return self._result(False,
                    f"Reference axis failed"
                    + (f": {api_error}" if api_error else ""),
                    SwErrors.swFeatureError, {"api_error": api_error})

            name = com_get(feat, "Name", default="<axis>")
            rename_warning = None
            if feature_name:
                name, rename_warning = self._rename_feature_safe(
                    doc, feat, feature_name)
            return self._result(True,
                f"Reference axis '{name}' created"
                + (f" WARNING: {rename_warning}" if rename_warning else ""),
                SwErrors.swSuccess,
                {"feature_name": name, "requested_name": feature_name,
                 "rename_warning": rename_warning})
        except Exception as e:
            logger.error(f"Reference axis error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swFeatureError)

    # ========================================================================
    # Fillet / Chamfer with ray edge selection
    # ========================================================================

    def fillet_edges(self, radius: float = 2.0, edge_rays: List[Dict] = None,
                     feature_name: str = None, auto_verify: bool = True,
                     unit: str = None,
                     require_all_selections: bool = True,
                     propagate_tangent: bool = True,
                     keep_features: bool = True) -> Dict:
        """
        Constant-radius fillet (FeatureFillet3). Edges are selected by rays
        (edge_rays) or must be pre-selected if edge_rays is omitted.
        propagate_tangent: continue along tangent-connected edges (default);
        keep_features: keep features the fillet would otherwise consume.
        """
        try:
            doc, err = self.get_active_doc()
            if err:
                return err
            self.ensure_features_not_frozen(doc)

            if edge_rays:
                doc.ClearSelection2(True)
                n, misses = self._select_entities_by_rays(
                    doc, edge_rays, int(SwSelectTypeCode.swSelEDGES),
                    mark=0, unit=unit)
                if n == 0:
                    return self._result(False,
                        "No edges selected for fillet (all rays missed)",
                        SwErrors.swSelectionError)
                if misses and require_all_selections:
                    return self._partial_selection_error(
                        doc, "Fillet", len(edge_rays), n, misses)

            radius_m = self._units.to_meters(radius, unit)
            bodies_before = len(self._get_solid_bodies(doc))
            total_before = self._total_faces(doc)
            fm = self._typed_fm(doc)

            feat = None
            api_error = None
            # Verified SW2026: Options=195, Ftyp=0 (constant radius), array
            # params passed as 0 (NOT None - None returns a null feature).
            # 195 = Propagate(1) + UniformRadius(2) + AttachEdges(64) +
            # KeepFeatures(128) (swFeatureFilletOptions_e)
            fillet_options = 2 | 64
            if propagate_tangent:
                fillet_options |= 1
            if keep_features:
                fillet_options |= 128
            try:
                feat = fm.FeatureFillet3(
                    fillet_options,
                    radius_m,   # R1
                    0.0, 0.0,   # R2, Rho
                    0,          # Ftyp = constant size
                    0, 0,       # OverflowType, ConicRhoType
                    0, 0, 0, 0, 0, 0, 0)
            except Exception as e:
                api_error = str(e)
                logger.debug(f"FeatureFillet3 failed: {e}")

            return self._verify_and_finish(
                doc, feat, "Fillet", bodies_before,
                extra={"radius": radius, "propagate_tangent": propagate_tangent,
                       "keep_features": keep_features,
                       "api_error": api_error},
                feature_name=feature_name, auto_verify=auto_verify,
                total_faces_before=total_before)
        except Exception as e:
            logger.error(f"Fillet error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swFeatureError)

    def chamfer_edges(self, distance: float = 2.0, angle: float = 45.0,
                      edge_rays: List[Dict] = None, feature_name: str = None,
                      auto_verify: bool = True, unit: str = None,
                      require_all_selections: bool = True,
                      chamfer_type: str = "angle_distance",
                      distance2: float = None, flip_direction: bool = False,
                      propagate_tangent: bool = False,
                      keep_features: bool = False) -> Dict:
        """
        Chamfer (InsertFeatureChamfer). Edges selected by rays (edge_rays)
        or pre-selected.

        chamfer_type: 'angle_distance' (distance + angle, default),
            'distance_distance' (distance and distance2) or
            'equal_distance' (distance on both faces).
        flip_direction: swap which face gets the first distance.
        propagate_tangent: continue along tangent-connected edges.
        keep_features: keep features that would be consumed by the chamfer.
        """
        try:
            import math
            doc, err = self.get_active_doc()
            if err:
                return err
            self.ensure_features_not_frozen(doc)

            if edge_rays:
                doc.ClearSelection2(True)
                n, misses = self._select_entities_by_rays(
                    doc, edge_rays, int(SwSelectTypeCode.swSelEDGES),
                    mark=0, unit=unit)
                if n == 0:
                    return self._result(False,
                        "No edges selected for chamfer (all rays missed)",
                        SwErrors.swSelectionError)
                if misses and require_all_selections:
                    return self._partial_selection_error(
                        doc, "Chamfer", len(edge_rays), n, misses)

            # swChamferType_e. The native EqualDistance type (16) produced a
            # dead feature on SW2025, so 'equal_distance' is a
            # distance-distance chamfer with both distances equal.
            types = {"angle_distance": 1, "distance_distance": 2,
                     "equal_distance": 2}
            if chamfer_type not in types:
                return self._result(False,
                    f"chamfer_type must be one of {sorted(types)}",
                    SwErrors.swInvalidInput, {"chamfer_type": chamfer_type})
            if chamfer_type == "distance_distance" and not distance2:
                return self._result(False,
                    "distance_distance needs a positive distance2",
                    SwErrors.swInvalidInput)
            if chamfer_type != "distance_distance" and distance2 is not None:
                return self._result(False,
                    "distance2 only applies to chamfer_type "
                    "'distance_distance'", SwErrors.swInvalidInput)

            dist_m = self._units.to_meters(distance, unit)
            dist2_m = (self._units.to_meters(distance2, unit)
                       if distance2 else 0.0)
            if chamfer_type == "equal_distance":
                dist2_m = dist_m
            angle_rad = math.radians(angle)
            # Verified SW2026: the legacy default is Options=1 with the
            # angle-distance type, so "flip" is expressed relative to that.
            options = 0 if flip_direction else 1
            if propagate_tangent:
                options |= 4        # swFeatureChamferTangentPropagation
            if keep_features:
                options |= 2        # swFeatureChamferKeepFeature
            bodies_before = len(self._get_solid_bodies(doc))
            total_before = self._total_faces(doc)
            fm = self._typed_fm(doc)

            feat = None
            api_error = None
            # ChamferType=0 produced a dead (0-face) feature.
            try:
                feat = fm.InsertFeatureChamfer(
                    options,
                    types[chamfer_type],
                    dist_m,
                    angle_rad if chamfer_type == "angle_distance" else 0.0,
                    dist2_m, 0.0, 0.0, 0.0)
            except Exception as e:
                api_error = str(e)
                logger.debug(f"InsertFeatureChamfer failed: {e}")

            return self._verify_and_finish(
                doc, feat, "Chamfer", bodies_before,
                extra={"distance": distance, "angle": angle,
                       "chamfer_type": chamfer_type, "distance2": distance2,
                       "api_error": api_error},
                feature_name=feature_name, auto_verify=auto_verify,
                total_faces_before=total_before)
        except Exception as e:
            logger.error(f"Chamfer error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swFeatureError)

    # ========================================================================
    # Patterns
    # ========================================================================

    def linear_pattern(self, seed_features: List[str],
                       direction_edge_ray: Dict = None,
                       direction_entity: str = None,
                       count: int = 3, spacing: float = 20.0,
                       reverse: bool = False,
                       count2: int = 1, spacing2: float = 20.0,
                       direction2_edge_ray: Dict = None,
                       direction2_entity: str = None,
                       reverse2: bool = False,
                       feature_name: str = None, auto_verify: bool = True,
                       unit: str = None,
                       skip_instances: List[List[int]] = None,
                       geometry_pattern: bool = False) -> Dict:
        """
        Linear pattern of features (FeatureLinearPattern5). Direction 1 (and
        optional direction 2) is an edge/axis selected by ray or by name.

        skip_instances: [[column, row], ...] 0-based instances to leave out
            (the seed [0, 0] cannot be skipped). Applied after creation and
            verified by reading the pattern definition back.
        geometry_pattern: pattern only the geometry (faster; known to fail
            for some features on SW2026, hence off by default).

        Selection marks (SW-documented): direction entity mark=1(/2), seed
        feature(s) mark=4.
        """
        try:
            doc, err = self.get_active_doc()
            if err:
                return err
            self.ensure_features_not_frozen(doc)
            doc.ClearSelection2(True)

            # Direction 1 (mark 1)
            if not self._select_direction(doc, direction_edge_ray,
                                          direction_entity, mark=1, unit=unit):
                return self._result(False,
                    "Could not select direction 1 (provide direction_edge_ray "
                    "or direction_entity)", SwErrors.swSelectionError)

            # Direction 2 (mark 2), optional
            has_dir2 = count2 and count2 > 1 and (direction2_edge_ray
                                                  or direction2_entity)
            if count2 > 1 and (not has_dir2 or not self._select_direction(doc, direction2_edge_ray,
                                       direction2_entity, mark=2, unit=unit)):
                doc.ClearSelection2(True)
                return self._result(False, "Could not select direction 2", SwErrors.swSelectionError)

            # Seed features (mark 4)
            if not self._select_features(doc, seed_features, mark=4):
                return self._result(False,
                    f"Could not select seed feature(s): {seed_features}",
                    SwErrors.swSelectionError)

            if skip_instances:
                rows = int(count2) if has_dir2 else 1
                for pair in skip_instances:
                    if (not isinstance(pair, (list, tuple)) or len(pair) != 2
                            or not all(isinstance(v, int) for v in pair)
                            or not (0 <= pair[0] < int(count))
                            or not (0 <= pair[1] < rows)
                            or tuple(pair) == (0, 0)):
                        doc.ClearSelection2(True)
                        return self._result(False,
                            f"Invalid skip_instances entry {pair}: use "
                            f"[column 0..{int(count) - 1}, row 0..{rows - 1}]"
                            f" and never the seed [0, 0]",
                            SwErrors.swInvalidInput,
                            {"skip_instances": skip_instances})

            spacing_m = self._units.to_meters(spacing, unit)
            spacing2_m = self._units.to_meters(spacing2, unit)
            bodies_before = len(self._get_solid_bodies(doc))
            total_before = self._total_faces(doc)
            fm = self._typed_fm(doc)

            feat = None
            api_error = None
            try:
                feat = fm.FeatureLinearPattern5(
                    int(count), spacing_m,
                    int(count2) if has_dir2 else 1, spacing2_m,
                    bool(reverse), bool(reverse2),
                    "", "",             # DName1, DName2
                    bool(geometry_pattern),  # GeometryPattern
                    False,              # VaryInstance
                    False, False,       # HasOffset1/2
                    False, False,       # CtrlByNum1/2
                    False, False,       # FromCentroid1/2
                    False, False,       # RevOffset1/2
                    0.0, 0.0,           # Offset1/2
                    False, False)       # D2PatternSeedOnly, SyncSubAssemblies
            except Exception as e:
                api_error = str(e)
                logger.debug(f"FeatureLinearPattern5 failed: {e}")

            result = self._verify_and_finish(
                doc, feat, "LinearPattern", bodies_before,
                extra={"count": count, "spacing": spacing,
                       "api_error": api_error},
                feature_name=feature_name, auto_verify=auto_verify,
                total_faces_before=total_before)
            if skip_instances and result.get("success"):
                skipped = self._apply_skipped_instances(
                    doc, (result.get("data") or {}).get("feature_name"),
                    skip_instances)
                result.setdefault("data", {})["skipped_instances"] = skipped
                if not skipped.get("verified"):
                    result["success"] = False
                    result["error_code"] = int(SwErrors.swFeatureError)
                    result["error_name"] = "swFeatureError"
                    result["message"] += (
                        " - BUT skipping instances failed: "
                        + str(skipped.get("error")))
            return result
        except Exception as e:
            logger.error(f"Linear pattern error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swFeatureError)

    def _apply_skipped_instances(self, doc, pattern_name, skip_instances):
        """Skip pattern instances through the feature definition and verify."""
        try:
            feat = self._find_feature(doc, pattern_name) if pattern_name else None
            if feat is None:
                return {"verified": False,
                        "error": f"pattern feature '{pattern_name}' not found"}
            data = typed(feat.GetDefinition, "ILinearPatternFeatureData")
            flat = [int(v) for pair in skip_instances for v in pair]
            data.SkippedItemArray = win32com.client.VARIANT(
                pythoncom.VT_ARRAY | pythoncom.VT_I4, flat)
            null = win32com.client.VARIANT(pythoncom.VT_DISPATCH, None)
            feat.ModifyDefinition(data, doc, null)
            feat = self._find_feature(doc, pattern_name) or feat
            after = typed(feat.GetDefinition, "ILinearPatternFeatureData")
            count = int(com_get(after, "GetSkippedItemCount", default=-1))
            if count < 0:
                count = len(after.SkippedItemArray or ())
            ok = count == len(skip_instances)
            return {"verified": ok, "requested": skip_instances,
                    "skipped_count": count,
                    "error": None if ok else
                    f"{count} instance(s) skipped, expected "
                    f"{len(skip_instances)}"}
        except Exception as exc:
            logger.debug("skip instances failed: %s", exc)
            return {"verified": False, "error": str(exc)}

    def circular_pattern(self, seed_features: List[str],
                         axis_entity: str = None, axis_edge_ray: Dict = None,
                         count: int = 4, angle: float = 360.0,
                         equal_spacing: bool = True, reverse: bool = False,
                         feature_name: str = None, auto_verify: bool = True,
                         unit: str = None, geometry_pattern: bool = True,
                         symmetric: bool = False) -> Dict:
        """
        Circular pattern of features (FeatureCircularPattern5) about an axis
        (reference axis / circular edge) selected by name or ray.
        Marks: axis mark=1, seed feature(s) mark=4.
        symmetric: spread instances symmetrically about the seed.
        geometry_pattern: pattern geometry only (default, faster).
        """
        try:
            import math
            doc, err = self.get_active_doc()
            if err:
                return err
            self.ensure_features_not_frozen(doc)
            doc.ClearSelection2(True)

            # Axis (mark 1)
            if not self._select_direction(doc, axis_edge_ray, axis_entity,
                                          mark=1, unit=unit, allow_axis=True):
                return self._result(False,
                    "Could not select the pattern axis (provide axis_entity "
                    "or axis_edge_ray)", SwErrors.swSelectionError)

            # Seed features (mark 4)
            if not self._select_features(doc, seed_features, mark=4):
                return self._result(False,
                    f"Could not select seed feature(s): {seed_features}",
                    SwErrors.swSelectionError)

            angle_rad = math.radians(angle if not equal_spacing else angle)
            bodies_before = len(self._get_solid_bodies(doc))
            total_before = self._total_faces(doc)
            fm = self._typed_fm(doc)

            feat = None
            api_error = None
            used_geometry_pattern = bool(geometry_pattern)
            # Geometry-only patterns are rejected for some features (e.g.
            # through-all cuts): fall back to a full feature pattern.
            for geo in ([True, False] if geometry_pattern else [False]):
                if geo is False and feat is None and geometry_pattern:
                    doc.ClearSelection2(True)
                    if not (self._select_direction(doc, axis_edge_ray, axis_entity,
                                           mark=1, unit=unit, allow_axis=True)
                            and self._select_features(doc, seed_features, mark=4)):
                        doc.ClearSelection2(True)
                        return self._result(False, "Could not restore pattern selections", SwErrors.swSelectionError)
                try:
                    feat = fm.FeatureCircularPattern5(
                        int(count), angle_rad, bool(reverse), "",
                        geo,                      # GeometryPattern
                        bool(equal_spacing),
                        False,              # VaryInstance
                        False,              # SyncSubAssemblies
                        False, bool(symmetric),   # BDir2, BSymmetric
                        int(count), angle_rad, "", bool(equal_spacing))
                except Exception as e:
                    api_error = str(e)
                    logger.debug(f"FeatureCircularPattern5 failed: {e}")
                if feat is not None:
                    used_geometry_pattern = geo
                    break

            return self._verify_and_finish(
                doc, feat, "CircularPattern", bodies_before,
                extra={"count": count, "angle": angle,
                       "geometry_pattern": used_geometry_pattern,
                       "symmetric": symmetric,
                       "api_error": api_error},
                feature_name=feature_name, auto_verify=auto_verify,
                total_faces_before=total_before)
        except Exception as e:
            logger.error(f"Circular pattern error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swFeatureError)

    # ========================================================================
    # Mirror
    # ========================================================================

    def mirror_feature(self, mirror_plane: str = None,
                       mirror_face_ray: Dict = None,
                       seed_features: List[str] = None,
                       mirror_bodies: List[str] = None,
                       merge: bool = True, feature_name: str = None,
                       auto_verify: bool = True, unit: str = None,
                       geometry_pattern: bool = False,
                       knit_surfaces: bool = False) -> Dict:
        """
        Mirror features or bodies about a plane/planar face
        (InsertMirrorFeature2). Marks: mirror plane mark=2, features/bodies
        mark=1. Localized default plane names are resolved.
        geometry_pattern: mirror geometry only (faster, no feature rebuild).
        knit_surfaces: knit mirrored surface bodies together.
        """
        try:
            doc, err = self.get_active_doc()
            if err:
                return err
            self.ensure_features_not_frozen(doc)
            doc.ClearSelection2(True)

            # Mirror plane / face (mark 2)
            picked = False
            if mirror_face_ray:
                origin_m = tuple(self._units.to_meters(c, unit)
                                 for c in mirror_face_ray["origin"])
                picked = select_by_ray(
                    doc, origin_m, normalize(mirror_face_ray["direction"]),
                    sel_type=int(SwSelectTypeCode.swSelFACES), mark=2)
            elif mirror_plane:
                resolved = (self.resolve_plane_name(doc, mirror_plane)
                            or mirror_plane)
                picked = (select_by_id2(doc, resolved, "PLANE", mark=2)
                          or select_by_id2(doc, mirror_plane, "FACE", mark=2))
            if not picked:
                return self._result(False,
                    "Could not select mirror plane/face",
                    SwErrors.swSelectionError)

            mirror_body = bool(mirror_bodies)
            if mirror_bodies:
                for bn in mirror_bodies:
                    body = self._find_body(doc, bn)
                    if body is None:
                        return self._result(False,
                            f"Body '{bn}' not found", SwErrors.swSelectionError)
                    try:
                        selected = bool(body.Select2(True, self._mark_seldata(doc, 1)))
                    except Exception:
                        selected = False
                    if not selected:
                        doc.ClearSelection2(True)
                        return self._result(False, f"Could not select body '{bn}'", SwErrors.swSelectionError)
            else:
                if not self._select_features(doc, seed_features or [],
                                             mark=1, append=True):
                    return self._result(False,
                        f"Could not select feature(s) to mirror: {seed_features}",
                        SwErrors.swSelectionError)

            bodies_before = len(self._get_solid_bodies(doc))
            total_before = self._total_faces(doc)
            fm = self._typed_fm(doc)

            feat = None
            api_error = None
            try:
                feat = fm.InsertMirrorFeature2(
                    mirror_body,        # BMirrorBody
                    bool(geometry_pattern),   # BGeometryPattern
                    bool(merge),        # BMerge
                    bool(knit_surfaces),      # BKnit
                    0)                  # ScopeOptions
            except Exception as e:
                api_error = str(e)
                logger.debug(f"InsertMirrorFeature2 failed: {e}")

            return self._verify_and_finish(
                doc, feat, "Mirror", bodies_before,
                extra={"api_error": api_error},
                feature_name=feature_name, auto_verify=auto_verify,
                total_faces_before=total_before)
        except Exception as e:
            logger.error(f"Mirror error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swFeatureError)

    # ========================================================================
    # Selection helpers for patterns/mirror
    # ========================================================================

    def _mark_seldata(self, doc, mark):
        from .com_utils import create_select_data
        return create_select_data(doc, mark)

    def _select_direction(self, doc, ray, entity, mark, unit,
                          allow_axis=False) -> bool:
        """Select a direction/axis entity by ray or by name (append)."""
        if ray:
            try:
                origin_m = tuple(self._units.to_meters(c, unit)
                                 for c in ray["origin"])
                return select_by_ray(
                    doc, origin_m, normalize(ray["direction"]),
                    sel_type=int(SwSelectTypeCode.swSelEDGES),
                    append=True, mark=mark)
            except Exception as e:
                logger.debug(f"direction ray failed: {e}")
                return False
        if entity:
            for ty in (("AXIS", "EDGE") if allow_axis else ("EDGE", "AXIS")):
                if select_by_id2(doc, entity, ty, append=True, mark=mark):
                    return True
            # planes can also act as linear direction
            if select_by_id2(doc, entity, "PLANE", append=True, mark=mark):
                return True
        return False

    def _select_features(self, doc, names, mark, append=True) -> bool:
        """Select feature(s) by name with a given mark."""
        if not names:
            return False
        for nm in names:
            feat = self._find_feature(doc, nm)
            if feat is None:
                doc.ClearSelection2(True)
                return False
            try:
                sd = self._mark_seldata(doc, mark)
                if bool(feat.Select2(append, sd)):
                    continue
            except Exception as e:
                logger.debug(f"feat.Select2 failed: {e}")
            if not select_by_id2(doc, nm, "BODYFEATURE", append=append, mark=mark):
                doc.ClearSelection2(True)
                return False
        return True

    # ========================================================================
    # Export
    # ========================================================================

    # swUserPreferenceIntegerValue_e / swUserPreferenceToggle_e (swconst.tlb)
    _PREF_STEP_AP = 75
    _PREF_STL_QUALITY = 78
    _PREF_STL_UNITS = 211
    _TOGGLE_STL_BINARY = 69
    _STEP_APS = (203, 214, 242)
    _STL_QUALITY = {"coarse": 1, "fine": 2}
    _LENGTH_UNIT_CODES = {"mm": 0, "cm": 1, "m": 2, "in": 3, "ft": 4}

    def export_file(self, filepath: str, overwrite: bool = True,
                    step_ap: int = None, configuration: str = None,
                    stl: Dict = None) -> Dict:
        """
        Export with optional format settings:
        step_ap: STEP application protocol 203, 214 or 242;
        configuration: export this configuration (the previously active one
            is restored afterwards);
        stl: {"binary": bool, "units": mm|cm|m|in|ft, "quality":
            coarse|fine}.
        User preferences changed for the export are restored afterwards.
        """
        app = self._sw_app
        saved_ints = {}
        saved_toggles = {}
        previous_config = None
        try:
            doc, err = self.get_active_doc()
            if err:
                return err
            ext = os.path.splitext(filepath or "")[1].lower()

            int_changes = {}
            toggle_changes = {}
            if step_ap is not None:
                if ext not in (".step", ".stp"):
                    return self._result(False,
                        "step_ap only applies to .step/.stp exports",
                        SwErrors.swInvalidInput)
                if int(step_ap) not in self._STEP_APS:
                    return self._result(False,
                        f"step_ap must be one of {self._STEP_APS}",
                        SwErrors.swInvalidInput)
                int_changes[self._PREF_STEP_AP] = int(step_ap)
            if stl:
                if ext != ".stl":
                    return self._result(False,
                        "stl options only apply to .stl exports",
                        SwErrors.swInvalidInput)
                if "binary" in stl:
                    toggle_changes[self._TOGGLE_STL_BINARY] = bool(stl["binary"])
                if "units" in stl:
                    code = self._LENGTH_UNIT_CODES.get(str(stl["units"]).lower())
                    if code is None:
                        return self._result(False,
                            f"stl.units must be one of "
                            f"{sorted(self._LENGTH_UNIT_CODES)}",
                            SwErrors.swInvalidInput)
                    int_changes[self._PREF_STL_UNITS] = code
                if "quality" in stl:
                    code = self._STL_QUALITY.get(str(stl["quality"]).lower())
                    if code is None:
                        return self._result(False,
                            "stl.quality must be 'coarse' or 'fine'",
                            SwErrors.swInvalidInput)
                    int_changes[self._PREF_STL_QUALITY] = code

            if configuration:
                mgr = com_get(doc, "ConfigurationManager", default=None)
                previous_config = com_get(com_get(
                    mgr, "ActiveConfiguration", default=None), "Name",
                    default=None)
                if previous_config is None:
                    return self._result(False, "Cannot read original configuration", SwErrors.swExportError)
                if configuration != previous_config:
                    switched = self.activate_configuration(configuration)
                    if not switched.get("success"):
                        return switched
                else:
                    previous_config = None

            for pref, value in int_changes.items():
                saved_ints[pref] = com_get(
                    app, "GetUserPreferenceIntegerValue", pref, default=None)
                if saved_ints[pref] is None:
                    return self._result(False, "Cannot read original export preference", SwErrors.swExportError)
                app.SetUserPreferenceIntegerValue(pref, value)
                if com_get(app, "GetUserPreferenceIntegerValue", pref,
                           default=None) != value:
                    return self._result(False,
                        f"Could not apply export preference {pref}={value}",
                        SwErrors.swExportError)
            for pref, value in toggle_changes.items():
                saved_toggles[pref] = com_get(
                    app, "GetUserPreferenceToggle", pref, default=None)
                if saved_toggles[pref] is None:
                    return self._result(False, "Cannot read original export toggle", SwErrors.swExportError)
                app.SetUserPreferenceToggle(pref, value)
                actual = com_get(app, "GetUserPreferenceToggle", pref, default=None)
                if actual is None or bool(actual) != value:
                    return self._result(False,
                        f"Could not apply export toggle {pref}={value}",
                        SwErrors.swExportError)

            result = self._export_file_core(filepath, overwrite)
            if result.get("success"):
                options = {}
                if step_ap is not None:
                    options["step_ap"] = int(step_ap)
                if configuration:
                    options["configuration"] = configuration
                if stl:
                    options["stl"] = stl
                if options:
                    result.setdefault("data", {})["options"] = options
            return result
        except Exception as e:
            logger.error("Export error: %s\n%s", e, traceback.format_exc())
            return self._result(False, f"Error: {e}", SwErrors.swExportError)
        finally:
            for pref, old in saved_ints.items():
                if old is not None:
                    try:
                        app.SetUserPreferenceIntegerValue(pref, old)
                    except Exception as exc:
                        logger.debug("restore pref %s failed: %s", pref, exc)
            for pref, old in saved_toggles.items():
                if old is not None:
                    try:
                        app.SetUserPreferenceToggle(pref, bool(old))
                    except Exception as exc:
                        logger.debug("restore toggle %s failed: %s", pref, exc)
            if previous_config:
                try:
                    self.activate_configuration(previous_config)
                except Exception as exc:
                    logger.debug("restore configuration failed: %s", exc)

    def _export_file_core(self, filepath: str, overwrite: bool = True) -> Dict:
        """
        Export the active document to a neutral format by extension:
        STEP (.step/.stp), STL (.stl), IGES (.igs/.iges), Parasolid (.x_t/.x_b),
        3MF (.3mf), or any format SolidWorks supports via SaveAs.

        Args:
            filepath: Output path; the extension selects the format.
            overwrite: Allow replacing an existing file (the MCP tool layer
                defaults this to False; internal callers True).
        """
        try:
            doc, err = self.get_active_doc()
            if err:
                return err

            filepath = os.path.abspath(filepath)
            ext = os.path.splitext(filepath)[1].lower()
            supported = (".step", ".stp", ".stl", ".igs", ".iges", ".x_t",
                         ".x_b", ".3mf", ".sat", ".wrl", ".ply", ".pdf",
                         ".dxf", ".dwg")
            if ext not in supported:
                return self._result(False,
                    f"Unsupported export extension '{ext}'. "
                    f"Supported: {supported}",
                    SwErrors.swInvalidFileType)

            existed = os.path.exists(filepath)
            if existed and not overwrite:
                return self._result(False,
                    f"File already exists: {filepath}. Pass overwrite=true "
                    f"to replace it.", SwErrors.swInvalidInput,
                    {"path": filepath})
            before = ((os.path.getmtime(filepath), os.path.getsize(filepath))
                      if existed else None)

            out_dir = os.path.dirname(filepath)
            if out_dir and not os.path.exists(out_dir):
                os.makedirs(out_dir)

            errors = win32com.client.VARIANT(
                pythoncom.VT_BYREF | pythoncom.VT_I4, 0)
            warnings = win32com.client.VARIANT(
                pythoncom.VT_BYREF | pythoncom.VT_I4, 0)
            empty = win32com.client.VARIANT(pythoncom.VT_DISPATCH, None)

            ok = False
            try:
                ok = bool(doc.Extension.SaveAs(
                    filepath, 0, 1, empty, errors, warnings))
            except Exception as e:
                logger.debug(f"Extension.SaveAs export failed: {e}")

            if not ok:
                try:
                    ok = bool(doc.SaveAs3(filepath, 0, 1))
                except Exception as e:
                    logger.debug(f"SaveAs3 export failed: {e}")

            if not ok or not os.path.exists(filepath):
                return self._result(False,
                    f"Export failed (errors={errors.value})",
                    SwErrors.swExportError, {"errors": errors.value})
            # A stale file from an earlier run must not pass as success.
            if before is not None and (os.path.getmtime(filepath),
                                       os.path.getsize(filepath)) == before:
                return self._result(False,
                    f"Export reported success but the existing file was not "
                    f"updated: {filepath}", SwErrors.swExportError)
            if os.path.getsize(filepath) == 0:
                return self._result(False,
                    f"Export produced an empty file: {filepath}",
                    SwErrors.swExportError)

            return self._result(True, f"Exported: {filepath}",
                              SwErrors.swSuccess,
                              {"path": filepath, "format": ext.lstrip("."),
                               "size_bytes": os.path.getsize(filepath)})
        except Exception as e:
            logger.error(f"Export error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swExportError)
