"""
SolidWorks Configuration / Property / Material / Dimension / Equation Ops
--------------------------------------------------------------------------
Fills the gap versus other SolidWorks MCP implementations: configuration
management, custom (file) properties, material assignment, reading/writing
existing dimensions by name, equations/global variables, whole-document
mass properties, and forced rebuild.
"""

import logging
import math
import traceback
from typing import Dict, List, Optional

from ..constants import SwErrors, SwDocumentTypes
from .com_utils import com_get, typed

logger = logging.getLogger(__name__)


class ConfigPropertiesOperations:
    """
    Mixin class for configuration, custom property, material, dimension,
    equation and mass-property operations.

    Requires parent class to have:
    - get_active_doc(): Document access method
    - _result(): Result factory method
    - _units: UnitConverter instance
    """

    # ========================================================================
    # Configurations
    # ========================================================================

    def list_configurations(self) -> Dict:
        """List all configurations of the active document and the active one."""
        try:
            doc, err = self.get_active_doc()
            if err:
                return err

            mgr = com_get(doc, "ConfigurationManager", default=None)
            names = com_get(doc, "GetConfigurationNames", default=None)
            names = list(names) if names else []

            active_name = None
            active_cfg = com_get(mgr, "ActiveConfiguration", default=None)
            if active_cfg is not None:
                active_name = com_get(active_cfg, "Name", default=None)

            return self._result(True, f"{len(names)} configuration(s)",
                SwErrors.swSuccess,
                {"configurations": names, "active": active_name})
        except Exception as e:
            logger.error(f"list_configurations error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def activate_configuration(self, name: str) -> Dict:
        """Activate a configuration by name in the active document."""
        try:
            doc, err = self.get_active_doc()
            if err:
                return err
            if not name:
                return self._result(False, "name is required",
                    SwErrors.swInvalidInput)

            names = list(com_get(doc, "GetConfigurationNames", default=[]) or [])
            if name not in names:
                return self._result(False,
                    f"Configuration '{name}' not found. Existing: {names}",
                    SwErrors.swSelectionError, {"existing_configurations": names})

            com_get(doc, "ShowConfiguration2", name, default=False)
            # ShowConfiguration2's return value is unreliable when the
            # requested configuration is already active - verify by reading
            # the active configuration back instead of trusting it.
            mgr = com_get(doc, "ConfigurationManager", default=None)
            active_cfg = com_get(mgr, "ActiveConfiguration", default=None)
            new_active = com_get(active_cfg, "Name", default=None)
            if new_active != name:
                return self._result(False,
                    f"Configuration '{name}' could not be activated "
                    f"(active is now '{new_active}')", SwErrors.swUnknownError,
                    {"active": new_active})

            return self._result(True, f"Configuration '{name}' activated",
                SwErrors.swSuccess, {"active": name})
        except Exception as e:
            logger.error(f"activate_configuration error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    # ========================================================================
    # Custom (file) properties
    # ========================================================================

    def _custom_property_manager(self, doc, configuration: str = ""):
        if configuration:
            names = com_get(doc, "GetConfigurationNames", default=None)
            if names is None or configuration not in names:
                return None
        return com_get(doc.Extension, "CustomPropertyManager", configuration or "",
                       default=None)

    def list_custom_properties(self, configuration: str = "") -> Dict:
        """
        List custom properties. Empty configuration = document-level (file)
        properties; otherwise configuration-specific properties.
        """
        try:
            doc, err = self.get_active_doc()
            if err:
                return err

            cpm = self._custom_property_manager(doc, configuration)
            if cpm is None:
                return self._result(False, "CustomPropertyManager unavailable",
                    SwErrors.swUnknownError)

            names = com_get(cpm, "GetNames", default=None)
            names = list(names) if names else []

            props = []
            for nm in names:
                try:
                    # Get6's ByRef string out-params marshal incorrectly
                    # through dynamic dispatch (type mismatch); the simple
                    # Get(name) form returns the value directly and works.
                    val_out = cpm.Get(nm)
                    props.append({"name": nm, "value": val_out})
                except Exception:
                    props.append({"name": nm, "value": None})

            return self._result(True, f"{len(props)} custom propert{'y' if len(props)==1 else 'ies'}",
                SwErrors.swSuccess,
                {"properties": props,
                 "configuration": configuration or "<document>"})
        except Exception as e:
            logger.error(f"list_custom_properties error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    # swCustomInfoType_e (swconst.tlb)
    CUSTOM_PROPERTY_TYPES = {"text": 30, "date": 64, "number": 3,
                             "double": 5, "yes_no": 11}

    def set_custom_property(self, name: str, value: str,
                            configuration: str = "",
                            type: str = "text") -> Dict:
        """
        Set (create or overwrite) a custom property on the active document.
        type: text (default), number, double, date or yes_no.
        """
        try:
            doc, err = self.get_active_doc()
            if err:
                return err
            if not name:
                return self._result(False, "name is required",
                    SwErrors.swInvalidInput)

            cpm = self._custom_property_manager(doc, configuration)
            if cpm is None:
                return self._result(False, "CustomPropertyManager unavailable",
                    SwErrors.swUnknownError)

            type_key = str(type or "text").lower()
            if type_key not in self.CUSTOM_PROPERTY_TYPES:
                return self._result(False,
                    f"Unknown property type '{type}'. Use one of "
                    f"{sorted(self.CUSTOM_PROPERTY_TYPES)}",
                    SwErrors.swInvalidInput, {"type": type})
            com_get(cpm, "Add3", name, self.CUSTOM_PROPERTY_TYPES[type_key],
                    value, 2, default=None)

            # Add3's return code is unreliable - verify by reading the
            # property back instead of trusting it.
            readback = None
            try:
                readback = cpm.Get(name)
            except Exception:
                pass
            if type_key == "text":
                mismatch = readback != value
            elif type_key in ("number", "double"):
                from decimal import Decimal, InvalidOperation
                try:
                    requested, stored = Decimal(str(value)), Decimal(str(readback))
                    mismatch = not (requested.is_finite() and stored.is_finite() and requested == stored)
                except InvalidOperation:
                    mismatch = True
            elif type_key == "yes_no":
                aliases = {"yes": True, "true": True, "1": True,
                           "no": False, "false": False, "0": False}
                requested = aliases.get(str(value).strip().lower())
                stored = aliases.get(str(readback).strip().lower())
                mismatch = requested is None or stored is None or requested != stored
            else:
                # Date formatting is locale-dependent; retain presence check.
                mismatch = not readback
            if mismatch:
                return self._result(False,
                    f"Custom property '{name}' was not set as expected "
                    f"(read back: {readback!r})", SwErrors.swUnknownError,
                    {"name": name, "readback": readback})

            return self._result(True, f"Custom property '{name}' set",
                SwErrors.swSuccess,
                {"name": name, "value": value, "type": type_key,
                 "stored_value": readback,
                 "configuration": configuration or "<document>"})
        except Exception as e:
            logger.error(f"set_custom_property error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def delete_custom_property(self, name: str, configuration: str = "") -> Dict:
        """Delete a custom property from the active document."""
        try:
            doc, err = self.get_active_doc()
            if err:
                return err
            if not name:
                return self._result(False, "name is required",
                    SwErrors.swInvalidInput)

            cpm = self._custom_property_manager(doc, configuration)
            if cpm is None:
                return self._result(False, "CustomPropertyManager unavailable",
                    SwErrors.swUnknownError)

            names_before = list(com_get(cpm, "GetNames", default=[]) or [])
            if name not in names_before:
                return self._result(False, f"Property '{name}' not found",
                    SwErrors.swSelectionError, {"existing_properties": names_before})

            com_get(cpm, "Delete2", name, default=None)

            # Delete2's return code is unreliable - verify by reading the
            # property list back instead of trusting it.
            try:
                names_after = list(cpm.GetNames() or [])
            except Exception:
                return self._result(False, "Property deletion could not be verified",
                    SwErrors.swUnknownError, {"name": name, "model_changed": None})
            if name in names_after:
                return self._result(False,
                    f"Property '{name}' still present after Delete2",
                    SwErrors.swUnknownError)

            return self._result(True, f"Custom property '{name}' deleted",
                SwErrors.swSuccess, {"name": name})
        except Exception as e:
            logger.error(f"delete_custom_property error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    # ========================================================================
    # Material (Part documents)
    # ========================================================================

    def _require_part_doc(self, doc):
        """Material tools operate on IPartDoc only; return an error dict if not."""
        doc_type = com_get(doc, "GetType", default=-1)
        if doc_type != int(SwDocumentTypes.swDocPART):
            return self._result(False,
                "Material tools require a Part document (the active document "
                "is not a Part)", SwErrors.swInvalidInput)
        return None

    def _read_material(self, doc, configuration: str = ""):
        """
        Return (material, database) of a part. The dynamic-dispatch call fails
        on its ByRef out-params, so go through the typed IPartDoc wrapper,
        which returns (material, database).
        """
        try:
            got = typed(doc, "IPartDoc").GetMaterialPropertyName2(
                configuration or "")
        except Exception:
            return None, None
        if isinstance(got, (list, tuple)) and len(got) >= 2:
            return (got[0] or None), (got[1] or None)
        return None, None

    def get_material(self, configuration: str = "") -> Dict:
        """Get the material assigned to the active part."""
        try:
            doc, err = self.get_active_doc()
            if err:
                return err
            type_err = self._require_part_doc(doc)
            if type_err:
                return type_err

            material, database = self._read_material(doc, configuration)

            return self._result(True,
                f"Material: {material or '<none>'}", SwErrors.swSuccess,
                {"material": material, "database": database,
                 "configuration": configuration or "<active>"})
        except Exception as e:
            logger.error(f"get_material error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def set_material(self, material_name: str, configuration: str = "",
                     database: str = "SOLIDWORKS Materials") -> Dict:
        """Assign a material to the active part, e.g. '1060 Alloy', 'AISI 304'."""
        try:
            doc, err = self.get_active_doc()
            if err:
                return err
            type_err = self._require_part_doc(doc)
            if type_err:
                return type_err
            if not material_name:
                return self._result(False, "material_name is required",
                    SwErrors.swInvalidInput)

            doc.SetMaterialPropertyName2(configuration or "", database, material_name)

            # Verify by read-back: the call returns nothing and silently
            # ignores unknown material names.
            actual, _db = self._read_material(doc, configuration)
            if str(actual or "").strip().lower()                     != material_name.strip().lower():
                return self._result(False,
                    f"Material was not applied: requested '{material_name}' "
                    f"from '{database}', part has '{actual or '<none>'}'. "
                    f"Material names are localized to the SolidWorks UI "
                    f"language (e.g. '1060 Alaşım' in a Turkish install); "
                    f"copy the exact name from get_material of a part that "
                    f"already uses it.",
                    SwErrors.swInvalidInput,
                    {"requested": material_name, "actual": actual,
                     "database": database})

            return self._result(True,
                f"Material set to '{material_name}'", SwErrors.swSuccess,
                {"material": material_name, "database": database,
                 "configuration": configuration or "<active>"})
        except Exception as e:
            logger.error(f"set_material error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    # ========================================================================
    # Dimensions (read/write existing dimensions by name)
    # ========================================================================

    def get_dimension(self, dimension_name: str, unit: str = None) -> Dict:
        """
        Read an existing dimension's value. dimension_name uses the SolidWorks
        full name form, e.g. 'D1@Sketch1' or 'D1@Boss-Extrude1'.
        """
        try:
            doc, err = self.get_active_doc()
            if err:
                return err
            if not dimension_name:
                return self._result(False, "dimension_name is required",
                    SwErrors.swInvalidInput)

            dim = com_get(doc, "Parameter", dimension_name, default=None)
            if dim is None:
                return self._result(False,
                    f"Dimension '{dimension_name}' not found", SwErrors.swSelectionError)

            raw = com_get(dim, "SystemValue", default=None)
            if raw is None or not math.isfinite(float(raw)):
                return self._result(False,
                    f"Could not read SystemValue for '{dimension_name}'",
                    SwErrors.swUnknownError)

            unit_str = unit or self._units.default_unit.value
            value = self._units.from_meters(float(raw), unit)

            return self._result(True,
                f"{dimension_name} = {value} {unit_str}", SwErrors.swSuccess,
                {"dimension": dimension_name, "value": round(value, 6),
                 "unit": unit_str, "raw_system_value_m": float(raw)})
        except Exception as e:
            logger.error(f"get_dimension error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def set_dimension(self, dimension_name: str, value: float,
                      is_angle: bool = False, unit: str = None) -> Dict:
        """
        Change an existing dimension's value and rebuild. Linear values are
        in the given unit (default mm); angular values are in degrees.
        """
        try:
            doc, err = self.get_active_doc()
            if err:
                return err
            if not dimension_name:
                return self._result(False, "dimension_name is required",
                    SwErrors.swInvalidInput)

            dim = com_get(doc, "Parameter", dimension_name, default=None)
            if dim is None:
                return self._result(False,
                    f"Dimension '{dimension_name}' not found", SwErrors.swSelectionError)

            import math
            if is_angle:
                system_value = math.radians(float(value))
            else:
                system_value = self._units.to_meters(float(value), unit)

            if not math.isfinite(system_value):
                return self._result(False, "value must be a finite number",
                    SwErrors.swInvalidInput)

            # com_get(dim, "SystemValue", v) only READS the property and
            # silently ignores v, so the write must be explicit.
            # SetSystemValue3(value, swSetValue_InThisConfiguration=1, None)
            wrote = False
            dim_t = typed(dim, "IDimension")
            if dim_t is not None:
                try:
                    status = dim_t.SetSystemValue3(system_value, 1, None)
                    if status is not None and status != 0:
                        return self._result(False, "Dimension setter rejected the value",
                            SwErrors.swUnknownError, {"status": status})
                    wrote = True
                except Exception as exc:
                    logger.debug(f"SetSystemValue3 failed: {exc}")
                    return self._result(False, "Configuration-specific dimension write failed",
                        SwErrors.swUnknownError, {"model_changed": None})
            if not wrote:
                try:
                    dim.SystemValue = system_value
                except Exception as exc:
                    logger.debug(f"SystemValue assignment failed: {exc}")
                    return self._result(False, "Dimension write failed", SwErrors.swUnknownError)
            if not com_get(doc, "EditRebuild3", default=False):
                return self._result(False, "Dimension written but rebuild failed",
                    SwErrors.swUnknownError, {"model_changed": True})

            new_raw = com_get(dim, "SystemValue", default=None)
            if new_raw is None or not math.isfinite(float(new_raw)) or abs(float(new_raw) - system_value) > 1e-9:
                return self._result(False,
                    f"Dimension '{dimension_name}' was not changed "
                    f"(requested {system_value} m, read back {new_raw})",
                    SwErrors.swUnknownError,
                    {"requested_m": system_value, "readback_m": new_raw})
            readback = (math.degrees(float(new_raw)) if is_angle
                       else self._units.from_meters(float(new_raw), unit)) if new_raw is not None else None

            return self._result(True,
                f"{dimension_name} set to {value}"
                f"{' deg' if is_angle else ' ' + (unit or self._units.default_unit.value)}",
                SwErrors.swSuccess,
                {"dimension": dimension_name, "requested": value,
                 "readback": round(readback, 6) if readback is not None else None,
                 "is_angle": is_angle})
        except Exception as e:
            logger.error(f"set_dimension error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    # ========================================================================
    # Equations / global variables
    # ========================================================================

    def list_equations(self) -> Dict:
        """List the equations and global variables of the active document."""
        try:
            doc, err = self.get_active_doc()
            if err:
                return err

            eq_mgr = com_get(doc, "GetEquationMgr", default=None)
            if eq_mgr is None:
                return self._result(True, "0 equations", SwErrors.swSuccess,
                    {"equations": []})

            count = com_get(eq_mgr, "GetCount", default=0) or 0
            equations = []
            for i in range(int(count)):
                try:
                    text = eq_mgr.Equation(i)
                    equations.append({"index": i, "equation": text})
                except Exception:
                    equations.append({"index": i, "equation": None})

            return self._result(True, f"{len(equations)} equation(s)",
                SwErrors.swSuccess, {"equations": equations})
        except Exception as e:
            logger.error(f"list_equations error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def add_equation(self, equation: str) -> Dict:
        """
        Add an equation or global variable to the active document. Examples:
        '"Width" = 50mm' (global variable) or
        '"D1@Sketch1" = "Width" * 2' (equation referencing it).
        """
        try:
            doc, err = self.get_active_doc()
            if err:
                return err
            if not equation:
                return self._result(False, "equation is required",
                    SwErrors.swInvalidInput)

            eq_mgr = com_get(doc, "GetEquationMgr", default=None)
            if eq_mgr is None:
                return self._result(False, "EquationMgr unavailable",
                    SwErrors.swUnknownError)

            count_before = int(eq_mgr.GetCount())
            if count_before < 0:
                return self._result(False, "Invalid equation count", SwErrors.swUnknownError)
            new_index = eq_mgr.Add3(count_before, equation, False, 0)
            if not com_get(doc, "EditRebuild3", default=False):
                return self._result(False, "Equation edit rebuild failed",
                    SwErrors.swUnknownError, {"model_changed": None})

            count_after = int(eq_mgr.GetCount())
            if count_after <= count_before:
                return self._result(False,
                    f"Equation was not added (SolidWorks rejected it or this "
                    f"document does not support equations, e.g. an unsaved "
                    f"assembly): '{equation}'", SwErrors.swUnknownError,
                    {"equation": equation, "add3_return": new_index})

            stored = com_get(eq_mgr, "Equation", count_before, default=None)
            if count_after != count_before + 1 or stored is None or str(stored).strip() != equation.strip():
                return self._result(False, "Inserted equation could not be verified",
                    SwErrors.swUnknownError, {"model_changed": True, "actual": stored})
            return self._result(True, f"Equation added: {equation}",
                SwErrors.swSuccess, {"index": count_before, "equation": equation})
        except Exception as e:
            logger.error(f"add_equation error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def set_equation(self, index: int, equation: str) -> Dict:
        """Modify an existing equation by index (see list_equations)."""
        try:
            doc, err = self.get_active_doc()
            if err:
                return err
            if not equation:
                return self._result(False, "equation is required",
                    SwErrors.swInvalidInput)

            eq_mgr = com_get(doc, "GetEquationMgr", default=None)
            if eq_mgr is None:
                return self._result(False, "EquationMgr unavailable",
                    SwErrors.swUnknownError)

            count = int(com_get(eq_mgr, "GetCount", default=0) or 0)
            if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < count:
                return self._result(False,
                    f"Equation index {index} out of range (0..{count - 1})",
                    SwErrors.swInvalidInput, {"index": index, "count": count})

            eq_mgr.Equation = (int(index), equation)
            if not com_get(doc, "EditRebuild3", default=False):
                return self._result(False, "Equation edit rebuild failed",
                    SwErrors.swUnknownError, {"model_changed": None})

            stored = com_get(eq_mgr, "Equation", int(index), default=None)
            if stored is None or str(stored).strip() != equation.strip():
                return self._result(False,
                    f"Equation {index} not updated (still '{stored}')",
                    SwErrors.swUnknownError,
                    {"index": index, "requested": equation, "actual": stored})

            return self._result(True, f"Equation {index} updated",
                SwErrors.swSuccess, {"index": index, "equation": equation})
        except Exception as e:
            logger.error(f"set_equation error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def delete_equation(self, index: int) -> Dict:
        """Delete an equation by index (see list_equations)."""
        try:
            doc, err = self.get_active_doc()
            if err:
                return err

            eq_mgr = com_get(doc, "GetEquationMgr", default=None)
            if eq_mgr is None:
                return self._result(False, "EquationMgr unavailable",
                    SwErrors.swUnknownError)

            count = int(com_get(eq_mgr, "GetCount", default=0) or 0)
            if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < count:
                return self._result(False,
                    f"Equation index {index} out of range (0..{count - 1})",
                    SwErrors.swInvalidInput, {"index": index, "count": count})

            eq_mgr.Delete(int(index))
            if not com_get(doc, "EditRebuild3", default=False):
                return self._result(False, "Equation edit rebuild failed",
                    SwErrors.swUnknownError, {"model_changed": None})

            after = int(eq_mgr.GetCount())
            if after != count - 1:
                return self._result(False,
                    f"Equation {index} was not deleted",
                    SwErrors.swUnknownError, {"index": index, "count": count})

            return self._result(True, f"Equation {index} deleted",
                SwErrors.swSuccess, {"index": index})
        except Exception as e:
            logger.error(f"delete_equation error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    # ========================================================================
    # Mass properties (whole active document - Part or Assembly)
    # ========================================================================

    def get_mass_properties(self, unit: str = None,
                            include_moments: bool = False,
                            include_hidden: bool = False) -> Dict:
        """
        Mass, volume, surface area and centre of mass of the whole active
        Part or Assembly document (vs. body_volume, which is per-body and
        Part-only). include_moments adds density and the principal moments
        of inertia (kg*m^2) with their axes; include_hidden counts hidden
        bodies/components too.
        """
        try:
            doc, err = self.get_active_doc()
            if err:
                return err

            mp = com_get(doc.Extension, "CreateMassProperty", default=None)
            if mp is None:
                return self._result(False, "CreateMassProperty unavailable",
                    SwErrors.swUnknownError)

            if include_hidden:
                try:
                    mp.IncludeHiddenBodiesOrComponents = True
                except Exception as exc:
                    logger.debug("IncludeHiddenBodiesOrComponents: %s", exc)
                    return self._result(False, "Cannot include hidden geometry", SwErrors.swUnknownError)
                if not com_get(mp, "IncludeHiddenBodiesOrComponents", default=False):
                    return self._result(False, "Hidden geometry inclusion not verified", SwErrors.swUnknownError)

            k = self._units.from_meters(1.0, unit)
            unit_str = unit or self._units.default_unit.value

            mass = com_get(mp, "Mass", default=None)
            volume = com_get(mp, "Volume", default=None)
            surface_area = com_get(mp, "SurfaceArea", default=None)
            com = com_get(mp, "CenterOfMass", default=None)

            data = {
                "mass_kg": round(float(mass), 6) if mass is not None else None,
                "volume": round(float(volume) * k ** 3, 6) if volume is not None else None,
                "surface_area": round(float(surface_area) * k ** 2, 6) if surface_area is not None else None,
                "center_of_mass": [round(float(c) * k, 6) for c in com] if com else None,
                "unit": unit_str,
            }
            if include_moments:
                # NB: the SolidWorks API spells these "Principle..."
                density = com_get(mp, "Density", default=None)
                moments = com_get(mp, "PrincipleMomentsOfInertia",
                                  default=None)
                axes = com_get(mp, "PrincipleAxesOfInertia", default=None)
                tensor = com_get(mp, "GetMomentOfInertia", 0, default=None)
                data["density_kg_m3"] = (round(float(density), 6)
                                         if density is not None else None)
                data["principal_moments_kg_m2"] = (
                    [float(m) for m in moments] if moments else None)
                data["principal_axes"] = ([float(a) for a in axes]
                                          if axes else None)
                data["inertia_tensor_at_com_kg_m2"] = (
                    [float(v) for v in tensor] if tensor else None)

            for key, value in data.items():
                if key == "unit" or value is None:
                    continue
                values = value if isinstance(value, list) else [value]
                if not all(math.isfinite(v) for v in values):
                    return self._result(False, f"Nonfinite measurement: {key}", SwErrors.swUnknownError)
                if key in ("mass_kg", "volume", "surface_area", "density_kg_m3", "principal_moments_kg_m2") and any(v < 0 for v in values):
                    return self._result(False, f"Negative measurement: {key}", SwErrors.swUnknownError)
            for key, size in (("center_of_mass", 3), ("principal_moments_kg_m2", 3),
                              ("principal_axes", 9), ("inertia_tensor_at_com_kg_m2", 9)):
                if data.get(key) is not None and len(data[key]) != size:
                    return self._result(False, f"Invalid measurement shape: {key}", SwErrors.swUnknownError)
            if all(value is None for key, value in data.items() if key != "unit"):
                return self._result(False, "No mass measurements available", SwErrors.swUnknownError)

            return self._result(True,
                f"Mass {data['mass_kg']} kg, volume {data['volume']} {unit_str}^3",
                SwErrors.swSuccess, data)
        except Exception as e:
            logger.error(f"get_mass_properties error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    # ========================================================================
    # Bounding box (Part: bodies, Assembly: components)
    # ========================================================================

    def get_bounding_box(self, names: Optional[List[str]] = None,
                         visible_only: bool = False,
                         unit: str = None) -> Dict:
        """
        Bounding box of the active Part (union of solid body boxes) or
        Assembly (union of top-level component boxes). Read-only.

        IPartDoc.GetPartBox does not exist for assemblies, so assemblies use
        IComponent2.GetBox(True, False) per component.
        """
        try:
            doc, err = self.get_active_doc()
            if err:
                return err

            doc_type = com_get(doc, "GetType", default=-1)
            wanted = set(names) if names else None
            boxes = []     # (label, [x0,y0,z0,x1,y1,z1]) in meters
            seen = []

            if doc_type == int(SwDocumentTypes.swDocPART):
                for body in self._get_solid_bodies(doc, include_hidden=not visible_only):
                    nm = com_get(body, "Name", default="?")
                    seen.append(nm)
                    if wanted is not None and nm not in wanted:
                        continue
                    box = com_get(body, "GetBodyBox", default=None)
                    if box is None or len(box) != 6:
                        return self._result(False, f"Bounding box unavailable for {nm}", SwErrors.swUnknownError)
                    values = [float(v) for v in box]
                    if not all(math.isfinite(v) for v in values) or any(values[i] > values[i+3] for i in range(3)):
                        return self._result(False, f"Invalid bounding box for {nm}", SwErrors.swUnknownError)
                    boxes.append((nm, values))
            elif doc_type == int(SwDocumentTypes.swDocASSEMBLY):
                comps = com_get(doc, "GetComponents", True, default=None) or []
                for comp in comps:
                    c2 = typed(comp, "IComponent2") or comp
                    nm = com_get(c2, "Name2", default="?")
                    seen.append(nm)
                    if wanted is not None and nm not in wanted:
                        continue
                    if com_get(c2, "IsSuppressed", default=False):
                        continue
                    box = c2.GetBox(True, False)
                    if box is None or len(box) != 6:
                        return self._result(False, f"Bounding box unavailable for {nm}", SwErrors.swUnknownError)
                    values = [float(v) for v in box]
                    if not all(math.isfinite(v) for v in values) or any(values[i] > values[i+3] for i in range(3)):
                        return self._result(False, f"Invalid bounding box for {nm}", SwErrors.swUnknownError)
                    boxes.append((nm, values))
            else:
                return self._result(False,
                    "get_bounding_box supports Part and Assembly documents",
                    SwErrors.swInvalidInput)

            if wanted is not None:
                missing = sorted(wanted - {name for name, _ in boxes})
                if missing:
                    return self._result(False,
                        f"Not found: {missing}. Existing: {seen}",
                        SwErrors.swSelectionError,
                        {"existing": seen, "missing": missing})
            if not boxes:
                return self._result(False, "No geometry found for a bounding box",
                    SwErrors.swSelectionError, {"existing": seen})

            lo = [min(b[1][i] for b in boxes) for i in range(3)]
            hi = [max(b[1][i + 3] for b in boxes) for i in range(3)]
            conv = lambda v: round(self._units.from_meters(v, unit), 4)
            unit_str = unit or self._units.default_unit.value
            data = {
                "min": [conv(v) for v in lo],
                "max": [conv(v) for v in hi],
                "size": [conv(h - l) for l, h in zip(lo, hi)],
                "unit": unit_str,
                "items": len(boxes),
                "document_type": "assembly" if doc_type == int(SwDocumentTypes.swDocASSEMBLY) else "part",
            }
            return self._result(True,
                f"Bounding box size {data['size']} {unit_str}",
                SwErrors.swSuccess, data)
        except Exception as e:
            logger.error("get_bounding_box error: %s\n%s", e,
                         traceback.format_exc())
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    # ========================================================================
    # Rebuild
    # ========================================================================

    def rebuild_document(self, force: bool = False) -> Dict:
        """Rebuild the active document (Ctrl+B), or a full forced rebuild (Ctrl+Q)."""
        try:
            doc, err = self.get_active_doc()
            if err:
                return err

            if force:
                ok = com_get(doc, "ForceRebuild3", False, default=False)
            else:
                ok = com_get(doc, "EditRebuild3", default=False)

            kind = "Forced" if force else "Standard"
            if not ok:
                return self._result(False,
                    f"{kind} rebuild reported failure: the model has "
                    f"rebuild errors (use list_features / get_feature_status)",
                    SwErrors.swUnknownError,
                    {"force": force, "result": False})
            return self._result(True, f"{kind} rebuild done",
                SwErrors.swSuccess, {"force": force, "result": True})
        except Exception as e:
            logger.error(f"rebuild_document error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)
