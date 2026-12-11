"""
Workflow / control tools
------------------------
Selection control, undo, feature suppression, rollback bar, configurations
(add/delete), document switching, document units, measuring and the
rebuild-error list.

Every mutating operation verifies its effect by reading the state back,
because SolidWorks return codes are unreliable.
"""

import math
import logging
import traceback
from typing import Dict, List, Optional

import win32com.client
import pythoncom

from ..constants import SwErrors
from .com_utils import com_get, select_by_id2
from .config_properties import typed

logger = logging.getLogger(__name__)

# swFeatureSuppressionAction_e / swInConfigurationOpts_e / swMoveRollbackBarTo_e
# (values read from swconst.tlb)
SW_SUPPRESS_FEATURE = 0
SW_UNSUPPRESS_FEATURE = 1
SW_UNSUPPRESS_DEPENDENT = 2
SW_THIS_CONFIGURATION = 1
SW_ROLLBACK_TO_END = 1
SW_ROLLBACK_BEFORE_FEATURE = 3
SW_ROLLBACK_AFTER_FEATURE = 4

# swUserPreferenceIntegerValue_e
SW_UNITS_LINEAR = 47
SW_UNITS_ANGULAR = 51
LINEAR_UNIT_NAMES = {0: "mm", 1: "cm", 2: "m", 3: "in", 4: "ft",
                     5: "ft-in", 6: "angstrom", 7: "nm", 8: "micron",
                     9: "mil", 10: "uin"}
ANGULAR_UNIT_NAMES = {0: "degrees", 1: "degrees-minutes",
                      2: "degrees-minutes-seconds", 3: "radians"}


class WorkflowOperations:
    """Mixin on SolidWorksAutomation."""

    # ------------------------------------------------------------------
    # Selection
    # ------------------------------------------------------------------

    def _selection_count(self, doc) -> int:
        mgr = com_get(doc, "SelectionManager", default=None)
        if mgr is None:
            return -1
        try:
            return int(com_get(mgr, "GetSelectedObjectCount2", -1,
                               default=-1))
        except Exception:
            return -1

    def clear_selection(self) -> Dict:
        """Clear the current selection in the active document."""
        try:
            doc, err = self.get_active_doc()
            if err:
                return err
            before = self._selection_count(doc)
            doc.ClearSelection2(True)
            after = self._selection_count(doc)
            if after < 0:
                return self._result(False, "Cannot verify selection was cleared", SwErrors.swUnknownError)
            if after > 0:
                return self._result(False,
                    f"Selection was not cleared ({after} object(s) remain)",
                    SwErrors.swUnknownError, {"remaining": after})
            return self._result(True,
                f"Selection cleared ({max(before, 0)} object(s) removed)",
                SwErrors.swSuccess, {"cleared": max(before, 0)})
        except Exception as e:
            logger.error("clear_selection error: %s\n%s", e,
                         traceback.format_exc())
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def get_selection(self) -> Dict:
        """Describe what is currently selected (type code, name if any)."""
        try:
            doc, err = self.get_active_doc()
            if err:
                return err
            mgr = com_get(doc, "SelectionManager", default=None)
            count = self._selection_count(doc)
            if count < 0:
                return self._result(False, "Cannot read selection count", SwErrors.swUnknownError)
            items = []
            for index in range(1, max(count, 0) + 1):
                entry = {"index": index}
                try:
                    entry["type_code"] = int(com_get(
                        mgr, "GetSelectedObjectType3", index, -1, default=-1))
                except Exception:
                    entry["type_code"] = None
                try:
                    obj = com_get(mgr, "GetSelectedObject6", index, -1,
                                  default=None)
                    name = com_get(obj, "Name", default=None) \
                        if obj is not None else None
                    entry["name"] = name if isinstance(name, str) else None
                except Exception:
                    entry["name"] = None
                items.append(entry)
            return self._result(True, f"{max(count, 0)} object(s) selected",
                SwErrors.swSuccess, {"count": max(count, 0), "items": items})
        except Exception as e:
            logger.error("get_selection error: %s\n%s", e,
                         traceback.format_exc())
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def select_by_name(self, name: str, entity_type: str = "BODYFEATURE",
                       append: bool = False) -> Dict:
        """
        Select an entity by name (SelectByID2). entity_type is a
        SolidWorks type string: BODYFEATURE, PLANE, AXIS, COMPONENT,
        SKETCH, FACE, EDGE, VERTEX, SOLIDBODY, ...
        """
        try:
            doc, err = self.get_active_doc()
            if err:
                return err
            if not name:
                return self._result(False, "name is required",
                    SwErrors.swInvalidInput)
            before = self._selection_count(doc)
            ok = select_by_id2(doc, name, entity_type.upper(), append=append)
            after = self._selection_count(doc)
            if not ok or after <= (before if append else 0):
                return self._result(False,
                    f"Could not select '{name}' as {entity_type.upper()}",
                    SwErrors.swSelectionError,
                    {"name": name, "type": entity_type.upper()})
            return self._result(True, f"Selected '{name}'",
                SwErrors.swSuccess,
                {"name": name, "type": entity_type.upper(),
                 "selected_count": after})
        except Exception as e:
            logger.error("select_by_name error: %s\n%s", e,
                         traceback.format_exc())
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    # ------------------------------------------------------------------
    # Undo / suppression / rollback / rebuild errors
    # ------------------------------------------------------------------

    def _feature_count(self, doc) -> int:
        try:
            return len(self._feature_names(doc))
        except Exception:
            return -1

    def undo(self, steps: int = 1) -> Dict:
        """Undo the last N operations (EditUndo2)."""
        try:
            doc, err = self.get_active_doc()
            if err:
                return err
            steps = int(steps)
            if not 1 <= steps <= 50:
                return self._result(False, "steps must be between 1 and 50",
                    SwErrors.swInvalidInput, {"steps": steps})
            before = self._feature_count(doc)
            # Call directly so a COM exception cannot be swallowed by com_get.
            undo_result = doc.EditUndo2(steps)
            if undo_result is False:
                return self._result(False, "Undo rejected", SwErrors.swUnknownError)
            after = self._feature_count(doc)
            return self._result(True, f"Undo x{steps} requested",
                SwErrors.swSuccess,
                {"steps": steps, "features_before": before,
                 "features_after": after,
                 "changed": before != after})
        except Exception as e:
            logger.error("undo error: %s\n%s", e, traceback.format_exc())
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def _is_suppressed(self, feat, doc) -> Optional[bool]:
        value = com_get(feat, "IsSuppressed", default=None)
        if value is None:
            return None
        return bool(value)

    def _set_feature_suppression(self, feature_name: str,
                                 suppress: bool) -> Dict:
        doc, err = self.get_active_doc()
        if err:
            return err
        if not feature_name:
            return self._result(False, "feature_name is required",
                SwErrors.swInvalidInput)
        feat = self._find_feature(doc, feature_name)
        if feat is None:
            return self._result(False,
                f"Feature '{feature_name}' not found. "
                f"Existing: {self._feature_names(doc)[:40]}",
                SwErrors.swInvalidInput, {"feature": feature_name})
        verb = "suppressed" if suppress else "unsuppressed"
        was = self._is_suppressed(feat, doc)
        if was is not None and was == suppress:
            return self._result(True,
                f"Feature '{feature_name}' is already {verb}",
                SwErrors.swSuccess,
                {"feature": feature_name, "suppressed": suppress,
                 "changed": False})

        action = SW_SUPPRESS_FEATURE if suppress else SW_UNSUPPRESS_FEATURE
        try:
            com_get(feat, "SetSuppression2", action, SW_THIS_CONFIGURATION,
                    None, default=None)
        except Exception as e:
            logger.debug("SetSuppression2 failed: %s", e)
        # Re-find: the feature object may be replaced by the operation
        feat = self._find_feature(doc, feature_name) or feat
        now = self._is_suppressed(feat, doc)
        if now is None or now != suppress:
            return self._result(False,
                f"Feature '{feature_name}' was not {verb}",
                SwErrors.swFeatureError,
                {"feature": feature_name, "suppressed": now})
        return self._result(True, f"Feature '{feature_name}' {verb}",
            SwErrors.swSuccess,
            {"feature": feature_name, "suppressed": suppress,
             "changed": True})

    def suppress_feature(self, feature_name: str) -> Dict:
        """Suppress a feature in the active configuration."""
        try:
            return self._set_feature_suppression(feature_name, True)
        except Exception as e:
            logger.error("suppress_feature error: %s\n%s", e,
                         traceback.format_exc())
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def unsuppress_feature(self, feature_name: str) -> Dict:
        """Unsuppress a feature in the active configuration."""
        try:
            return self._set_feature_suppression(feature_name, False)
        except Exception as e:
            logger.error("unsuppress_feature error: %s\n%s", e,
                         traceback.format_exc())
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def set_rollback(self, position: str = "end",
                     feature_name: str = "") -> Dict:
        """
        Move the rollback bar: position 'end', 'before' or 'after'
        (the latter two need feature_name).
        """
        try:
            doc, err = self.get_active_doc()
            if err:
                return err
            position = (position or "end").lower()
            codes = {"end": SW_ROLLBACK_TO_END,
                     "before": SW_ROLLBACK_BEFORE_FEATURE,
                     "after": SW_ROLLBACK_AFTER_FEATURE}
            if position not in codes:
                return self._result(False,
                    "position must be 'end', 'before' or 'after'",
                    SwErrors.swInvalidInput, {"position": position})
            if position != "end":
                if not feature_name or self._find_feature(
                        doc, feature_name) is None:
                    return self._result(False,
                        f"feature_name '{feature_name}' not found",
                        SwErrors.swInvalidInput)
            fm = com_get(doc, "FeatureManager", default=None)
            if fm is None:
                return self._result(False, "FeatureManager unavailable",
                    SwErrors.swUnknownError)
            ok = com_get(fm, "EditRollback", codes[position],
                         feature_name or "", default=None)
            if ok is not True:
                return self._result(False, "Rollback move was not confirmed", SwErrors.swFeatureError,
                    {"position": position, "return_value": ok})
            return self._result(True,
                f"Rollback bar moved ({position}"
                f"{' ' + feature_name if feature_name else ''})",
                SwErrors.swSuccess,
                {"position": position, "feature": feature_name or None,
                 "return_value": ok if isinstance(ok, bool) else None})
        except Exception as e:
            logger.error("set_rollback error: %s\n%s", e,
                         traceback.format_exc())
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def list_rebuild_errors(self) -> Dict:
        """List features with rebuild errors or warnings (What's Wrong)."""
        try:
            doc, err = self.get_active_doc()
            if err:
                return err
            problems = self._whats_wrong(doc)
            return self._result(True,
                f"{len(problems)} problem(s)" if problems
                else "No rebuild errors or warnings",
                SwErrors.swSuccess,
                {"count": len(problems), "problems": problems})
        except Exception as e:
            logger.error("list_rebuild_errors error: %s\n%s", e,
                         traceback.format_exc())
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    # ------------------------------------------------------------------
    # Configurations
    # ------------------------------------------------------------------

    def _configuration_names(self, doc) -> List[str]:
        names = com_get(doc, "GetConfigurationNames", default=None)
        return list(names) if names else []

    def add_configuration(self, name: str, description: str = "",
                          alternate_name: str = "") -> Dict:
        """Add a configuration (does not activate it)."""
        try:
            doc, err = self.get_active_doc()
            if err:
                return err
            if not name or not name.strip():
                return self._result(False, "name is required",
                    SwErrors.swInvalidInput)
            if name in self._configuration_names(doc):
                return self._result(False,
                    f"Configuration '{name}' already exists",
                    SwErrors.swInvalidInput, {"name": name})
            mgr = com_get(doc, "ConfigurationManager", default=None)
            previous = com_get(com_get(mgr, "ActiveConfiguration",
                                       default=None), "Name", default=None)
            com_get(doc, "AddConfiguration3", name, description or "",
                    alternate_name or "", 0, default=None)
            if name not in self._configuration_names(doc):
                return self._result(False,
                    f"Configuration '{name}' was not created",
                    SwErrors.swUnknownError, {"name": name})
            # SolidWorks activates the new configuration; put the user's
            # previous one back and verify.
            restored = True
            if previous and previous != name:
                com_get(doc, "ShowConfiguration2", previous, default=None)
                now = com_get(com_get(mgr, "ActiveConfiguration",
                                      default=None), "Name", default=None)
                restored = (now == previous)
            return self._result(True, f"Configuration '{name}' added",
                SwErrors.swSuccess,
                {"name": name, "active": previous if restored else name,
                 "previous_active_restored": restored,
                 "configurations": self._configuration_names(doc)})
        except Exception as e:
            logger.error("add_configuration error: %s\n%s", e,
                         traceback.format_exc())
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def delete_configuration(self, name: str) -> Dict:
        """Delete a non-active configuration."""
        try:
            doc, err = self.get_active_doc()
            if err:
                return err
            names = self._configuration_names(doc)
            if name not in names:
                return self._result(False,
                    f"Configuration '{name}' not found. Existing: {names}",
                    SwErrors.swInvalidInput, {"name": name})
            mgr = com_get(doc, "ConfigurationManager", default=None)
            active = com_get(com_get(mgr, "ActiveConfiguration",
                                     default=None), "Name", default=None)
            if name == active:
                return self._result(False,
                    f"'{name}' is the active configuration; activate another "
                    f"one first", SwErrors.swInvalidInput, {"name": name})
            if len(names) <= 1:
                return self._result(False,
                    "Cannot delete the only configuration",
                    SwErrors.swInvalidInput, {"name": name})
            com_get(doc, "DeleteConfiguration2", name, default=None)
            if name in self._configuration_names(doc):
                return self._result(False,
                    f"Configuration '{name}' was not deleted",
                    SwErrors.swUnknownError, {"name": name})
            return self._result(True, f"Configuration '{name}' deleted",
                SwErrors.swSuccess,
                {"name": name,
                 "configurations": self._configuration_names(doc)})
        except Exception as e:
            logger.error("delete_configuration error: %s\n%s", e,
                         traceback.format_exc())
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    # ------------------------------------------------------------------
    # Documents
    # ------------------------------------------------------------------

    def activate_document(self, title: str) -> Dict:
        """Bring an already open document to the front (by title or path)."""
        try:
            if not self.app:
                return self._result(False, "Not connected to SolidWorks",
                    SwErrors.swNotConnected)
            if not title:
                return self._result(False, "title is required",
                    SwErrors.swInvalidInput)
            target = None
            doc = com_get(self.app, "GetFirstDocument", default=None)
            open_titles = []
            while doc is not None:
                doc_title = str(com_get(doc, "GetTitle", default="") or "")
                path = str(com_get(doc, "GetPathName", default="") or "")
                open_titles.append(doc_title)
                if title.lower() in (doc_title.lower(), path.lower()) or \
                        doc_title.lower().rsplit(".", 1)[0] == title.lower():
                    target = (doc, doc_title)
                    break
                doc = com_get(doc, "GetNext", default=None)
            if target is None:
                return self._result(False,
                    f"No open document matches '{title}'. Open: {open_titles}",
                    SwErrors.swInvalidInput, {"open": open_titles})
            errors = win32com.client.VARIANT(
                pythoncom.VT_BYREF | pythoncom.VT_I4, 0)
            try:
                self.app.ActivateDoc3(target[1], False, 0, errors)
            except Exception as e:
                logger.debug("ActivateDoc3 failed: %s", e)
            active = com_get(self.app, "ActiveDoc", default=None)
            active_title = str(com_get(active, "GetTitle", default="") or "")
            if active_title != target[1]:
                return self._result(False,
                    f"Could not activate '{target[1]}' (active: "
                    f"'{active_title}')", SwErrors.swUnknownError,
                    {"requested": target[1], "active": active_title})
            return self._result(True, f"Activated '{active_title}'",
                SwErrors.swSuccess, {"active": active_title})
        except Exception as e:
            logger.error("activate_document error: %s\n%s", e,
                         traceback.format_exc())
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    # ------------------------------------------------------------------
    # Units
    # ------------------------------------------------------------------

    def get_document_units(self) -> Dict:
        """Read the active document's linear and angular display units."""
        try:
            doc, err = self.get_active_doc()
            if err:
                return err
            linear = com_get(doc, "GetUserPreferenceIntegerValue",
                             SW_UNITS_LINEAR, default=None)
            angular = com_get(doc, "GetUserPreferenceIntegerValue",
                              SW_UNITS_ANGULAR, default=None)
            if linear is None:
                return self._result(False, "Could not read document units",
                    SwErrors.swUnknownError)
            return self._result(True,
                f"Linear: {LINEAR_UNIT_NAMES.get(int(linear), linear)}",
                SwErrors.swSuccess,
                {"linear": LINEAR_UNIT_NAMES.get(int(linear), int(linear)),
                 "linear_code": int(linear),
                 "angular": ANGULAR_UNIT_NAMES.get(
                     int(angular), angular) if angular is not None else None,
                 "angular_code": int(angular) if angular is not None
                 else None})
        except Exception as e:
            logger.error("get_document_units error: %s\n%s", e,
                         traceback.format_exc())
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    # ------------------------------------------------------------------
    # Measure
    # ------------------------------------------------------------------

    def measure(self, entities: Optional[List[Dict]] = None,
                unit: str = None) -> Dict:
        """
        Measure the selected entities (IMeasure). Give `entities` as
        [{"name": "Face<1>", "type": "FACE"}, ...] to select them first, or
        omit it to measure the current selection. Returns the values that
        apply to the selection (distance, angle, length, area, radius, ...).
        """
        try:
            doc, err = self.get_active_doc()
            if err:
                return err
            if entities:
                for position, spec in enumerate(entities):
                    if not isinstance(spec, dict) or not spec.get("name"):
                        return self._result(False,
                            f"entities[{position}] needs a 'name'",
                            SwErrors.swInvalidInput)
                doc.ClearSelection2(True)
                for position, spec in enumerate(entities):
                    kind = str(spec.get("type", "FACE")).upper()
                    if not select_by_id2(doc, spec["name"], kind,
                                         append=position > 0):
                        doc.ClearSelection2(True)
                        return self._result(False,
                            f"Could not select '{spec['name']}' ({kind})",
                            SwErrors.swSelectionError, {"entity": spec})
            if self._selection_count(doc) < 1:
                return self._result(False,
                    "Nothing selected: pass entities or select first",
                    SwErrors.swSelectionError)

            ext = typed(com_get(doc, "Extension", default=None),
                        "IModelDocExtension")
            measure = ext.CreateMeasure() if ext is not None else None
            if measure is None:
                return self._result(False, "CreateMeasure unavailable",
                    SwErrors.swUnknownError)
            if not measure.Calculate(None):
                return self._result(False,
                    "Measure could not be calculated for this selection",
                    SwErrors.swUnknownError)

            k = self._units.from_meters(1.0, unit)
            unit_str = unit or self._units.default_unit.value
            data = {"unit": unit_str}
            for key, scale in (("Distance", k), ("NormalDistance", k),
                               ("Length", k), ("Perimeter", k),
                               ("Radius", k), ("Diameter", k),
                               ("Area", k * k), ("Volume", k ** 3)):
                value = com_get(measure, key, default=None)
                if value is not None and float(value) >= 0 \
                        and math.isfinite(float(value)):
                    data[key.lower()] = round(float(value) * scale, 6)
            angle = com_get(measure, "Angle", default=None)
            if angle is not None and float(angle) >= 0:
                data["angle_deg"] = round(math.degrees(float(angle)), 6)
            return self._result(True, "Measured", SwErrors.swSuccess, data)
        except Exception as e:
            logger.error("measure error: %s\n%s", e, traceback.format_exc())
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)
