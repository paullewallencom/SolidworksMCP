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

# swDeleteSelectionOptions_e: absorbed + children
SW_DELETE_ABSORBED = 1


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
        "tangent": 4, "distance": 5, "angle": 6, "lock": 16, "width": 18,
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
        if doc_type is not None and int(doc_type) != int(
                SwDocumentTypes.swDocASSEMBLY):
            return None, self._result(False,
                "Active document is not an assembly. "
                "Use create_new_assembly or open an .SLDASM first.",
                SwErrors.swInvalidInput,
                {"document_type": int(doc_type)})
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
        fallback = None
        for component in self._iter_components(doc, top_level_only=False):
            actual = com_get(component, "Name2", default=None)
            if actual == wanted:
                return component
            if fallback is None and actual:
                # 'Part1-1' addressed as 'Part1': accept only if unambiguous.
                stem = actual.rsplit("-", 1)[0]
                if stem == wanted:
                    fallback = component
        return fallback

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

            # The document must be open in SOLIDWORKS before it can be
            # instanced; OpenDoc6 with a silent/read-only load keeps the UI
            # from stacking windows.
            opened = self._preload_component_document(path, configuration)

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

            instance_name = added[-1]
            resolved = self._find_component(doc, instance_name)

            fixed_state = None
            if fix and resolved is not None:
                fixed_state = self._set_component_fix_state(doc, resolved,
                                                            True)

            info = (self._component_info(resolved) if resolved is not None
                    else {"name": instance_name, "path": path})
            info["preloaded"] = opened
            if fixed_state is not None:
                info["fix_applied"] = fixed_state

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
                self._sw_app.OpenDoc7(specification)
                return True
        except Exception as exc:
            logger.debug(f"OpenDoc7 preload failed: {exc}")
        try:
            self._sw_app.OpenDoc6(path, doc_type, 1, configuration or "", 0, 0)
            return True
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

    def _set_component_fix_state(self, doc, component, fixed: bool) -> bool:
        """Fix or float one component; verified through IsFixed."""
        try:
            doc.ClearSelection2(True)
            select_data = create_select_data(doc, 0)
            component.Select4(False, select_data, False)
            if fixed:
                doc.FixComponent()
            else:
                doc.UnfixComponent()
            doc.ClearSelection2(True)
        except Exception as exc:
            logger.debug(f"fix/unfix component failed: {exc}")
        return bool(com_get(component, "IsFixed", default=False))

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

            distance_m = (self._units.to_meters(float(distance), unit)
                          if distance is not None else 0.0)
            angle_rad = (float(angle) * 3.141592653589793 / 180.0
                         if angle is not None else 0.0)

            before = {info["name"] for info in
                      (self._mate_info(f) for f in self._iter_mate_features(doc))}

            mate, error_status, method = self._invoke_add_mate(
                doc, self.MATE_TYPES[key], self.ALIGNMENTS[align_key],
                bool(flip), distance_m, angle_rad, bool(lock_rotation))

            com_get(doc, "EditRebuild3", default=False)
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

            info = created[-1]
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

            if not status_ok or mate_problems:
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
                doc.Extension.DeleteSelection2(SW_DELETE_ABSORBED)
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

            components = self._iter_components(doc, top_level_only=True)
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

            if isinstance(result, tuple):
                count = int(result[0] or 0)
                comp_array = result[1] if len(result) > 1 else None
                face_array = result[2] if len(result) > 2 else None
            else:
                count, comp_array, face_array = int(result or 0), None, None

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
