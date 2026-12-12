"""
SolidWorks Assembly Operations
------------------------------
Component insertion, mate creation/inspection/removal, component state, and
assembly-level interference detection.

Before this module the server could open an assembly document but could not
put anything in it: there was no AddComponent5 and no AddMate5 call anywhere.

Two SOLIDWORKS behaviours drive the design:

- AddMate5 reports success through a by-reference ErrorStatus out-parameter
  whose "no error" value is 1 (swAddMateError_NoError), not 0. Dynamic
  dispatch marshals that out-parameter unreliably, so the typed
  IAssemblyDoc wrapper is preferred and the returned mate is verified by
  reading the mate group back.
- A mate can be created and still leave the assembly over-defined or the
  mate itself in error. Trusting the return value alone hides that, so
  every mate is followed by a rebuild and an IModelDocExtension::GetWhatsWrong
  inspection.
"""

import logging
import math
import os
import traceback
from typing import Any, Dict, List, Optional, Tuple

from ..constants import SwErrors, SwDocumentTypes
from .com_utils import (com_get, create_select_data, null_dispatch,
                        select_by_id2, select_by_ray, typed)

logger = logging.getLogger(__name__)


# swAddMateError_e: NoError is 1, not 0.
SW_ADD_MATE_NO_ERROR = 1

# swAddComponentConfigOptions_e
SW_CONFIG_CURRENT_SELECTED = 0
SW_CONFIG_NEW_CONFIG = 1
SW_CONFIG_EXISTING_CONFIG = 2

# swComponentSuppressionState_e
SW_COMPONENT_SUPPRESSED = 0
SW_COMPONENT_FULLY_RESOLVED = 2

# swDeleteSelectionOptions_e (verified against swconst.tlb)
SW_DELETE_CHILDREN = 1
SW_DELETE_ABSORBED = 2

# swComponentSuppressionState_e
SUPPRESSION_STATES = {
    "suppressed": 0,
    "lightweight": 1,
    "resolved": 2,
    "fully_resolved": 3,
}
SUPPRESSION_NAMES = {0: "suppressed", 1: "lightweight", 2: "resolved",
                     3: "fully_resolved"}

# swInConfigurationOpts_e for SetComponentState
CONFIG_OPTION_THIS = 2


class AssemblyOperations:
    """
    Mixin class for assembly operations.

    Requires parent class to have:
    - get_active_doc(): Document access method
    - _result(): Result factory method
    - _units: UnitConverter instance
    """

    MATE_TYPES = {
        "coincident": 0, "concentric": 1, "perpendicular": 2, "parallel": 3,
        "tangent": 4, "distance": 5, "angle": 6, "lock": 16, "width": 11,
        "symmetric": 8, "gear": 10, "slot": 21, "hinge": 22,
        "profile_center": 24,
    }
    MATE_TYPE_NAMES = {value: key for key, value in MATE_TYPES.items()}

    ALIGNMENTS = {"aligned": 0, "anti_aligned": 1, "closest": 2}
    ALIGNMENT_NAMES = {value: key for key, value in ALIGNMENTS.items()}

    # ========================================================================
    # Helpers
    # ========================================================================

    def _require_assembly(self) -> Tuple[Any, Optional[Dict]]:
        """Return the active document only when it is an assembly."""
        doc, err = self.get_active_doc()
        if err:
            return None, err

        doc_type = com_get(doc, "GetType", default=None)
        if doc_type is None or int(doc_type) != int(
                SwDocumentTypes.swDocASSEMBLY):
            return None, self._result(False,
                "Active document is not an assembly. "
                "Use create_new_assembly or open an .SLDASM first.",
                SwErrors.swInvalidInput,
                {"document_type": int(doc_type) if doc_type is not None else None})
        return doc, None

    @staticmethod
    def _title_stem(title: str) -> str:
        """Assembly/component name used as the '@...' selection suffix."""
        return os.path.splitext(title or "")[0]

    def _iter_components(self, doc, top_level_only: bool = True) -> List[Any]:
        """List IComponent2 objects of the assembly."""
        components = com_get(doc, "GetComponents", bool(top_level_only),
                             default=None)
        if not components:
            return []
        return [c for c in components if c is not None]

    def _find_component(self, doc, name: str):
        """Find a component by Name2 ('Part1-1'), tolerating a bare stem."""
        if not name:
            return None
        wanted = name.strip()
        fallbacks = []
        for component in self._iter_components(doc, top_level_only=False):
            actual = com_get(component, "Name2", default=None)
            if actual == wanted:
                return component
            if actual:
                # 'Part1-1' addressed as 'Part1': accept only if unambiguous.
                stem = actual.rsplit("-", 1)[0]
                if stem == wanted:
                    fallbacks.append(component)
        return fallbacks[0] if len(fallbacks) == 1 else None

    def _component_info(self, component) -> Dict:
        """Serializable snapshot of a component."""
        path = com_get(component, "GetPathName", default="")
        suppression = com_get(component, "GetSuppression", default=None)
        return {
            "name": com_get(component, "Name2", default=None),
            "path": path,
            "file": os.path.basename(path) if path else None,
            "configuration": com_get(component, "ReferencedConfiguration",
                                     default=None),
            "fixed": bool(com_get(component, "IsFixed", default=False)),
            "suppressed": (None if suppression is None
                           else int(suppression) == SW_COMPONENT_SUPPRESSED),
            "visible": com_get(component, "Visible", default=None),
        }

    def _iter_mate_features(self, doc) -> List[Any]:
        """
        Walk the feature tree and return the mate sub-features.

        Mates live as sub-features of one or more 'MateGroup' features; a
        flat FirstFeature/GetNextFeature walk never sees them.
        """
        mates = []
        feature = com_get(doc, "FirstFeature", default=None)
        while feature is not None:
            try:
                type_name = com_get(feature, "GetTypeName2", default=None)
                if type_name == "MateGroup":
                    sub = com_get(feature, "GetFirstSubFeature", default=None)
                    while sub is not None:
                        mates.append(sub)
                        sub = com_get(sub, "GetNextSubFeature", default=None)
                feature = com_get(feature, "GetNextFeature", default=None)
            except Exception as exc:
                logger.debug(f"mate walk stopped: {exc}")
                break
        return mates

    def _mate_info(self, mate_feature) -> Dict:
        """Serializable snapshot of one mate sub-feature."""
        info = {
            "name": com_get(mate_feature, "Name", default=None),
            "type": None, "alignment": None, "flipped": None,
            "entity_count": None, "suppressed": None, "value": None,
        }
        mate = com_get(mate_feature, "GetSpecificFeature2", default=None)
        if mate is None:
            return info

        mate_type = com_get(mate, "Type", default=None)
        if mate_type is not None:
            info["type"] = self.MATE_TYPE_NAMES.get(int(mate_type),
                                                    int(mate_type))
        alignment = com_get(mate, "Alignment", default=None)
        if alignment is not None:
            info["alignment"] = self.ALIGNMENT_NAMES.get(int(alignment),
                                                         int(alignment))
        info["flipped"] = com_get(mate, "Flipped", default=None)
        count = com_get(mate, "GetMateEntityCount", default=None)
        if count is not None:
            info["entity_count"] = int(count)

        suppressed = com_get(mate_feature, "IsSuppressed", default=None)
        if suppressed is not None:
            info["suppressed"] = bool(suppressed)

        # Distance/angle mates carry their driving value on the display
        # dimension; absent for the geometric mate types.
        display = com_get(mate, "DisplayDimension", default=None)
        if display is not None:
            dimension = com_get(display, "GetDimension2", 0, default=None)
            if dimension is not None:
                raw = com_get(dimension, "SystemValue", default=None)
                if raw is not None:
                    info["value"] = float(raw)
        return info

    def _whats_wrong(self, doc) -> List[Dict]:
        """
        Read the document's error list. GetWhatsWrong is only reachable
        through the typed IModelDocExtension, like CreateMeasure.
        """
        problems = []
        extension = typed(com_get(doc, "Extension", default=None),
                          "IModelDocExtension")
        if extension is None:
            return problems
        try:
            count = int(extension.GetWhatsWrongCount())
        except Exception as exc:
            logger.debug(f"GetWhatsWrongCount failed: {exc}")
            return problems
        if count <= 0:
            return problems
        try:
            features, errors, warnings, _ = extension.GetWhatsWrong()
        except Exception as exc:
            logger.debug(f"GetWhatsWrong failed: {exc}")
            return [{"feature": None, "error": None, "warning": None,
                     "count": count}]
        for index in range(count):
            problems.append({
                "feature": features[index] if features else None,
                "error": errors[index] if errors else None,
                "warning": warnings[index] if warnings else None,
            })
        return problems

    def _resolve_mate_entity(self, doc, spec: Any, mark: int,
                             append: bool) -> Tuple[bool, Dict]:
        """
        Select one mate reference and report what was selected.

        Accepted specifications:
        - "Front Plane@Part1-1"          shorthand string, PLANE assumed
        - {"name": ..., "select_type": "FACE"}   raw SelectByID2 name
        - {"component": "Part1-1", "plane": "Front Plane"}
        - {"component": "Part1-1", "axis": "Axis1"}
        - {"component": "Part1-1", "origin": true}
        - {"component": "Part1-1", "ray": {"origin": [x, y, z],
                                           "direction": [x, y, z],
                                           "select_type": "FACE"}}
        - {"assembly_plane": "Front Plane"}
        Ray coordinates are assembly coordinates in the caller's unit.
        """
        described = {"spec": spec, "selected_as": None, "name": None}

        if isinstance(spec, str):
            spec = {"name": spec}
        if not isinstance(spec, dict):
            described["error"] = "Mate entity must be a string or an object"
            return False, described

        assembly_stem = self._title_stem(self._get_doc_title(doc))

        ray = spec.get("ray")
        if ray:
            origin = ray.get("origin") or [0.0, 0.0, 0.0]
            direction = ray.get("direction") or [0.0, 0.0, -1.0]
            unit = ray.get("unit")
            origin_m = [self._units.to_meters(float(v), unit) for v in origin]
            select_type = int(ray.get("select_type_code", 2))  # swSelFACES
            radius_m = self._units.to_meters(
                float(ray.get("radius", 0.0) or 0.0), unit) or 1e-5
            ok = select_by_ray(doc, origin_m, [float(v) for v in direction],
                               sel_type=select_type, radius_m=radius_m,
                               append=append, mark=mark)
            described["selected_as"] = "ray"
            if not ok:
                described["error"] = (
                    "Ray hit no entity. Give an assembly-space point on the "
                    "face and a direction pointing into it.")
            return ok, described

        name = spec.get("name")
        select_type = spec.get("select_type")

        if name is None and spec.get("assembly_plane"):
            name = f"{spec['assembly_plane']}@{assembly_stem}"
            select_type = select_type or "PLANE"

        if name is None:
            component = spec.get("component")
            if not component:
                described["error"] = (
                    "Mate entity needs 'name', 'ray', 'assembly_plane', or "
                    "'component' plus one of plane/axis/origin")
                return False, described
            resolved = self._find_component(doc, component)
            if resolved is None:
                existing = [com_get(c, "Name2", default=None)
                            for c in self._iter_components(doc, False)]
                described["error"] = (
                    f"Component '{component}' not found. Existing: {existing}")
                return False, described
            component_name = com_get(resolved, "Name2", default=component)

            if spec.get("plane"):
                reference, select_type = spec["plane"], "PLANE"
            elif spec.get("axis"):
                reference, select_type = spec["axis"], "AXIS"
            elif spec.get("origin"):
                reference, select_type = "Origin", "EXTSKETCHPOINT"
            elif spec.get("face"):
                reference, select_type = spec["face"], "FACE"
            elif spec.get("edge"):
                reference, select_type = spec["edge"], "EDGE"
            else:
                described["error"] = (
                    "Component entity needs plane/axis/origin/face/edge")
                return False, described
            name = f"{reference}@{component_name}@{assembly_stem}"

        select_type = select_type or "PLANE"
        described["name"] = name
        described["selected_as"] = select_type

        ok = select_by_id2(doc, name, select_type, append=append, mark=mark)
        if not ok and "@" in name and name.count("@") == 1:
            # Bare 'Front Plane@Part1-1' addressed inside the assembly needs
            # the assembly stem appended.
            retry = f"{name}@{assembly_stem}"
            ok = select_by_id2(doc, retry, select_type, append=append,
                               mark=mark)
            if ok:
                described["name"] = retry
        if not ok:
            described["error"] = (
                f"Could not select '{name}' as {select_type}. Check the "
                "component instance name and the reference name.")
        return ok, described

    # ========================================================================
    # Components
    # ========================================================================

    def insert_component(self, path: str, x: float = 0.0, y: float = 0.0,
                         z: float = 0.0, configuration: str = None,
                         unit: str = None, fix: bool = False) -> Dict:
        """
        Insert a part or sub-assembly into the active assembly.

        AddComponent5 returns a component object even when the file failed to
        load, so the new instance is verified against the component list.

        Args:
            path: Absolute path of the .SLDPRT/.SLDASM to insert
            x, y, z: Placement in assembly coordinates (user units)
            configuration: Existing configuration name to reference
            unit: Unit for x/y/z
            fix: Fix the new instance in place instead of leaving it float
        """
        try:
            doc, err = self._require_assembly()
            if err:
                return err

            if not path:
                return self._result(False, "path is required",
                                    SwErrors.swInvalidInput)
            path = os.path.abspath(path)
            if not os.path.exists(path):
                return self._result(False, f"File not found: {path}",
                                    SwErrors.swFileNotFoundError)

            before = {com_get(c, "Name2", default=None)
                      for c in self._iter_components(doc, top_level_only=True)}

            x_m = self._units.to_meters(float(x), unit)
            y_m = self._units.to_meters(float(y), unit)
            z_m = self._units.to_meters(float(z), unit)

            if not all(math.isfinite(v) for v in (x_m, y_m, z_m)):
                return self._result(False, "Placement coordinates must be finite", SwErrors.swInvalidInput)

            # The document must be open in SOLIDWORKS before it can be
            # instanced; OpenDoc6 with a silent/read-only load keeps the UI
            # from stacking windows.
            assembly_title = str(com_get(doc, "GetTitle", default="") or "")
            assembly_path = str(com_get(doc, "GetPathName", default="") or "")
            opened = self._preload_component_document(path, configuration)
            if opened and assembly_title:
                # Opening the part makes it the active document; put the
                # assembly back so AddComponent5 and later calls target it.
                reactivated = self.activate_document(assembly_title)
                doc, err = self._require_assembly()
                if err or not reactivated.get("success"):
                    return self._result(False,
                        f"Preloaded {os.path.basename(path)} but the "
                        f"assembly '{assembly_title}' is no longer the "
                        f"active document ({reactivated.get('message')})",
                        SwErrors.swUnknownError)

            doc, err = self._require_assembly()
            if err:
                return err
            current_path = str(com_get(doc, "GetPathName", default="") or "")
            current_title = str(com_get(doc, "GetTitle", default="") or "")
            if (current_title != assembly_title or
                    os.path.normcase(os.path.abspath(current_path)) != os.path.normcase(os.path.abspath(assembly_path))):
                return self._result(False, "Active assembly identity changed during preload", SwErrors.swUnknownError)

            config_option = (SW_CONFIG_EXISTING_CONFIG if configuration
                             else SW_CONFIG_CURRENT_SELECTED)
            component = None
            try:
                component = doc.AddComponent5(
                    path, config_option, "", False, configuration or "",
                    x_m, y_m, z_m)
            except Exception as exc:
                logger.debug(f"AddComponent5 failed: {exc}")
            if component is None:
                try:
                    component = doc.AddComponent4(
                        path, configuration or "", x_m, y_m, z_m)
                except Exception as exc:
                    logger.debug(f"AddComponent4 failed: {exc}")

            com_get(doc, "EditRebuild3", default=False)

            after = self._iter_components(doc, top_level_only=True)
            new_names = [com_get(c, "Name2", default=None) for c in after]
            added = [n for n in new_names if n not in before]

            if not added:
                return self._result(False,
                    f"Component was not inserted from {path}. "
                    "The file may be unloadable or the configuration name "
                    "may not exist.",
                    SwErrors.swFeatureError,
                    {"path": path, "configuration": configuration,
                     "components": new_names, "preloaded": opened})

            if len(added) != 1 or not added[0]:
                return self._result(False, "Inserted component identity is ambiguous", SwErrors.swFeatureError,
                                    {"added": added, "model_changed": True})
            instance_name = added[0]
            resolved = self._find_component(doc, instance_name)

            fixed_state = None
            if fix and resolved is not None:
                fixed_state = self._set_component_fix_state(doc, resolved,
                                                            True)

            info = (self._component_info(resolved) if resolved is not None
                    else {"name": instance_name, "path": path})
            info["preloaded"] = opened
            if fix:
                info["fix_applied"] = fixed_state
                if fixed_state is not True:
                    return self._result(False, "Component inserted but requested fixed state was not verified",
                                        SwErrors.swFeatureError, {"component": info, "model_changed": True})

            return self._result(True,
                f"Inserted '{instance_name}' from {os.path.basename(path)}",
                SwErrors.swSuccess,
                {"component": info, "component_count": len(new_names)})
        except Exception as e:
            logger.error(f"insert_component error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def _preload_component_document(self, path: str,
                                    configuration: str = None) -> bool:
        """
        Open the referenced document silently so AddComponent5 can instance
        it. Returns True when this call opened it.
        """
        extension = os.path.splitext(path)[1].lower()
        doc_type = (int(SwDocumentTypes.swDocASSEMBLY) if extension == ".sldasm"
                    else int(SwDocumentTypes.swDocPART))
        try:
            specification = self._sw_app.GetOpenDocSpec(path)
            if specification is not None:
                specification.Silent = True
                specification.ReadOnly = True
                if configuration:
                    specification.ConfigurationName = configuration
                if self._sw_app.OpenDoc7(specification) is not None:
                    return True
        except Exception as exc:
            logger.debug(f"OpenDoc7 preload failed: {exc}")
        try:
            return self._sw_app.OpenDoc6(path, doc_type, 1, configuration or "", 0, 0) is not None
        except Exception as exc:
            logger.debug(f"OpenDoc6 preload failed: {exc}")
        return False

    def list_components(self, top_level_only: bool = True) -> Dict:
        """List the components of the active assembly."""
        try:
            doc, err = self._require_assembly()
            if err:
                return err

            components = [self._component_info(c)
                          for c in self._iter_components(doc, top_level_only)]
            return self._result(True, f"{len(components)} component(s)",
                SwErrors.swSuccess,
                {"components": components,
                 "top_level_only": bool(top_level_only)})
        except Exception as e:
            logger.error(f"list_components error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def _set_component_fix_state(self, doc, component, fixed: bool) -> Optional[bool]:
        """Fix or float one component; verified through IsFixed."""
        try:
            doc.ClearSelection2(True)
            select_data = create_select_data(doc, 0)
            if not component.Select4(False, select_data, False):
                return None
            if fixed:
                doc.FixComponent()
            else:
                doc.UnfixComponent()
        except Exception as exc:
            logger.debug(f"fix/unfix component failed: {exc}")
            return None
        finally:
            try:
                doc.ClearSelection2(True)
            except Exception:
                pass
        actual = com_get(component, "IsFixed", default=None)
        return None if actual is None else bool(actual)

    def set_component_fixed(self, name: str, fixed: bool = True) -> Dict:
        """
        Fix a component in place or let it float.

        FixComponent/UnfixComponent return nothing useful, so the resulting
        state is read back from IComponent2::IsFixed.
        """
        try:
            doc, err = self._require_assembly()
            if err:
                return err

            component = self._find_component(doc, name)
            if component is None:
                existing = [com_get(c, "Name2", default=None)
                            for c in self._iter_components(doc, False)]
                return self._result(False,
                    f"Component '{name}' not found. Existing: {existing}",
                    SwErrors.swSelectionError, {"existing_components": existing})

            actual = self._set_component_fix_state(doc, component, bool(fixed))
            if actual != bool(fixed):
                return self._result(False,
                    f"Component '{name}' could not be "
                    f"{'fixed' if fixed else 'floated'} (state is now "
                    f"{'fixed' if actual else 'float'})",
                    SwErrors.swUnknownError, {"fixed": actual})

            return self._result(True,
                f"Component '{name}' is now {'fixed' if actual else 'float'}",
                SwErrors.swSuccess, {"component": name, "fixed": actual})
        except Exception as e:
            logger.error(f"set_component_fixed error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    # ========================================================================
    # Mates
    # ========================================================================

    def add_mate(self, entity1: Any, entity2: Any, mate_type: str,
                 alignment: str = "closest", distance: float = None,
                 angle: float = None, flip: bool = False,
                 lock_rotation: bool = False, unit: str = None,
                 name: str = None) -> Dict:
        """
        Mate two references in the active assembly.

        Args:
            entity1, entity2: Mate references. See _resolve_mate_entity for
                the accepted forms (component plane/axis/face, ray pick, or
                a raw SelectByID2 name).
            mate_type: coincident, concentric, perpendicular, parallel,
                tangent, distance, angle, lock, width
            alignment: aligned, anti_aligned, closest
            distance: Distance value for a distance mate (user units)
            angle: Angle value in degrees for an angle mate
            flip: Flip the mate dimension direction
            lock_rotation: Lock rotation on a concentric mate
            unit: Unit for distance
            name: Optional name for the created mate feature
        """
        try:
            doc, err = self._require_assembly()
            if err:
                return err

            key = (mate_type or "").strip().lower()
            if key not in self.MATE_TYPES:
                return self._result(False,
                    f"Unknown mate_type '{mate_type}'. "
                    f"Supported: {sorted(self.MATE_TYPES)}",
                    SwErrors.swInvalidInput)
            align_key = (alignment or "closest").strip().lower()
            if align_key not in self.ALIGNMENTS:
                return self._result(False,
                    f"Unknown alignment '{alignment}'. "
                    f"Supported: {sorted(self.ALIGNMENTS)}",
                    SwErrors.swInvalidInput)

            if key == "distance" and distance is None:
                return self._result(False,
                    "A distance mate requires 'distance'",
                    SwErrors.swInvalidInput)
            if key == "angle" and angle is None:
                return self._result(False,
                    "An angle mate requires 'angle' (degrees)",
                    SwErrors.swInvalidInput)

            distance_m = (self._units.to_meters(float(distance), unit)
                          if distance is not None else 0.0)
            angle_rad = (float(angle) * 3.141592653589793 / 180.0
                         if angle is not None else 0.0)

            if not math.isfinite(distance_m) or not math.isfinite(angle_rad):
                return self._result(False, "Mate dimensions must be finite", SwErrors.swInvalidInput)

            doc.ClearSelection2(True)
            ok1, described1 = self._resolve_mate_entity(doc, entity1, mark=1,
                                                        append=False)
            if not ok1:
                doc.ClearSelection2(True)
                return self._result(False,
                    f"First mate reference failed: {described1.get('error')}",
                    SwErrors.swSelectionError, {"entity1": described1})
            ok2, described2 = self._resolve_mate_entity(doc, entity2, mark=1,
                                                        append=True)
            if not ok2:
                doc.ClearSelection2(True)
                return self._result(False,
                    f"Second mate reference failed: {described2.get('error')}",
                    SwErrors.swSelectionError,
                    {"entity1": described1, "entity2": described2})

            before = {info["name"] for info in
                      (self._mate_info(f) for f in self._iter_mate_features(doc))}

            mate, error_status, method = self._invoke_add_mate(
                doc, self.MATE_TYPES[key], self.ALIGNMENTS[align_key],
                bool(flip), distance_m, angle_rad, bool(lock_rotation))

            rebuilt = com_get(doc, "EditRebuild3", default=False)
            doc.ClearSelection2(True)

            after = [self._mate_info(f) for f in self._iter_mate_features(doc)]
            created = [info for info in after if info["name"] not in before]

            status_ok = (error_status is None
                         or int(error_status) == SW_ADD_MATE_NO_ERROR)
            if mate is None or not created:
                return self._result(False,
                    "Mate was not created "
                    f"(AddMate error status {error_status}). The references "
                    "may be incompatible with this mate type.",
                    SwErrors.swFeatureError,
                    {"entity1": described1, "entity2": described2,
                     "error_status": error_status, "method": method,
                     "mate_count": len(after)})

            if len(created) != 1 or not created[0]["name"]:
                return self._result(False, "Created mate identity is ambiguous", SwErrors.swFeatureError,
                                    {"created": created, "model_changed": True})
            info = created[0]
            if name:
                renamed = self._rename_mate_feature(doc, info["name"], name)
                if renamed:
                    info["name"] = renamed

            problems = self._whats_wrong(doc)
            mate_problems = [p for p in problems
                             if p.get("feature") == info["name"]]

            data = {"mate": info, "entity1": described1, "entity2": described2,
                    "error_status": error_status, "method": method,
                    "mate_count": len(after), "problems": problems}

            if not status_ok or mate_problems or not rebuilt:
                data["model_changed"] = True
                data["rebuild_ok"] = bool(rebuilt)
                return self._result(False,
                    f"Mate '{info['name']}' was created but is in error "
                    f"(status {error_status}). Delete it or change the "
                    "references.",
                    SwErrors.swFeatureError, data)

            return self._result(True,
                f"{key.capitalize()} mate '{info['name']}' created",
                SwErrors.swSuccess, data)
        except Exception as e:
            logger.error(f"add_mate error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def _invoke_add_mate(self, doc, mate_type: int, alignment: int,
                         flip: bool, distance_m: float, angle_rad: float,
                         lock_rotation: bool):
        """
        Call AddMate5, preferring the typed IAssemblyDoc wrapper because the
        ErrorStatus out-parameter does not marshal reliably through dynamic
        dispatch. Returns (mate, error_status, method_used).
        """
        typed_doc = typed(doc, "IAssemblyDoc")
        if typed_doc is not None:
            try:
                result = typed_doc.AddMate5(
                    mate_type, alignment, flip, distance_m, distance_m,
                    distance_m, 0, 0, angle_rad, angle_rad, angle_rad,
                    False, lock_rotation, 0)
                if isinstance(result, tuple):
                    mate, status = result[0], result[-1]
                else:
                    mate, status = result, None
                return mate, status, "typed_AddMate5"
            except Exception as exc:
                logger.debug(f"typed AddMate5 failed: {exc}")

        try:
            mate = doc.AddMate5(
                mate_type, alignment, flip, distance_m, distance_m,
                distance_m, 0, 0, angle_rad, angle_rad, angle_rad,
                False, lock_rotation, 0, 0)
            return mate, None, "dynamic_AddMate5"
        except Exception as exc:
            logger.debug(f"dynamic AddMate5 failed: {exc}")

        try:
            mate = doc.AddMate3(
                mate_type, alignment, flip, distance_m, distance_m,
                distance_m, 0, 0, angle_rad, angle_rad, angle_rad, False, 0)
            return mate, None, "dynamic_AddMate3"
        except Exception as exc:
            logger.debug(f"dynamic AddMate3 failed: {exc}")

        return None, None, "none"

    def _rename_mate_feature(self, doc, current: str,
                             requested: str) -> Optional[str]:
        """Rename a mate feature; returns the effective name or None."""
        if not current or not requested or current == requested:
            return None
        for feature in self._iter_mate_features(doc):
            if com_get(feature, "Name", default=None) != current:
                continue
            try:
                feature.Name = requested
            except Exception as exc:
                logger.debug(f"mate rename failed: {exc}")
                return None
            return com_get(feature, "Name", default=None)
        return None

    def list_mates(self) -> Dict:
        """List every mate in the active assembly with its type and state."""
        try:
            doc, err = self._require_assembly()
            if err:
                return err

            mates = [self._mate_info(f) for f in self._iter_mate_features(doc)]
            problems = self._whats_wrong(doc)
            broken = [m["name"] for m in mates
                      if any(p.get("feature") == m["name"] for p in problems)]

            return self._result(True, f"{len(mates)} mate(s)",
                SwErrors.swSuccess,
                {"mates": mates, "problems": problems,
                 "mates_in_error": broken})
        except Exception as e:
            logger.error(f"list_mates error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def delete_mate(self, name: str) -> Dict:
        """
        Delete a mate by feature name.

        DeleteSelection2 reports success even when the mate survives, so the
        mate list is read back.
        """
        try:
            doc, err = self._require_assembly()
            if err:
                return err
            if not name:
                return self._result(False, "name is required",
                                    SwErrors.swInvalidInput)

            existing = [m["name"] for m in
                        (self._mate_info(f) for f in self._iter_mate_features(doc))]
            if name not in existing:
                return self._result(False,
                    f"Mate '{name}' not found. Existing: {existing}",
                    SwErrors.swSelectionError, {"existing_mates": existing})

            doc.ClearSelection2(True)
            selected = select_by_id2(doc, name, "MATE")
            if not selected:
                doc.ClearSelection2(True)
                return self._result(False,
                    f"Mate '{name}' could not be selected",
                    SwErrors.swSelectionError)

            try:
                doc.Extension.DeleteSelection2(0)
            except Exception as exc:
                logger.debug(f"DeleteSelection2 failed: {exc}")
            com_get(doc, "EditRebuild3", default=False)
            doc.ClearSelection2(True)

            remaining = [m["name"] for m in
                         (self._mate_info(f) for f in self._iter_mate_features(doc))]
            if name in remaining:
                return self._result(False,
                    f"Mate '{name}' still exists after deletion",
                    SwErrors.swUnknownError, {"mates": remaining})

            return self._result(True, f"Mate '{name}' deleted",
                SwErrors.swSuccess,
                {"deleted": name, "mate_count": len(remaining)})
        except Exception as e:
            logger.error(f"delete_mate error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    # ========================================================================
    # Interference
    # ========================================================================

    def check_assembly_interference(self, coincident_is_interference: bool = False,
                                    unit: str = None) -> Dict:
        """
        Run the assembly-level interference check over all components.

        ToolsCheckInterference2 fills by-reference component and face arrays,
        so it is called through the typed IAssemblyDoc wrapper.

        Args:
            coincident_is_interference: Treat coincident faces as interference
            unit: Unit for reported volumes
        """
        try:
            doc, err = self._require_assembly()
            if err:
                return err

            raw_components = com_get(doc, "GetComponents", False, default=None)
            if raw_components is None:
                return self._result(False, "Component enumeration unavailable", SwErrors.swUnknownError)
            components = [c for c in raw_components if c is not None]
            if len(components) < 2:
                return self._result(True,
                    "Fewer than two components; nothing to check",
                    SwErrors.swSuccess,
                    {"interference_count": 0, "interferences": [],
                     "component_count": len(components)})

            typed_doc = typed(doc, "IAssemblyDoc")
            if typed_doc is None:
                return self._result(False,
                    "Typed IAssemblyDoc unavailable; interference check "
                    "cannot read its by-reference output arrays",
                    SwErrors.swUnknownError)

            try:
                result = typed_doc.ToolsCheckInterference2(
                    0, None, bool(coincident_is_interference))
            except Exception as exc:
                logger.debug(f"ToolsCheckInterference2 failed: {exc}")
                return self._result(False,
                    f"Interference check failed: {exc}",
                    SwErrors.swUnknownError)

            if result is None or isinstance(result, bool) or (isinstance(result, tuple) and (not result or result[0] is None or isinstance(result[0], bool))):
                return self._result(False, "Interference count unavailable", SwErrors.swUnknownError)
            if isinstance(result, tuple):
                count = int(result[0])
                comp_array = result[1] if len(result) > 1 else None
                face_array = result[2] if len(result) > 2 else None
            else:
                count, comp_array, face_array = int(result), None, None
            raw_count = result[0] if isinstance(result, tuple) else result
            if count < 0 or float(raw_count) != count:
                return self._result(False, "Invalid interference count", SwErrors.swUnknownError)

            unit_str = unit or self._units.default_unit.value
            interferences = []
            for index in range(count):
                entry = {"index": index, "components": [], "volume": None}
                try:
                    if comp_array:
                        pair = comp_array[index * 2:index * 2 + 2]
                        entry["components"] = [
                            com_get(c, "Name2", default=None) for c in pair
                            if c is not None]
                    if face_array and index < len(face_array):
                        face = face_array[index]
                        area = com_get(face, "GetArea", default=None)
                        if area is not None:
                            entry["face_area"] = self._units.from_meters(
                                self._units.from_meters(float(area), unit),
                                unit)
                except Exception as exc:
                    logger.debug(f"interference detail {index} failed: {exc}")
                interferences.append(entry)

            message = ("No interference detected" if count == 0 else
                       f"{count} interference(s) detected")
            return self._result(count == 0, message,
                SwErrors.swSuccess if count == 0 else SwErrors.swFeatureError,
                {"interference_count": count, "interferences": interferences,
                 "component_count": len(components), "unit": unit_str,
                 "coincident_is_interference": bool(coincident_is_interference)})
        except Exception as e:
            logger.error(f"check_assembly_interference error: {e}\n"
                         f"{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)
    # ========================================================================
    # Component editing
    # ========================================================================

    def _select_components(self, doc, names, mark=0, append=False):
        """
        Select components by name, returning (components, missing names).

        IComponent2.Select4 is used rather than SelectByID2 because a
        component's selection name depends on the assembly title, which
        differs between a saved and an unsaved assembly.
        """
        found, missing = [], []
        for index, name in enumerate(names or []):
            component = self._find_component(doc, name)
            if component is None:
                missing.append(name)
                continue
            selected = False
            try:
                typed_component = typed(component, "IComponent2") or component
                selected = bool(typed_component.Select4(
                    bool(append) or index > 0 or bool(found), None, False))
            except Exception as exc:
                logger.debug(f"Select4 failed for {name}: {exc}")
            if not selected:
                selected = bool(com_get(component, "Select2", True, int(mark),
                                        default=False))
            if selected:
                if mark:
                    com_get(doc.Extension, "SetSelectionMark", int(mark),
                            default=None)
                found.append(component)
            else:
                missing.append(name)
        return found, missing

    def _mates_referencing(self, doc, component) -> List[str]:
        """Names of the mates that use the given component."""
        target = str(com_get(component, "Name2", default="") or "")
        found = []
        for mate_feature in self._iter_mate_features(doc):
            mate = com_get(mate_feature, "GetSpecificFeature2", default=None)
            count = com_get(mate, "GetMateEntityCount", default=0)                 if mate is not None else 0
            for index in range(int(count or 0)):
                entity = com_get(mate, "MateEntity", index, default=None)
                reference = com_get(entity, "ReferenceComponent",
                                    default=None) if entity else None
                if reference is not None and str(com_get(
                        reference, "Name2", default="")) == target:
                    found.append(str(com_get(mate_feature, "Name",
                                             default="?")))
                    break
        return found

    def delete_component(self, name: str,
                         delete_children: bool = False,
                         dry_run: bool = False) -> Dict:
        """
        Delete a component from the assembly.

        Args:
            name: Component name as reported by list_components
            delete_children: Also delete features that depend on it
            dry_run: Only report which mates use the component; delete
                nothing
        """
        try:
            doc, err = self._require_assembly()
            if err:
                return err
            if not name:
                return self._result(False, "name is required",
                                    SwErrors.swInvalidInput)

            component = self._find_component(doc, name)
            if component is None:
                existing = [c["name"] for c in
                            (self._component_info(x)
                             for x in self._iter_components(doc, True))]
                return self._result(False,
                    f"Component '{name}' not found. Existing: {existing}",
                    SwErrors.swSelectionError, {"existing_components": existing})

            exact_name = com_get(component, "Name2", default=None)
            if not exact_name:
                return self._result(False, "Component identity unavailable", SwErrors.swSelectionError)
            mates = self._mates_referencing(doc, component)
            if dry_run:
                return self._result(True,
                    f"Dry run: deleting '{name}' would also remove "
                    f"{len(mates)} mate(s)", SwErrors.swSuccess,
                    {"dry_run": True, "component": name, "mates": mates,
                     "delete_children": delete_children})

            doc.ClearSelection2(True)
            found, missing = self._select_components(doc, [name])
            if missing:
                return self._result(False,
                    f"Component '{name}' could not be selected",
                    SwErrors.swSelectionError)

            options = 0
            if delete_children:
                options |= SW_DELETE_CHILDREN
            try:
                doc.Extension.DeleteSelection2(options)
            except Exception as exc:
                logger.debug(f"DeleteSelection2 failed: {exc}")

            doc.ClearSelection2(True)
            if self._find_component(doc, exact_name) is not None:
                return self._result(False,
                    f"Component '{name}' is still in the assembly. It may be "
                    "referenced by a mate or a pattern that must go first.",
                    SwErrors.swUnknownError, {"component": name})

            remaining = [self._component_info(c)["name"]
                         for c in self._iter_components(doc, True)]
            com_get(doc, "EditRebuild3", default=False)
            return self._result(True, f"Component '{name}' deleted",
                SwErrors.swSuccess,
                {"deleted": name, "remaining_components": remaining,
                 "component_count": len(remaining),
                 "mates_removed": mates})
        except Exception as e:
            logger.error(f"delete_component error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def replace_component(self, name: str, path: str,
                          configuration: str = None,
                          all_instances: bool = False,
                          reattach_mates: bool = True) -> Dict:
        """
        Replace a component with a different part or assembly.

        Args:
            name: Component to replace
            path: Path to the replacement .sldprt or .sldasm
            configuration: Configuration of the replacement; its last used
                one when omitted
            all_instances: Replace every instance of the same document
            reattach_mates: Try to reattach the existing mates
        """
        try:
            doc, err = self._require_assembly()
            if err:
                return err
            if not name or not path:
                return self._result(False, "name and path are required",
                                    SwErrors.swInvalidInput)

            path = os.path.abspath(path)
            if not os.path.exists(path):
                return self._result(False,
                    f"Replacement file not found: {path}",
                    SwErrors.swFileNotFoundError)

            component = self._find_component(doc, name)
            if component is None:
                existing = [self._component_info(c)["name"]
                            for c in self._iter_components(doc, True)]
                return self._result(False,
                    f"Component '{name}' not found. Existing: {existing}",
                    SwErrors.swSelectionError, {"existing_components": existing})

            before_path = com_get(component, "GetPathName", default=None)
            if before_path and os.path.normcase(os.path.abspath(before_path)) \
                    == os.path.normcase(path):
                return self._result(False,
                    f"Component '{name}' already references {path}",
                    SwErrors.swInvalidInput, {"path": before_path})

            before_names = {self._component_info(c)["name"] for c in self._iter_components(doc, True)
                            if os.path.normcase(os.path.abspath(com_get(c, "GetPathName", default="") or "")) == os.path.normcase(path)}
            self._preload_component_document(path, configuration)

            doc.ClearSelection2(True)
            found, missing = self._select_components(doc, [name])
            if missing:
                return self._result(False,
                    f"Component '{name}' could not be selected",
                    SwErrors.swSelectionError)

            assembly = typed(doc, "IAssemblyDoc") or doc
            api_error = None
            try:
                assembly.ReplaceComponents2(
                    path, configuration or "", bool(all_instances),
                    bool(configuration), bool(reattach_mates))
            except Exception as exc:
                api_error = str(exc)
                logger.debug(f"ReplaceComponents2 failed: {exc}")

            doc.ClearSelection2(True)
            com_get(doc, "EditRebuild3", default=False)

            # ReplaceComponents2 returns True for a replacement that silently
            # did nothing, so the component's document is what decides.
            replaced = [c for c in self._iter_components(doc, True)
                        if os.path.normcase(os.path.abspath(
                            com_get(c, "GetPathName", default="") or ""))
                        == os.path.normcase(path)
                        and self._component_info(c)["name"] not in before_names]
            if not replaced:
                return self._result(False,
                    f"Component '{name}' still references "
                    f"{before_path or 'its original document'}. The "
                    "replacement may have been rejected as incompatible.",
                    SwErrors.swUnknownError,
                    {"component": name, "requested": path,
                     "api_error": api_error})

            problems = self._whats_wrong(doc)
            info = self._component_info(replaced[0])
            return self._result(True,
                f"Component replaced with {os.path.basename(path)}",
                SwErrors.swSuccess,
                {"component": info, "previous_path": before_path,
                 "path": path, "instances_replaced": len(replaced),
                 "all_instances": bool(all_instances),
                 "problems": problems})
        except Exception as e:
            logger.error(f"replace_component error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def set_component_suppression(self, name: str,
                                  state: str = "resolved") -> Dict:
        """
        Suppress, resolve or lighten a component.

        Args:
            name: Component name
            state: suppressed, lightweight, resolved or fully_resolved
        """
        try:
            doc, err = self._require_assembly()
            if err:
                return err

            key = (state or "resolved").strip().lower()
            if key not in SUPPRESSION_STATES:
                return self._result(False,
                    f"Unknown state '{state}'. "
                    f"Supported: {sorted(SUPPRESSION_STATES)}",
                    SwErrors.swInvalidInput)

            component = self._find_component(doc, name)
            if component is None:
                existing = [self._component_info(c)["name"]
                            for c in self._iter_components(doc, True)]
                return self._result(False,
                    f"Component '{name}' not found. Existing: {existing}",
                    SwErrors.swSelectionError, {"existing_components": existing})

            before = com_get(component, "GetSuppression", default=None)
            doc.ClearSelection2(True)
            found, missing = self._select_components(doc, [name])
            if missing:
                return self._result(False,
                    f"Component '{name}' could not be selected",
                    SwErrors.swSelectionError)

            assembly = typed(doc, "IAssemblyDoc") or doc
            api_error = None
            try:
                assembly.SetComponentSuppression(SUPPRESSION_STATES[key])
            except Exception as exc:
                api_error = str(exc)
                logger.debug(f"SetComponentSuppression failed: {exc}")

            doc.ClearSelection2(True)
            component = self._find_component(doc, name)
            after = com_get(component, "GetSuppression", default=None) \
                if component is not None else None

            # Resolved and fully resolved are distinct requests that both
            # settle on a resolved component, so either satisfies either.
            resolved_pair = {SUPPRESSION_STATES["resolved"],
                             SUPPRESSION_STATES["fully_resolved"]}
            wanted = SUPPRESSION_STATES[key]
            ok = (after == wanted or
                  (wanted in resolved_pair and after in resolved_pair))
            if not ok:
                return self._result(False,
                    f"Component '{name}' is "
                    f"{SUPPRESSION_NAMES.get(after, after)} rather than {key}",
                    SwErrors.swUnknownError,
                    {"component": name, "requested": key,
                     "state": SUPPRESSION_NAMES.get(after, after),
                     "api_error": api_error})

            com_get(doc, "EditRebuild3", default=False)
            return self._result(True, f"Component '{name}' is now {key}",
                SwErrors.swSuccess,
                {"component": name, "state": SUPPRESSION_NAMES.get(after, after),
                 "previous_state": SUPPRESSION_NAMES.get(before, before)})
        except Exception as e:
            logger.error(f"set_component_suppression error: {e}\n"
                         f"{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def pattern_components(self, components: List[str],
                           pattern_type: str = "linear",
                           count: int = 3, spacing: float = 50.0,
                           direction_entity: str = None,
                           direction_edge_ray: Dict = None,
                           reverse: bool = False,
                           count2: int = 1, spacing2: float = 50.0,
                           direction2_entity: str = None,
                           direction2_edge_ray: Dict = None,
                           reverse2: bool = False,
                           equal_spacing: bool = True,
                           feature_name: str = None,
                           unit: str = None) -> Dict:
        """
        Pattern components linearly or about an axis.

        A component pattern is a feature of the assembly, so the same
        FeatureLinearPattern5/FeatureCircularPattern5 calls used for part
        features apply here, with the components as the seed. Selection
        marks: direction or axis 1 (and 2), seed components 4.

        Args:
            components: Component names to pattern
            pattern_type: linear or circular
            count, spacing: Instances and spacing along direction 1. For a
                circular pattern spacing is the angle in degrees, and is the
                total angle when equal_spacing is set.
            direction_entity: Name of the edge or axis giving the direction,
                e.g. 'Edge1' - or the axis for a circular pattern
            direction_edge_ray: Ray picking that edge instead, as
                {"origin": [x, y, z], "direction": [x, y, z]}
            count2, spacing2, direction2_*: Optional second direction,
                linear patterns only
            equal_spacing: Circular patterns only - spread instances evenly
                over the total angle
        """
        try:
            doc, err = self._require_assembly()
            if err:
                return err

            key = (pattern_type or "linear").strip().lower()
            if key not in ("linear", "circular"):
                return self._result(False,
                    f"Unknown pattern_type '{pattern_type}'. "
                    "Supported: linear, circular", SwErrors.swInvalidInput)
            if not components:
                return self._result(False,
                    "components is required: at least one seed component",
                    SwErrors.swInvalidInput)
            if not direction_entity and not direction_edge_ray:
                return self._result(False,
                    "A direction is required: pass direction_entity or "
                    "direction_edge_ray", SwErrors.swInvalidInput)
            if int(count) < 2:
                return self._result(False, "count must be at least 2",
                                    SwErrors.swInvalidInput)

            doc.ClearSelection2(True)
            if not self._select_direction(doc, direction_edge_ray,
                                          direction_entity, mark=1, unit=unit):
                return self._result(False,
                    "Could not select the pattern direction",
                    SwErrors.swSelectionError)

            has_dir2 = (key == "linear" and count2 and int(count2) > 1
                        and (direction2_entity or direction2_edge_ray))
            if key == "linear" and int(count2) > 1 and not has_dir2:
                doc.ClearSelection2(True)
                return self._result(False, "Second pattern direction is required", SwErrors.swInvalidInput)
            if has_dir2 and not self._select_direction(doc, direction2_edge_ray,
                                       direction2_entity, mark=2, unit=unit):
                doc.ClearSelection2(True)
                return self._result(False, "Could not select second pattern direction", SwErrors.swSelectionError)

            found, missing = self._select_components(doc, components,
                                                     mark=4, append=True)
            if missing:
                doc.ClearSelection2(True)
                return self._result(False,
                    f"Could not select seed component(s): {missing}",
                    SwErrors.swSelectionError, {"missing": missing})

            before = len(list(self._iter_components(doc, True)))
            fm = typed(doc.FeatureManager, "IFeatureManager") \
                or doc.FeatureManager

            feature = None
            api_error = None
            try:
                if key == "linear":
                    feature = fm.FeatureLinearPattern5(
                        int(count), self._units.to_meters(spacing, unit),
                        int(count2) if has_dir2 else 1,
                        self._units.to_meters(spacing2, unit),
                        bool(reverse), bool(reverse2), "", "",
                        False, False, False, False, False, False,
                        False, False, False, False, 0.0, 0.0, False, False)
                else:
                    feature = fm.FeatureCircularPattern5(
                        int(count), math.radians(float(spacing)),
                        bool(reverse), "", False, bool(equal_spacing),
                        False, False, False, False, 1, 0.0, "", False)
            except Exception as exc:
                api_error = str(exc)
                logger.debug(f"component pattern failed: {exc}")

            doc.ClearSelection2(True)
            com_get(doc, "EditRebuild3", default=False)
            after = len(list(self._iter_components(doc, True)))

            if feature is None or after <= before:
                return self._result(False,
                    f"The {key} component pattern produced no instances. The "
                    "direction entity may be unusable, or the spacing may "
                    "place every instance on the seed.",
                    SwErrors.swFeatureError,
                    {"pattern_type": key, "api_error": api_error,
                     "component_count": after})

            name = com_get(feature, "Name", default=None)
            if feature_name:
                renamed, rename_error = self._rename_feature_safe(
                    doc, feature, feature_name)
                if rename_error is None:
                    name = renamed

            return self._result(True,
                f"{key} component pattern created with "
                f"{after - before} new instance(s)",
                SwErrors.swSuccess,
                {"feature": name, "pattern_type": key,
                 "seed_components": components,
                 "instances_added": after - before,
                 "component_count": after,
                 "problems": self._whats_wrong(doc)})
        except Exception as e:
            logger.error(f"pattern_components error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    # ========================================================================
    # Exploded views
    # ========================================================================

    def _exploded_view_names(self, doc, configuration=None) -> List[str]:
        """Exploded view names of a configuration, or of the active one."""
        assembly = typed(doc, "IAssemblyDoc") or doc
        if configuration is None:
            configuration = com_get(
                com_get(doc, "GetActiveConfiguration", default=None),
                "Name", default="") or ""
        names = None
        try:
            names = assembly.GetExplodedViewNames2(configuration)
        except Exception as exc:
            logger.debug(f"GetExplodedViewNames2 failed: {exc}")
            names = com_get(doc, "GetExplodedViewNames", default=None)
        return [n for n in (names or []) if n]

    def explode_assembly(self, configuration: str = None) -> Dict:
        """
        Build an exploded view of the assembly automatically.

        AutoExplode spaces the components along the axis it judges best. It
        needs components that are mated rather than fixed in place, and it
        returns nothing to say whether it produced a view, so the
        configuration's exploded view list is what decides.

        Args:
            configuration: Configuration to explode; the active one when
                omitted
        """
        try:
            doc, err = self._require_assembly()
            if err:
                return err

            before = self._exploded_view_names(doc, configuration)
            assembly = typed(doc, "IAssemblyDoc") or doc
            api_error = None
            try:
                assembly.AutoExplode()
            except Exception as exc:
                api_error = str(exc)
                logger.debug(f"AutoExplode failed: {exc}")

            after = self._exploded_view_names(doc, configuration)
            created = [n for n in after if n not in before]
            if not created:
                return self._result(False,
                    "No exploded view was created. The assembly needs at "
                    "least two components, and a fully fixed assembly cannot "
                    "be exploded automatically.",
                    SwErrors.swFeatureError,
                    {"api_error": api_error, "exploded_views": after})

            return self._result(True,
                f"Exploded view '{created[-1]}' created", SwErrors.swSuccess,
                {"exploded_view": created[-1], "exploded_views": after,
                 "configuration": configuration})
        except Exception as e:
            logger.error(f"explode_assembly error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def show_exploded(self, show: bool = True, name: str = None) -> Dict:
        """
        Expand or collapse an exploded view.

        Args:
            show: True explodes, False collapses
            name: Exploded view to act on; the configuration's only one when
                omitted
        """
        try:
            doc, err = self._require_assembly()
            if err:
                return err

            names = self._exploded_view_names(doc)
            if not names:
                return self._result(False,
                    "The assembly has no exploded view. Create one with "
                    "explode_assembly first.", SwErrors.swSelectionError)
            if name and name not in names:
                return self._result(False,
                    f"Exploded view '{name}' not found. Existing: {names}",
                    SwErrors.swSelectionError, {"exploded_views": names})

            target = name or names[0]
            assembly = typed(doc, "IAssemblyDoc") or doc
            api_error = None
            try:
                assembly.ShowExploded2(bool(show), target)
            except Exception as exc:
                api_error = str(exc)
                logger.debug(f"ShowExploded2 failed: {exc}")
                try:
                    assembly.ShowExploded(bool(show))
                except Exception as fallback:
                    logger.debug(f"ShowExploded failed: {fallback}")

            state = com_get(doc, "IsExploded", default=None)
            if state is None or bool(state) != bool(show):
                return self._result(False,
                    f"Exploded view '{target}' did not "
                    f"{'explode' if show else 'collapse'}",
                    SwErrors.swUnknownError,
                    {"exploded_view": target, "exploded": None if state is None else bool(state),
                     "api_error": api_error})

            return self._result(True,
                f"Exploded view '{target}' "
                f"{'exploded' if show else 'collapsed'}",
                SwErrors.swSuccess,
                {"exploded_view": target, "exploded": bool(show),
                 "exploded_views": names})
        except Exception as e:
            logger.error(f"show_exploded error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def list_exploded_views(self, configuration: str = None) -> Dict:
        """List the exploded views of a configuration."""
        try:
            doc, err = self._require_assembly()
            if err:
                return err

            names = self._exploded_view_names(doc, configuration)
            return self._result(True, f"{len(names)} exploded view(s)",
                SwErrors.swSuccess,
                {"exploded_views": names,
                 "exploded": bool(com_get(doc, "IsExploded", default=False)),
                 "configuration": configuration})
        except Exception as e:
            logger.error(f"list_exploded_views error: {e}\n"
                         f"{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)
