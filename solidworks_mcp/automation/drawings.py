"""
SolidWorks Drawing Operations
-----------------------------
Drawing documents: sheets, model views, standard three-view layouts, section
and detail views, model annotations, and bills of materials.

Before this module the server had no drawing coverage at all - IDrawingDoc
never appeared in the codebase - so a model could be built and exported but
never documented. export_file already writes .pdf, .dxf and .dwg through
SaveAs once a drawing exists, so this module covers everything up to that
point.

The recurring hazard is that the drawing APIs report success by returning an
object which may still be empty: CreateDrawViewFromModelView3 returns a view
for a model that is not loaded, and InsertModelAnnotations3 returns an array
even when it inserted nothing. Every operation here therefore re-reads the
sheet's view list, or the count of what was inserted, rather than trusting
the return value.
"""

import logging
import math
import os
import traceback
from typing import Any, Dict, List, Optional, Tuple

from ..constants import SwErrors, SwDocumentTypes
from .com_utils import com_get, select_by_id2, typed

logger = logging.getLogger(__name__)


# swDwgPaperSizes_e
PAPER_SIZES = {
    "a4": 6, "a4_landscape": 5, "a3": 8, "a2": 9, "a1": 10, "a0": 11,
    "a": 0, "b": 2, "c": 3, "d": 4, "e": 7, "custom": 12,
}

# swDwgTemplates_e: no sheet format
DWG_TEMPLATE_NONE = 13
DWG_TEMPLATE_CUSTOM = 12

# swImportModelItemsSource_e
IMPORT_FROM_ENTIRE_MODEL = 0

# swBomType_e
BOM_TYPES = {
    "parts_only": 1, "top_level_only": 2, "indented": 3, "flattened": 4,
}

# swNumberingType_e
NUMBERING_DETAILED = 1

# Annotation type bit flags (swInsertAnnotation_e)
ANNOTATION_TYPES = {
    "cosmetic_threads": 1,
    "datums": 2,
    "datum_targets": 4,
    "dimensions": 8,
    "geometric_tolerances": 32,
    "notes": 64,
    "surface_finish": 128,
    "axes": 512,
    "curves": 1024,
    "planes": 2048,
    "surfaces": 4096,
    "points": 8192,
    "origins": 16384,
    "dimensions_marked_for_drawing": 32768,
    "hole_wizard_profile_dimensions": 65536,
    "hole_wizard_location_dimensions": 131072,
    "dimensions_not_marked_for_drawing": 524288,
    "hole_callouts": 1048576,
    "welds": 256,
    "toleranced_dimensions": 16777216,
    "center_of_mass": 33554432,
}

# IModelDoc2 dimension methods. AddDimension2 is the smart dimension: it
# infers the type from what is selected, which is what a person gets by
# dragging with the dimension tool. The rest force a specific type.
DIMENSION_METHODS = {
    "smart": "AddDimension2",
    "horizontal": "AddHorizontalDimension2",
    "vertical": "AddVerticalDimension2",
    "radial": "AddRadialDimension2",
    "diameter": "AddDiameterDimension2",
}

# swDetailingBalloonLayout_e. Right is 5 and Left is 6, not the other way
# round - the pairs are not in the order the names suggest.
BALLOON_LAYOUTS = {
    "square": 1, "circle": 2, "top": 3, "bottom": 4, "right": 5, "left": 6,
}

# swBalloonStyle_e
BALLOON_STYLES = {
    "none": 0, "circular": 1, "triangle": 2, "hexagon": 3, "box": 4,
    "diamond": 5, "pentagon": 6, "split_circle": 7, "flag_pentagon": 8,
    "flag_triangle": 9, "underline": 10, "square": 11, "inspection": 13,
}

# swBalloonFit_e
BALLOON_SIZES = {
    "tightest": 0, "1_char": 1, "2_chars": 2, "3_chars": 3, "4_chars": 4,
    "5_chars": 5, "user_defined": 6,
}

# swBalloonTextContent_e
BALLOON_TEXT_CONTENT = {
    "custom": 0, "item_number": 1, "quantity": 2, "custom_properties": 3,
    "component_reference": 4, "part_number": 6, "file_name": 7,
}

# swCenterMarkStyle_e
CENTER_MARK_STYLES = {
    "single": 2, "linear_group": 3, "circular_group": 4,
}

# swAnnotationType_e, for reading annotations back
ANNOTATION_TYPE_CODES = {
    "datum_tag": 2, "display_dimension": 4, "note": 6, "surface_finish": 7,
    "gtol": 8, "center_mark": 13,
}
ANNOTATION_TYPE_NAMES = {v: k for k, v in ANNOTATION_TYPE_CODES.items()}

# swDetailViewStyle_e
DETAIL_STYLES = {
    "circle": 0, "profile": 1, "jagged_outline": 2,
    "with_leader": 3, "no_leader": 4, "connected": 5,
}


class DrawingOperations:
    """
    Mixin class for drawing documents.

    Requires parent class to have:
    - get_active_doc(): Document access method
    - _result(): Result factory method
    - _units: UnitConverter instance
    - _create_from_template(): Template-based document creation
    """

    # ========================================================================
    # Helpers
    # ========================================================================

    def _require_drawing(self) -> Tuple[Any, Optional[Dict]]:
        """Return the active document only when it is a drawing."""
        doc, err = self.get_active_doc()
        if err:
            return None, err

        doc_type = com_get(doc, "GetType", default=None)
        if doc_type is not None and int(doc_type) != int(
                SwDocumentTypes.swDocDRAWING):
            return None, self._result(False,
                "Active document is not a drawing. "
                "Use create_new_drawing or open a .SLDDRW first.",
                SwErrors.swInvalidInput,
                {"document_type": int(doc_type)})
        return doc, None

    def _sheet_view_names(self, doc) -> List[str]:
        """
        View names on the current sheet.

        GetViews returns one entry per sheet, each entry being the array of
        views on that sheet, with the sheet itself as the first element.
        """
        names = []
        sheets = com_get(doc, "GetViews", default=None)
        if not sheets:
            return names
        current = com_get(com_get(doc, "GetCurrentSheet", default=None),
                          "GetName", default=None)
        for sheet_views in sheets:
            if not sheet_views:
                continue
            entries = list(sheet_views)
            sheet_name = com_get(entries[0], "GetName", default=None)
            if current is not None and sheet_name != current:
                continue
            for view in entries[1:]:
                name = com_get(view, "Name", default=None)
                if name:
                    names.append(name)
        return names

    def _iter_views(self, doc, current_sheet_only: bool = True) -> List[Any]:
        """IView objects, by default only those on the current sheet."""
        views = []
        sheets = com_get(doc, "GetViews", default=None)
        if not sheets:
            return views
        current = com_get(com_get(doc, "GetCurrentSheet", default=None),
                          "GetName", default=None)
        for sheet_views in sheets:
            if not sheet_views:
                continue
            entries = list(sheet_views)
            sheet_name = com_get(entries[0], "GetName", default=None)
            if current_sheet_only and current is not None and \
                    sheet_name != current:
                continue
            views.extend(entries[1:])
        return views

    def _find_view(self, doc, name: str):
        """Find a drawing view by name across every sheet."""
        for view in self._iter_views(doc, current_sheet_only=False):
            if com_get(view, "Name", default=None) == name:
                return view
        return None

    def _view_info(self, view) -> Dict:
        """Serializable snapshot of one drawing view."""
        position = com_get(view, "Position", default=None)
        scale = com_get(view, "ScaleRatio", default=None)
        return {
            "name": com_get(view, "Name", default=None),
            "type": com_get(view, "Type", default=None),
            "position": [float(v) for v in position] if position else None,
            "scale": [float(v) for v in scale] if scale else None,
            "configuration": com_get(view, "ReferencedConfiguration",
                                     default=None),
            "document": com_get(com_get(view, "ReferencedDocument",
                                        default=None),
                                "GetPathName", default=None),
            "uses_sheet_scale": com_get(view, "UseSheetScale", default=None),
        }

    def _resolve_model_name(self, doc, model_path: str = None) -> Tuple[str, Optional[Dict]]:
        """
        Resolve which model a view should reference.

        The drawing APIs take a model path, and silently produce an empty
        view when that model is not open, so an explicit path is opened
        first and an omitted path falls back to a view already on the sheet.
        """
        if model_path:
            model_path = os.path.abspath(model_path)
            if not os.path.exists(model_path):
                return "", self._result(False,
                    f"Model file not found: {model_path}",
                    SwErrors.swFileNotFoundError)
            if not self._preload_drawing_model(model_path):
                return "", self._result(False, "Model preload failed", SwErrors.swFeatureError)
            return model_path, None

        for view in self._iter_views(doc, current_sheet_only=False):
            referenced = com_get(com_get(view, "ReferencedDocument",
                                         default=None),
                                 "GetPathName", default=None)
            if referenced:
                return referenced, None

        return "", self._result(False,
            "No model to reference. Pass model_path, or insert a view of "
            "the model first.", SwErrors.swInvalidInput)

    def _preload_drawing_model(self, path: str) -> bool:
        """Open the referenced model silently so a view can be built."""
        extension = os.path.splitext(path)[1].lower()
        doc_type = (int(SwDocumentTypes.swDocASSEMBLY)
                    if extension == ".sldasm"
                    else int(SwDocumentTypes.swDocPART))
        try:
            specification = self._sw_app.GetOpenDocSpec(path)
            if specification is not None:
                specification.Silent = True
                specification.ReadOnly = True
                if self._sw_app.OpenDoc7(specification) is not None:
                    return True
        except Exception as exc:
            logger.debug(f"OpenDoc7 preload failed: {exc}")
        try:
            return self._sw_app.OpenDoc6(path, doc_type, 3, "", 0, 0) is not None
        except Exception as exc:
            logger.debug(f"OpenDoc6 preload failed: {exc}")
        return False

    # ========================================================================
    # Documents and sheets
    # ========================================================================

    def _sheet_parameters(self, key, width, height, numerator, denominator, unit):
        """Validate and convert sheet inputs before creating or editing a document."""
        if key == "custom" and (width is None or height is None):
            raise ValueError("A custom paper size needs width and height")
        try:
            width_m = self._units.to_meters(float(width), unit) if width is not None else 0.0
            height_m = self._units.to_meters(float(height), unit) if height is not None else 0.0
            numerator, denominator = float(numerator), float(denominator)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("Sheet dimensions and scale must be numeric") from exc
        if not all(math.isfinite(v) for v in (width_m, height_m, numerator, denominator)):
            raise ValueError("Sheet dimensions and scale must be finite")
        if width_m < 0 or height_m < 0 or (key == "custom" and
                                          (width_m == 0 or height_m == 0)):
            raise ValueError("Custom sheet dimensions must be positive; other dimensions cannot be negative")
        if numerator <= 0 or denominator <= 0:
            raise ValueError("Sheet scale numerator and denominator must be positive")
        return width_m, height_m, numerator, denominator

    def create_new_drawing(self, paper_size: str = "a3",
                           width: float = None, height: float = None,
                           scale_numerator: float = 1.0,
                           scale_denominator: float = 1.0,
                           first_angle: bool = False,
                           sheet_format: str = None,
                           unit: str = None) -> Dict:
        """
        Create a new drawing document from the configured drawing template.

        Args:
            paper_size: a4, a3, a2, a1, a0, a, b, c, d, e, or custom
            width, height: Sheet size in user units, required for 'custom'
            scale_numerator, scale_denominator: Sheet scale
            first_angle: Use first-angle projection instead of third-angle
            sheet_format: Path to a .slddrt sheet format, or None for the
                template's own
        """
        try:
            if not self.is_connected:
                connected = self.connect()
                if not connected["success"]:
                    return connected

            key = (paper_size or "a3").strip().lower()
            if key not in PAPER_SIZES:
                return self._result(False,
                    f"Unknown paper_size '{paper_size}'. "
                    f"Supported: {sorted(PAPER_SIZES)}",
                    SwErrors.swInvalidInput)
            try:
                width_m, height_m, numerator, denominator = self._sheet_parameters(
                    key, width, height, scale_numerator, scale_denominator, unit)
            except ValueError as exc:
                return self._result(False, str(exc), SwErrors.swInvalidInput)

            doc, template_info = self._create_from_template("drawing")
            if doc is None:
                return template_info

            sheet_applied = False
            drawing = typed(doc, "IDrawingDoc") or doc
            sheet = com_get(doc, "GetCurrentSheet", default=None)
            sheet_name = com_get(sheet, "GetName", default="Sheet1")
            try:
                sheet_applied = bool(drawing.SetupSheet5(
                    sheet_name,
                    PAPER_SIZES[key],
                    DWG_TEMPLATE_CUSTOM if sheet_format else DWG_TEMPLATE_NONE,
                    numerator, denominator,
                    bool(first_angle),
                    sheet_format or "",
                    width_m, height_m, "", True))
            except Exception as exc:
                logger.debug(f"SetupSheet5 failed: {exc}")

            title = self._get_doc_title(doc)
            return self._result(True, f"Created drawing: {title}",
                SwErrors.swSuccess,
                {"name": title, "type": "Drawing", "paper_size": key,
                 "sheet_setup_applied": sheet_applied,
                 "first_angle": bool(first_angle),
                 "scale": [numerator, denominator],
                 **(template_info or {})})
        except Exception as e:
            logger.error(f"create_new_drawing error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def list_sheets(self) -> Dict:
        """List the sheets of the active drawing and the active one."""
        try:
            doc, err = self._require_drawing()
            if err:
                return err

            names = com_get(doc, "GetSheetNames", default=None)
            names = list(names) if names else []
            active = com_get(com_get(doc, "GetCurrentSheet", default=None),
                             "GetName", default=None)
            return self._result(True, f"{len(names)} sheet(s)",
                SwErrors.swSuccess, {"sheets": names, "active": active})
        except Exception as e:
            logger.error(f"list_sheets error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def activate_sheet(self, name: str) -> Dict:
        """
        Activate a sheet by name.

        ActivateSheet's return value does not distinguish "already active"
        from "failed", so the active sheet is read back.
        """
        try:
            doc, err = self._require_drawing()
            if err:
                return err
            if not name:
                return self._result(False, "name is required",
                                    SwErrors.swInvalidInput)

            names = list(com_get(doc, "GetSheetNames", default=[]) or [])
            if name not in names:
                return self._result(False,
                    f"Sheet '{name}' not found. Existing: {names}",
                    SwErrors.swSelectionError, {"existing_sheets": names})

            com_get(doc, "ActivateSheet", name, default=False)
            active = com_get(com_get(doc, "GetCurrentSheet", default=None),
                             "GetName", default=None)
            if active != name:
                return self._result(False,
                    f"Sheet '{name}' could not be activated "
                    f"(active is now '{active}')",
                    SwErrors.swUnknownError, {"active": active})

            return self._result(True, f"Sheet '{name}' activated",
                SwErrors.swSuccess, {"active": active})
        except Exception as e:
            logger.error(f"activate_sheet error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def add_sheet(self, name: str = None, paper_size: str = "a3",
                  width: float = None, height: float = None,
                  scale_numerator: float = 1.0,
                  scale_denominator: float = 1.0,
                  first_angle: bool = False, sheet_format: str = None,
                  unit: str = None) -> Dict:
        """Add a sheet to the active drawing and verify it appeared."""
        try:
            doc, err = self._require_drawing()
            if err:
                return err

            key = (paper_size or "a3").strip().lower()
            if key not in PAPER_SIZES:
                return self._result(False,
                    f"Unknown paper_size '{paper_size}'. "
                    f"Supported: {sorted(PAPER_SIZES)}",
                    SwErrors.swInvalidInput)

            try:
                width_m, height_m, numerator, denominator = self._sheet_parameters(
                    key, width, height, scale_numerator, scale_denominator, unit)
            except ValueError as exc:
                return self._result(False, str(exc), SwErrors.swInvalidInput)

            before = list(com_get(doc, "GetSheetNames", default=[]) or [])
            drawing = typed(doc, "IDrawingDoc") or doc
            try:
                drawing.NewSheet4(
                    name or "", PAPER_SIZES[key],
                    DWG_TEMPLATE_CUSTOM if sheet_format else DWG_TEMPLATE_NONE,
                    numerator, denominator,
                    bool(first_angle), sheet_format or "",
                    width_m, height_m, "", 0.0, 0.0, 0.0, 0.0, 0, 0)
            except Exception as exc:
                logger.debug(f"NewSheet4 failed: {exc}")

            after = list(com_get(doc, "GetSheetNames", default=[]) or [])
            added = [n for n in after if n not in before]
            if not added:
                return self._result(False,
                    "Sheet was not added", SwErrors.swUnknownError,
                    {"sheets": after})

            return self._result(True, f"Sheet '{added[-1]}' added",
                SwErrors.swSuccess,
                {"sheet": added[-1], "sheets": after})
        except Exception as e:
            logger.error(f"add_sheet error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    # ========================================================================
    # Views
    # ========================================================================

    def insert_drawing_view(self, view_name: str = "*Front",
                            x: float = 100.0, y: float = 150.0,
                            model_path: str = None,
                            scale_numerator: float = None,
                            scale_denominator: float = None,
                            name: str = None, unit: str = None) -> Dict:
        """
        Place a single model view on the current sheet.

        Args:
            view_name: Named model view: *Front, *Top, *Right, *Left, *Back,
                *Bottom, *Isometric, *Dimetric, *Trimetric, *Current, or a
                custom view name
            x, y: Sheet position in user units
            model_path: Model to reference; the first referenced model on the
                drawing is used when omitted
            scale_numerator, scale_denominator: View scale; the sheet scale
                is kept when omitted
            name: Optional name for the created view
        """
        try:
            doc, err = self._require_drawing()
            if err:
                return err

            x_m = self._units.to_meters(float(x), unit)
            y_m = self._units.to_meters(float(y), unit)
            if not all(math.isfinite(v) for v in (x_m, y_m)):
                return self._result(False, "View position must be finite", SwErrors.swInvalidInput)
            if scale_numerator is not None or scale_denominator is not None:
                if not all(v is not None and math.isfinite(float(v)) and float(v) > 0
                           for v in (scale_numerator, scale_denominator)):
                    return self._result(False, "Both scale values must be positive and finite", SwErrors.swInvalidInput)
            model_name, model_error = self._resolve_model_name(doc, model_path)
            if model_error:
                return model_error

            before = set(self._sheet_view_names(doc))

            drawing = typed(doc, "IDrawingDoc") or doc
            api_error = None
            try:
                drawing.CreateDrawViewFromModelView3(
                    model_name, view_name or "*Front", x_m, y_m, 0.0)
            except Exception as exc:
                api_error = str(exc)
                logger.debug(f"CreateDrawViewFromModelView3 failed: {exc}")

            after = self._sheet_view_names(doc)
            created = [n for n in after if n not in before]
            if not created:
                return self._result(False,
                    f"View '{view_name}' was not created. The model may not "
                    "be loaded, or the named view may not exist in it.",
                    SwErrors.swFeatureError,
                    {"model": model_name, "view_name": view_name,
                     "api_error": api_error, "views": after})

            view = self._find_view(doc, created[-1])
            if scale_numerator is not None or scale_denominator is not None:
                if view is None or not self._apply_view_scale(view, scale_numerator, scale_denominator):
                    return self._result(False, "View created but scale could not be verified",
                        SwErrors.swFeatureError, {"model_changed": True, "views": created})
            if name and view is not None:
                try:
                    view.Name = name
                except Exception as exc:
                    logger.debug(f"view rename failed: {exc}")

            info = self._view_info(view) if view is not None else {
                "name": created[-1]}
            return self._result(True,
                f"View '{info['name']}' placed from {view_name}",
                SwErrors.swSuccess,
                {"view": info, "model": model_name, "view_count": len(after)})
        except Exception as e:
            logger.error(f"insert_drawing_view error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def insert_standard_views(self, model_path: str = None,
                              first_angle: bool = False) -> Dict:
        """
        Place the standard three-view layout of a model on the current sheet.

        Args:
            model_path: Model to reference; the first referenced model on the
                drawing is used when omitted
            first_angle: Use first-angle projection instead of third-angle
        """
        try:
            doc, err = self._require_drawing()
            if err:
                return err

            model_name, model_error = self._resolve_model_name(doc, model_path)
            if model_error:
                return model_error

            before = set(self._sheet_view_names(doc))
            drawing = typed(doc, "IDrawingDoc") or doc
            api_error = None
            try:
                if first_angle:
                    drawing.Create1stAngleViews2(model_name)
                else:
                    drawing.Create3rdAngleViews2(model_name)
            except Exception as exc:
                api_error = str(exc)
                logger.debug(f"standard views failed: {exc}")

            after = self._sheet_view_names(doc)
            created = [n for n in after if n not in before]
            if len(created) != 3:
                return self._result(False,
                    "Standard views were not created completely.", SwErrors.swFeatureError,
                    {"model": model_name, "api_error": api_error,
                     "views": after})

            return self._result(True,
                f"{len(created)} standard view(s) placed",
                SwErrors.swSuccess,
                {"views": created, "model": model_name,
                 "first_angle": bool(first_angle),
                 "view_count": len(after)})
        except Exception as e:
            logger.error(f"insert_standard_views error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def _apply_view_scale(self, view, numerator: float,
                          denominator: float) -> bool:
        """Set a view's own scale and confirm it took effect."""
        try:
            numerator, denominator = float(numerator), float(denominator)
            if not all(math.isfinite(v) and v > 0 for v in (numerator, denominator)):
                return False
            view.UseSheetScale = False
            view.ScaleRatio = [float(numerator), float(denominator)]
        except Exception as exc:
            logger.debug(f"view scale failed: {exc}")
            return False
        ratio = com_get(view, "ScaleRatio", default=None)
        if not ratio or len(ratio) != 2 or com_get(view, "UseSheetScale", default=None) != False:
            return False
        return (abs(float(ratio[0]) - float(numerator)) < 1e-9 and
                abs(float(ratio[1]) - float(denominator)) < 1e-9)

    def set_view_scale(self, view_name: str, numerator: float = 1.0,
                       denominator: float = 1.0) -> Dict:
        """Set the scale of one drawing view, verified by reading it back."""
        try:
            doc, err = self._require_drawing()
            if err:
                return err

            view = self._find_view(doc, view_name)
            if view is None:
                existing = self._sheet_view_names(doc)
                return self._result(False,
                    f"View '{view_name}' not found. Existing: {existing}",
                    SwErrors.swSelectionError, {"existing_views": existing})

            applied = self._apply_view_scale(view, numerator, denominator)
            info = self._view_info(view)
            if not applied:
                return self._result(False,
                    f"Scale of '{view_name}' could not be set "
                    f"(scale is now {info.get('scale')})",
                    SwErrors.swUnknownError, {"view": info})

            return self._result(True,
                f"View '{view_name}' scaled {numerator}:{denominator}",
                SwErrors.swSuccess, {"view": info})
        except Exception as e:
            logger.error(f"set_view_scale error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def list_drawing_views(self, current_sheet_only: bool = True) -> Dict:
        """List drawing views with position, scale and referenced model."""
        try:
            doc, err = self._require_drawing()
            if err:
                return err

            views = [self._view_info(v)
                     for v in self._iter_views(doc, current_sheet_only)]
            return self._result(True, f"{len(views)} view(s)",
                SwErrors.swSuccess,
                {"views": views,
                 "current_sheet_only": bool(current_sheet_only)})
        except Exception as e:
            logger.error(f"list_drawing_views error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def insert_section_view(self, parent_view: str,
                            line_start: List[float],
                            line_end: List[float],
                            x: float, y: float, label: str = None,
                            section_depth: float = 0.0,
                            unit: str = None) -> Dict:
        """
        Cut a section view through an existing view.

        A section view is driven by a sketch line on the parent view, so the
        line is drawn on the sheet first and then selected; passing only a
        placement point would leave SolidWorks with nothing to cut along.

        Args:
            parent_view: Name of the view to section
            line_start, line_end: Section line endpoints [x, y] in sheet
                coordinates, user units
            x, y: Placement of the resulting section view, user units
            label: Section label, e.g. 'A'
            section_depth: Depth for a partial section; 0 cuts through
        """
        try:
            doc, err = self._require_drawing()
            if err:
                return err

            view = self._find_view(doc, parent_view)
            if view is None:
                existing = self._sheet_view_names(doc)
                return self._result(False,
                    f"Parent view '{parent_view}' not found. "
                    f"Existing: {existing}",
                    SwErrors.swSelectionError, {"existing_views": existing})

            if not line_start or not line_end or len(line_start) < 2 or \
                    len(line_end) < 2:
                return self._result(False,
                    "line_start and line_end each need [x, y]",
                    SwErrors.swInvalidInput)

            com_get(doc, "ActivateView", parent_view, default=False)

            start_m = [self._units.to_meters(float(v), unit)
                       for v in line_start[:2]]
            end_m = [self._units.to_meters(float(v), unit)
                     for v in line_end[:2]]
            x_m = self._units.to_meters(float(x), unit)
            y_m = self._units.to_meters(float(y), unit)

            before = set(self._sheet_view_names(doc))

            segment = None
            try:
                doc.ClearSelection2(True)
                segment = doc.SketchManager.CreateLine(
                    start_m[0], start_m[1], 0.0, end_m[0], end_m[1], 0.0)
            except Exception as exc:
                logger.debug(f"section line creation failed: {exc}")
            if segment is None:
                return self._result(False,
                    "The section line could not be drawn on the sheet",
                    SwErrors.swSketchError)
            try:
                selected = segment.Select4(False, None)
            except Exception as exc:
                logger.debug(f"section line selection failed: {exc}")
                selected = False
            if not selected:
                return self._result(False, "Could not select section line",
                    SwErrors.swSelectionError, {"model_changed": True})

            drawing = typed(doc, "IDrawingDoc") or doc
            api_error = None
            try:
                drawing.CreateSectionViewAt5(
                    x_m, y_m, 0.0, label or "", 0, None,
                    self._units.to_meters(float(section_depth), unit))
            except Exception as exc:
                api_error = str(exc)
                logger.debug(f"CreateSectionViewAt5 failed: {exc}")

            after = self._sheet_view_names(doc)
            created = [n for n in after if n not in before]
            if not created:
                return self._result(False,
                    "Section view was not created. The section line may not "
                    "cross the parent view.", SwErrors.swFeatureError,
                    {"parent_view": parent_view, "api_error": api_error,
                     "views": after})

            new_view = self._find_view(doc, created[-1])
            info = (self._view_info(new_view) if new_view is not None
                    else {"name": created[-1]})
            return self._result(True,
                f"Section view '{info['name']}' created from '{parent_view}'",
                SwErrors.swSuccess,
                {"view": info, "parent_view": parent_view,
                 "label": label, "view_count": len(after)})
        except Exception as e:
            logger.error(f"insert_section_view error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def insert_detail_view(self, parent_view: str, center: List[float],
                           radius: float, x: float, y: float,
                           label: str = None, style: str = "circle",
                           scale_numerator: float = 2.0,
                           scale_denominator: float = 1.0,
                           full_outline: bool = False,
                           unit: str = None) -> Dict:
        """
        Create a detail view of a circular region of an existing view.

        Like a section view, a detail view needs its profile drawn first:
        the detail circle is created on the sheet and selected before
        CreateDetailViewAt3 is called.

        Args:
            parent_view: Name of the view to detail
            center: Circle centre [x, y] in sheet coordinates, user units
            radius: Detail circle radius in user units
            x, y: Placement of the resulting detail view, user units
            label: Detail label, e.g. 'A'
            style: circle, profile, jagged_outline, with_leader, no_leader,
                connected
            scale_numerator, scale_denominator: Detail view scale
            full_outline: Draw the full outline around the detail
        """
        try:
            doc, err = self._require_drawing()
            if err:
                return err

            view = self._find_view(doc, parent_view)
            if view is None:
                existing = self._sheet_view_names(doc)
                return self._result(False,
                    f"Parent view '{parent_view}' not found. "
                    f"Existing: {existing}",
                    SwErrors.swSelectionError, {"existing_views": existing})

            style_key = (style or "circle").strip().lower()
            if style_key not in DETAIL_STYLES:
                return self._result(False,
                    f"Unknown style '{style}'. "
                    f"Supported: {sorted(DETAIL_STYLES)}",
                    SwErrors.swInvalidInput)
            if not center or len(center) < 2 or radius is None or \
                    float(radius) <= 0:
                return self._result(False,
                    "center needs [x, y] and radius must be positive",
                    SwErrors.swInvalidInput)

            com_get(doc, "ActivateView", parent_view, default=False)

            center_m = [self._units.to_meters(float(v), unit)
                        for v in center[:2]]
            radius_m = self._units.to_meters(float(radius), unit)
            x_m = self._units.to_meters(float(x), unit)
            y_m = self._units.to_meters(float(y), unit)

            before = set(self._sheet_view_names(doc))

            circle = None
            try:
                doc.ClearSelection2(True)
                circle = doc.SketchManager.CreateCircleByRadius(
                    center_m[0], center_m[1], 0.0, radius_m)
            except Exception as exc:
                logger.debug(f"detail circle creation failed: {exc}")
            if circle is None:
                return self._result(False,
                    "The detail circle could not be drawn on the sheet",
                    SwErrors.swSketchError)
            try:
                selected = circle.Select4(False, None)
            except Exception as exc:
                logger.debug(f"detail circle selection failed: {exc}")
                selected = False
            if not selected:
                return self._result(False, "Could not select detail circle",
                    SwErrors.swSelectionError, {"model_changed": True})

            drawing = typed(doc, "IDrawingDoc") or doc
            api_error = None
            try:
                drawing.CreateDetailViewAt3(
                    x_m, y_m, 0.0, DETAIL_STYLES[style_key],
                    float(scale_numerator), float(scale_denominator),
                    label or "", 0, bool(full_outline))
            except Exception as exc:
                api_error = str(exc)
                logger.debug(f"CreateDetailViewAt3 failed: {exc}")

            after = self._sheet_view_names(doc)
            created = [n for n in after if n not in before]
            if not created:
                return self._result(False,
                    "Detail view was not created. The detail circle may not "
                    "lie on the parent view.", SwErrors.swFeatureError,
                    {"parent_view": parent_view, "api_error": api_error,
                     "views": after})

            new_view = self._find_view(doc, created[-1])
            info = (self._view_info(new_view) if new_view is not None
                    else {"name": created[-1]})
            return self._result(True,
                f"Detail view '{info['name']}' created from '{parent_view}'",
                SwErrors.swSuccess,
                {"view": info, "parent_view": parent_view, "label": label,
                 "style": style_key, "view_count": len(after)})
        except Exception as e:
            logger.error(f"insert_detail_view error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    # ========================================================================
    # Annotations and tables
    # ========================================================================

    def insert_model_annotations(self, types: List[str] = None,
                                 all_views: bool = True,
                                 duplicate_dimensions: bool = False,
                                 hidden_feature_dimensions: bool = False,
                                 use_sketch_placement: bool = True) -> Dict:
        """
        Import model dimensions and annotations into the drawing views.

        InsertModelAnnotations3 returns an array even when it inserted
        nothing, so the inserted count is what decides success.

        Args:
            types: Annotation kinds to import. Defaults to
                ["dimensions_marked_for_drawing"], which is what
                "Insert Model Items" uses for dimensions.
            all_views: Import into every view rather than the active one
            duplicate_dimensions: Allow duplicate dimensions across views
            hidden_feature_dimensions: Include dimensions of hidden features
            use_sketch_placement: Keep the placement stored in the sketch
        """
        try:
            doc, err = self._require_drawing()
            if err:
                return err

            requested = types or ["dimensions_marked_for_drawing"]
            unknown = [t for t in requested if t not in ANNOTATION_TYPES]
            if unknown:
                return self._result(False,
                    f"Unknown annotation type(s): {unknown}. "
                    f"Supported: {sorted(ANNOTATION_TYPES)}",
                    SwErrors.swInvalidInput)

            flags = 0
            for kind in requested:
                flags |= ANNOTATION_TYPES[kind]

            drawing = typed(doc, "IDrawingDoc") or doc
            api_error = None
            inserted = None
            try:
                inserted = drawing.InsertModelAnnotations3(
                    IMPORT_FROM_ENTIRE_MODEL, flags, bool(all_views),
                    bool(duplicate_dimensions),
                    bool(hidden_feature_dimensions),
                    bool(use_sketch_placement))
            except Exception as exc:
                api_error = str(exc)
                logger.debug(f"InsertModelAnnotations3 failed: {exc}")

            count = 0
            try:
                count = len(inserted) if inserted else 0
            except TypeError:
                count = 0

            com_get(doc, "EditRebuild3", default=False)

            if count == 0:
                return self._result(False,
                    "No annotation was inserted. The model may have no "
                    "dimensions marked for drawing; try types "
                    "['dimensions'] or ['dimensions_not_marked_for_drawing'].",
                    SwErrors.swFeatureError,
                    {"types": requested, "flags": flags,
                     "api_error": api_error})

            return self._result(True, f"{count} annotation(s) inserted",
                SwErrors.swSuccess,
                {"inserted_count": count, "types": requested, "flags": flags,
                 "all_views": bool(all_views)})
        except Exception as e:
            logger.error(f"insert_model_annotations error: {e}\n"
                         f"{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def insert_bom_table(self, view_name: str = None,
                         bom_type: str = "top_level_only",
                         x: float = 300.0, y: float = 200.0,
                         configuration: str = None, template: str = None,
                         detailed_cut_list: bool = False,
                         unit: str = None) -> Dict:
        """
        Insert a bill of materials anchored to a drawing view.

        Args:
            view_name: View the BOM belongs to; the first view on the sheet
                is used when omitted
            bom_type: parts_only, top_level_only, indented, flattened
            x, y: Table position in user units
            configuration: Configuration the BOM reports; the view's own
                configuration when omitted
            template: Path to a .sldbomtbt template, or empty for the default
            detailed_cut_list: Expand weldment cut lists
        """
        try:
            doc, err = self._require_drawing()
            if err:
                return err
            x_m = self._units.to_meters(float(x), unit)
            y_m = self._units.to_meters(float(y), unit)
            if not all(math.isfinite(v) for v in (x_m, y_m)):
                return self._result(False, "Placement must be finite", SwErrors.swInvalidInput)

            key = (bom_type or "top_level_only").strip().lower()
            if key not in BOM_TYPES:
                return self._result(False,
                    f"Unknown bom_type '{bom_type}'. "
                    f"Supported: {sorted(BOM_TYPES)}",
                    SwErrors.swInvalidInput)

            views = self._iter_views(doc, current_sheet_only=True)
            if view_name:
                view = self._find_view(doc, view_name)
            else:
                view = views[0] if views else None
            if view is None:
                existing = self._sheet_view_names(doc)
                return self._result(False,
                    "No drawing view to anchor the BOM to. "
                    f"Existing views: {existing}",
                    SwErrors.swSelectionError, {"existing_views": existing})

            resolved_name = com_get(view, "Name", default=view_name)
            if configuration is None:
                configuration = com_get(view, "ReferencedConfiguration",
                                        default="") or ""


            typed_view = typed(view, "IView") or view
            api_error = None
            table = None
            try:
                table = typed_view.InsertBomTable4(
                    False,                      # UseAnchorPoint
                    x_m, y_m,
                    0,                          # AnchorType
                    BOM_TYPES[key],             # BomType
                    configuration,              # Configuration
                    template or "",             # TableTemplate
                    False,                      # Hidden
                    NUMBERING_DETAILED,         # IndentedNumberingType
                    bool(detailed_cut_list))    # DetailedCutList
            except Exception as exc:
                api_error = str(exc)
                logger.debug(f"InsertBomTable4 failed: {exc}")

            if table is None:
                return self._result(False,
                    "The BOM table was not created. A BOM template path may "
                    "be required on this installation; pass 'template'.",
                    SwErrors.swFeatureError,
                    {"view": resolved_name, "bom_type": key,
                     "template": template, "api_error": api_error})

            rows = com_get(table, "RowCount", default=None)
            columns = com_get(table, "ColumnCount", default=None)
            return self._result(True,
                f"BOM table inserted on view '{resolved_name}'",
                SwErrors.swSuccess,
                {"view": resolved_name, "bom_type": key,
                 "configuration": configuration,
                 "row_count": int(rows) if rows is not None else None,
                 "column_count": (int(columns) if columns is not None
                                  else None)})
        except Exception as e:
            logger.error(f"insert_bom_table error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)
    # ========================================================================
    # Annotations
    # ========================================================================

    def _select_sheet_point(self, doc, point, select_type, mark=0,
                            append=False, unit=None) -> bool:
        """
        Select whatever lies under a sheet coordinate.

        Drawing geometry has no stable name to select by - an edge in a view
        belongs to the model, not the drawing - so annotations are anchored
        the way a person anchors them: by pointing at the sheet.
        """
        try:
            x = self._units.to_meters(float(point[0]), unit)
            y = self._units.to_meters(float(point[1]), unit)
        except (TypeError, ValueError, IndexError):
            return False
        if not all(math.isfinite(v) for v in (x, y)):
            return False
        return bool(select_by_id2(doc, "", select_type or "EDGE", x, y, 0.0,
                                  bool(append), int(mark)))

    def _view_annotation_count(self, view) -> int:
        """Annotation count of one view, 0 when the view cannot report it."""
        count = com_get(view, "GetAnnotationCount", default=None)
        try:
            return int(count)
        except (TypeError, ValueError):
            return 0

    def _sheet_annotation_count(self, doc) -> int:
        """Annotations across every view of the current sheet."""
        return sum(self._view_annotation_count(v)
                   for v in self._iter_views(doc, current_sheet_only=True))

    def _annotation_info(self, annotation) -> Dict:
        """Serializable snapshot of one annotation."""
        position = com_get(annotation, "GetPosition", default=None)
        type_code = com_get(annotation, "GetType", default=None)
        info = {
            "name": com_get(annotation, "GetName", default=None),
            "type": ANNOTATION_TYPE_NAMES.get(type_code, type_code),
            "type_code": type_code,
            "position": [float(v) for v in position] if position else None,
        }
        specific = com_get(annotation, "GetSpecificAnnotation", default=None)
        if specific is not None:
            text = com_get(specific, "GetText", default=None)
            if text:
                info["text"] = text
            dimension = com_get(specific, "GetDimension", default=None)
            if dimension is not None:
                info["value"] = com_get(dimension, "GetSystemValue2", "",
                                        default=None)
                info["dimension"] = com_get(dimension, "FullName",
                                            default=None)
        return info

    def add_drawing_dimension(self, entities: List[Dict], x: float, y: float,
                              dimension_type: str = "smart",
                              view_name: str = None, unit: str = None) -> Dict:
        """
        Add a dimension to a drawing view by pointing at the geometry.

        insert_model_annotations only imports dimensions the model already
        carries. When it imports nothing - the usual case for a model whose
        dimensions were never marked for drawing - this is the way to
        dimension the drawing directly.

        Args:
            entities: Geometry to dimension, as [{"point": [x, y],
                "select_type": "EDGE"}]. Points are sheet coordinates in user
                units; select_type defaults to EDGE and also accepts VERTEX,
                SKETCHSEGMENT or SKETCHPOINT. One entity dimensions itself
                (a length, a diameter); two dimension the distance between
                them.
            x, y: Where to place the dimension, sheet coordinates
            dimension_type: smart, horizontal, vertical, radial or diameter.
                'smart' lets SolidWorks infer the type from the selection.
            view_name: View to dimension; the current selection's view when
                omitted
        """
        try:
            doc, err = self._require_drawing()
            if err:
                return err
            x_m = self._units.to_meters(float(x), unit)
            y_m = self._units.to_meters(float(y), unit)
            if not all(math.isfinite(v) for v in (x_m, y_m)):
                return self._result(False, "Placement must be finite", SwErrors.swInvalidInput)

            key = (dimension_type or "smart").strip().lower()
            if key not in DIMENSION_METHODS:
                return self._result(False,
                    f"Unknown dimension_type '{dimension_type}'. "
                    f"Supported: {sorted(DIMENSION_METHODS)}",
                    SwErrors.swInvalidInput)
            if not entities:
                return self._result(False,
                    "entities is required: at least one point to dimension",
                    SwErrors.swInvalidInput)

            if view_name:
                view = self._find_view(doc, view_name)
                if view is None:
                    existing = self._sheet_view_names(doc)
                    return self._result(False,
                        f"View '{view_name}' not found. Existing: {existing}",
                        SwErrors.swSelectionError,
                        {"existing_views": existing})
                com_get(doc, "ActivateView", view_name, default=False)

            doc.ClearSelection2(True)
            selected = 0
            for index, entity in enumerate(entities):
                if isinstance(entity, (list, tuple)):
                    entity = {"point": entity}
                point = entity.get("point")
                if self._select_sheet_point(doc, point,
                                            entity.get("select_type", "EDGE"),
                                            append=index > 0, unit=unit):
                    selected += 1
            if selected != len(entities):
                doc.ClearSelection2(True)
                return self._result(False,
                    f"Only {selected} of {len(entities)} entities could be "
                    "selected. The points must land on drawing geometry.",
                    SwErrors.swSelectionError,
                    {"selected": selected, "requested": len(entities)})

            before = self._sheet_annotation_count(doc)

            api_error = None
            try:
                com_get(doc, DIMENSION_METHODS[key], x_m, y_m, 0.0,
                        default=None)
            except Exception as exc:
                api_error = str(exc)
                logger.debug(f"{DIMENSION_METHODS[key]} failed: {exc}")

            after = self._sheet_annotation_count(doc)
            if after <= before:
                return self._result(False,
                    f"No {key} dimension was created. The selected geometry "
                    "may not support this dimension type.",
                    SwErrors.swFeatureError,
                    {"dimension_type": key, "api_error": api_error,
                     "annotation_count": after})

            return self._result(True, f"{key} dimension added",
                SwErrors.swSuccess,
                {"dimension_type": key, "entity_count": len(entities),
                 "annotation_count": after,
                 "added": after - before})
        except Exception as e:
            logger.error(f"add_drawing_dimension error: {e}\n"
                         f"{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def insert_drawing_note(self, text: str, x: float, y: float,
                            leader_point: List[float] = None,
                            leader_select_type: str = "EDGE",
                            view_name: str = None, unit: str = None) -> Dict:
        """
        Place a text note on the current sheet.

        Args:
            text: Note text
            x, y: Note position, sheet coordinates in user units
            leader_point: Optional [x, y] on the sheet for the leader to
                attach to; without it the note is free-standing
            leader_select_type: What the leader attaches to at that point
            view_name: View to own the note; the sheet owns it when omitted
        """
        try:
            doc, err = self._require_drawing()
            if err:
                return err
            x_m = self._units.to_meters(float(x), unit)
            y_m = self._units.to_meters(float(y), unit)
            if not all(math.isfinite(v) for v in (x_m, y_m)):
                return self._result(False, "Placement must be finite", SwErrors.swInvalidInput)
            if not text:
                return self._result(False, "text is required",
                                    SwErrors.swInvalidInput)

            if view_name:
                if self._find_view(doc, view_name) is None:
                    existing = self._sheet_view_names(doc)
                    return self._result(False,
                        f"View '{view_name}' not found. Existing: {existing}",
                        SwErrors.swSelectionError,
                        {"existing_views": existing})
                com_get(doc, "ActivateView", view_name, default=False)

            doc.ClearSelection2(True)
            attached = False
            if leader_point:
                attached = self._select_sheet_point(
                    doc, leader_point, leader_select_type, unit=unit)
                if not attached:
                    return self._result(False,
                        "The leader point does not land on drawing geometry",
                        SwErrors.swSelectionError)

            api_error = None
            note = None
            try:
                note = com_get(doc, "InsertNote", text, default=None)
            except Exception as exc:
                api_error = str(exc)
                logger.debug(f"InsertNote failed: {exc}")

            if note is None:
                return self._result(False,
                    "The note was not created", SwErrors.swFeatureError,
                    {"api_error": api_error})

            annotation = com_get(note, "GetAnnotation", default=None)
            positioned = False
            if annotation is not None:
                positioned = bool(com_get(annotation, "SetPosition",
                                          x_m, y_m, 0.0, default=False))

            written = com_get(note, "GetText", default=None)
            if written is not None and written != text:
                return self._result(False,
                    f"The note holds '{written}' rather than the requested "
                    "text", SwErrors.swUnknownError, {"text": written})

            if not positioned or written is None:
                return self._result(False, "Note created but placement or text could not be verified",
                    SwErrors.swFeatureError, {"model_changed": True, "positioned": positioned, "text": written})
            com_get(doc, "EditRebuild3", default=False)
            return self._result(True, "Note inserted", SwErrors.swSuccess,
                {"text": written if written is not None else text,
                 "positioned": positioned, "has_leader": attached,
                 "view": view_name})
        except Exception as e:
            logger.error(f"insert_drawing_note error: {e}\n"
                         f"{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def insert_balloons(self, view_name: str = None, layout: str = "square",
                        style: str = "circular", size: str = "2_chars",
                        upper_text_content: str = "item_number",
                        upper_text: str = None,
                        lower_text_content: str = None,
                        lower_text: str = None,
                        ignore_multiple: bool = False) -> Dict:
        """
        Balloon every component in a drawing view.

        Args:
            view_name: View to balloon; the first view on the sheet when
                omitted
            layout: square, circle, top, bottom, left or right
            style: Balloon shape - circular, triangle, hexagon, box, diamond,
                pentagon, split_circle, underline, square, none, inspection
            size: tightest, 1_char .. 5_chars, or user_defined
            upper_text_content, lower_text_content: item_number, quantity,
                custom, file_name, part_number, component_reference
            upper_text, lower_text: Text used when the content is 'custom'
            ignore_multiple: Balloon only one instance of a repeated
                component
        """
        try:
            doc, err = self._require_drawing()
            if err:
                return err

            for name, table, value in (
                    ("layout", BALLOON_LAYOUTS, layout),
                    ("style", BALLOON_STYLES, style),
                    ("size", BALLOON_SIZES, size)):
                if (value or "").strip().lower() not in table:
                    return self._result(False,
                        f"Unknown {name} '{value}'. "
                        f"Supported: {sorted(table)}", SwErrors.swInvalidInput)
            for name, value in (("upper_text_content", upper_text_content),
                                ("lower_text_content", lower_text_content)):
                if value and value.strip().lower() not in BALLOON_TEXT_CONTENT:
                    return self._result(False,
                        f"Unknown {name} '{value}'. "
                        f"Supported: {sorted(BALLOON_TEXT_CONTENT)}",
                        SwErrors.swInvalidInput)

            views = self._iter_views(doc, current_sheet_only=True)
            view = (self._find_view(doc, view_name) if view_name
                    else (views[0] if views else None))
            if view is None:
                existing = self._sheet_view_names(doc)
                return self._result(False,
                    f"No view to balloon. Existing views: {existing}",
                    SwErrors.swSelectionError, {"existing_views": existing})

            resolved = com_get(view, "Name", default=view_name)
            com_get(doc, "ActivateView", resolved, default=False)
            before = self._view_annotation_count(view)

            upper_code = BALLOON_TEXT_CONTENT[
                (upper_text_content or "item_number").strip().lower()]
            lower_code = BALLOON_TEXT_CONTENT[
                (lower_text_content or "custom").strip().lower()]

            drawing = typed(doc, "IDrawingDoc") or doc
            api_error = None
            try:
                drawing.AutoBalloon3(
                    BALLOON_LAYOUTS[layout.strip().lower()],
                    bool(ignore_multiple),
                    BALLOON_STYLES[style.strip().lower()],
                    BALLOON_SIZES[size.strip().lower()],
                    upper_code, upper_text or "",
                    lower_code, lower_text or "", "")
            except Exception as exc:
                api_error = str(exc)
                logger.debug(f"AutoBalloon3 failed: {exc}")

            after = self._view_annotation_count(view)
            if after <= before:
                return self._result(False,
                    f"No balloon was placed on '{resolved}'. The view must "
                    "show an assembly with resolved components.",
                    SwErrors.swFeatureError,
                    {"view": resolved, "api_error": api_error,
                     "annotation_count": after})

            return self._result(True,
                f"{after - before} balloon(s) placed on '{resolved}'",
                SwErrors.swSuccess,
                {"view": resolved, "balloon_count": after - before,
                 "annotation_count": after, "layout": layout,
                 "style": style})
        except Exception as e:
            logger.error(f"insert_balloons error: {e}\n"
                         f"{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def insert_center_marks(self, points: List[List[float]],
                            view_name: str = None, style: str = "single",
                            propagate: bool = True,
                            unit: str = None) -> Dict:
        """
        Put center marks on circular edges picked by sheet coordinate.

        Args:
            points: [[x, y], ...] sheet coordinates landing on the circular
                edges to mark, in user units
            view_name: View that owns the edges
            style: single, linear_group or circular_group
            propagate: Also mark the other circles of the same pattern
        """
        try:
            doc, err = self._require_drawing()
            if err:
                return err

            key = (style or "single").strip().lower()
            if key not in CENTER_MARK_STYLES:
                return self._result(False,
                    f"Unknown style '{style}'. "
                    f"Supported: {sorted(CENTER_MARK_STYLES)}",
                    SwErrors.swInvalidInput)
            if not points:
                return self._result(False,
                    "points is required: at least one circular edge to mark",
                    SwErrors.swInvalidInput)

            if view_name:
                if self._find_view(doc, view_name) is None:
                    existing = self._sheet_view_names(doc)
                    return self._result(False,
                        f"View '{view_name}' not found. Existing: {existing}",
                        SwErrors.swSelectionError,
                        {"existing_views": existing})
                com_get(doc, "ActivateView", view_name, default=False)

            doc.ClearSelection2(True)
            selected = 0
            for index, point in enumerate(points):
                if self._select_sheet_point(doc, point, "EDGE",
                                            append=index > 0, unit=unit):
                    selected += 1
            if selected != len(points):
                doc.ClearSelection2(True)
                return self._result(False,
                    ("None of the points land on a drawing edge" if selected == 0
                     else "Not all points land on drawing edges"),
                    SwErrors.swSelectionError, {"selected": selected, "requested": len(points)})

            before = self._sheet_annotation_count(doc)
            drawing = typed(doc, "IDrawingDoc") or doc
            api_error = None
            try:
                drawing.InsertCenterMark2(CENTER_MARK_STYLES[key],
                                          bool(propagate))
            except Exception as exc:
                api_error = str(exc)
                logger.debug(f"InsertCenterMark2 failed: {exc}")

            after = self._sheet_annotation_count(doc)
            if after <= before:
                return self._result(False,
                    "No center mark was placed. The selected edges must be "
                    "circular or arc edges.", SwErrors.swFeatureError,
                    {"selected": selected, "api_error": api_error})

            return self._result(True, f"{after - before} center mark(s) placed",
                SwErrors.swSuccess,
                {"center_mark_count": after - before, "selected": selected,
                 "style": key, "annotation_count": after})
        except Exception as e:
            logger.error(f"insert_center_marks error: {e}\n"
                         f"{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def list_drawing_annotations(self, view_name: str = None,
                                 annotation_type: str = None) -> Dict:
        """
        List the annotations of the drawing, grouped by view.

        Args:
            view_name: Only this view; every view on the current sheet when
                omitted
            annotation_type: Only this kind - note, display_dimension,
                center_mark, datum_tag, surface_finish, gtol
        """
        try:
            doc, err = self._require_drawing()
            if err:
                return err

            wanted = None
            if annotation_type:
                key = annotation_type.strip().lower()
                if key not in ANNOTATION_TYPE_CODES:
                    return self._result(False,
                        f"Unknown annotation_type '{annotation_type}'. "
                        f"Supported: {sorted(ANNOTATION_TYPE_CODES)}",
                        SwErrors.swInvalidInput)
                wanted = ANNOTATION_TYPE_CODES[key]

            if view_name:
                view = self._find_view(doc, view_name)
                if view is None:
                    existing = self._sheet_view_names(doc)
                    return self._result(False,
                        f"View '{view_name}' not found. Existing: {existing}",
                        SwErrors.swSelectionError,
                        {"existing_views": existing})
                views = [view]
            else:
                views = self._iter_views(doc, current_sheet_only=True)

            by_view = []
            total = 0
            for view in views:
                annotations = com_get(view, "GetAnnotations", default=None)
                items = []
                for annotation in (annotations or []):
                    info = self._annotation_info(annotation)
                    if wanted is not None and info["type_code"] != wanted:
                        continue
                    items.append(info)
                total += len(items)
                by_view.append({"view": com_get(view, "Name", default=None),
                                "annotations": items})

            return self._result(True, f"{total} annotation(s)",
                SwErrors.swSuccess,
                {"views": by_view, "total": total,
                 "annotation_type": annotation_type})
        except Exception as e:
            logger.error(f"list_drawing_annotations error: {e}\n"
                         f"{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

