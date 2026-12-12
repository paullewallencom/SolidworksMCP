"""
SolidWorks Manufacturing Package Export
---------------------------------------
A shop does not receive a CAD model, it receives a folder: a STEP for the
machinist, a DXF flat pattern for the laser, a PDF drawing for inspection,
and a list saying which is which. Producing that folder by hand means
activating every component, exporting three formats each and hoping nothing
was missed - which is exactly the kind of work an agent should do instead.

export_manufacturing_package walks the active document, activates each
part it finds, and exports whatever that part can produce:

- STEP for every part, and for the assembly itself;
- DXF flat pattern for every sheet metal part, since only those have one;
- PDF for the drawing that sits beside the part, one per sheet on request;
- a manifest listing every file, with the material and mass of each part.

Nothing is inferred from a return value. Every file is confirmed on disk
before it is reported, and the manifest records the parts that produced no
output, so a missing DXF is visible rather than silent.

Documents this tool opens are closed again afterwards; documents the user
already had open are left alone, and the originally active document is
restored at the end.
"""

import json
import logging
import os
import time
import traceback
from typing import Any, Dict, List, Optional

from ..constants import SwDocumentTypes, SwErrors
from .com_utils import array_string, com_get, out_i4

logger = logging.getLogger(__name__)

# swExportDataFileType_e / swExportDataSheetsToExport_e
EXPORT_PDF_DATA = 1
EXPORT_SPECIFIED_SHEETS = 3

# swRebuildOnActivation_e: rebuild the document silently on activation, so a
# part that was edited elsewhere does not export stale geometry.
ACTIVATE_REBUILD_SILENT = 2

PART_EXTENSIONS = (".sldprt",)
DRAWING_EXTENSION = ".slddrw"

MANIFEST_NAME = "manifest.json"

ALL_FORMATS = ("step", "dxf", "pdf")


class ManufacturingOperations:
    """
    Mixin: one-call export of everything a shop needs from a document.

    Relies on the combined automation class for get_active_doc, _result,
    _units, _get_doc_path, _get_doc_title, _iter_components, _is_sheet_metal,
    export_file, export_flat_pattern, get_material and get_mass_properties.
    """

    # ========================================================================
    # Document handling
    # ========================================================================

    def _open_documents(self) -> Dict[str, Any]:
        """Every open document, keyed by lowercased full path."""
        documents = {}
        try:
            for doc in com_get(self._sw_app, "GetDocuments", default=None) or []:
                if doc is None:
                    continue
                path = self._get_doc_path(doc)
                if path:
                    documents[os.path.normcase(os.path.abspath(path))] = doc
        except Exception as exc:
            logger.debug(f"GetDocuments failed: {exc}")
        return documents

    def _activate_document(self, path: str):
        """
        Make the document at path the active one, opening it if needed.

        Returns (doc, opened_by_us, error_message). The caller closes only
        what it opened, so a package export cannot tidy away the documents
        the user was working in.
        """
        full = os.path.abspath(path)
        if not os.path.exists(full):
            return None, False, f"File not found: {full}"

        already = self._open_documents().get(os.path.normcase(full))
        if already is not None:
            title = self._get_doc_title(already)
            try:
                self._sw_app.ActivateDoc3(title, True,
                                          ACTIVATE_REBUILD_SILENT, out_i4())
            except Exception as exc:
                logger.debug(f"ActivateDoc3({title}) failed: {exc}")
            active, err = self.get_active_doc()
            if err:
                return None, False, err.get("message")
            return active, False, None

        result = self.open_document(full)
        if not result["success"]:
            return None, False, result["message"]
        active, err = self.get_active_doc()
        if err:
            return None, False, err.get("message")
        return active, True, None

    def _close_document_by_path(self, path: str) -> None:
        """Close a document we opened, by title; failure is not fatal."""
        try:
            self._sw_app.CloseDoc(os.path.basename(path))
        except Exception as exc:
            logger.debug(f"CloseDoc({path}) failed: {exc}")

    # ========================================================================
    # Work list
    # ========================================================================

    def _package_targets(self, doc, include_assembly: bool) -> List[Dict]:
        """
        The documents to export, in the order they should be processed.

        A part packages itself. An assembly packages its own STEP plus every
        distinct part it contains, suppressed components excluded - they are
        not built, so they are not manufactured either. A drawing packages
        only itself.
        """
        path = self._get_doc_path(doc)
        doc_type = com_get(doc, "GetType", default=None)
        targets = []

        if doc_type == int(SwDocumentTypes.swDocDRAWING):
            return [{"path": path, "kind": "drawing"}]

        if doc_type == int(SwDocumentTypes.swDocASSEMBLY):
            if include_assembly:
                targets.append({"path": path, "kind": "assembly"})
            seen = {os.path.normcase(os.path.abspath(path))}
            for component in self._iter_components(doc, top_level_only=False):
                info = self._component_info(component)
                if info.get("suppressed"):
                    continue
                component_path = info.get("path") or ""
                if not component_path.lower().endswith(PART_EXTENSIONS):
                    continue
                key = os.path.normcase(os.path.abspath(component_path))
                if key in seen:
                    continue
                seen.add(key)
                targets.append({"path": component_path, "kind": "part",
                                "component": info.get("name")})
            return targets

        return [{"path": path, "kind": "part"}]

    @staticmethod
    def _unique_stem(stem: str, used: set) -> str:
        """A file stem that has not been used yet in the output folder."""
        candidate = stem
        index = 2
        while candidate.lower() in used:
            candidate = f"{stem}_{index}"
            index += 1
        used.add(candidate.lower())
        return candidate

    def _sibling_drawing(self, model_path: str) -> Optional[str]:
        """
        The drawing that belongs to a model.

        A drawing references its model, never the other way round, so there
        is no link to follow from the part. The convention every shop already
        relies on is the file of the same name in the same folder, and that
        is what this looks for.
        """
        if not model_path:
            return None
        # The extension case on disk is whatever the file was saved with, so
        # the folder is scanned rather than a name being assumed.
        directory, filename = os.path.split(model_path)
        wanted = (os.path.splitext(filename)[0] + DRAWING_EXTENSION).lower()
        try:
            entries = os.listdir(directory or ".")
        except OSError:
            return None
        for entry in entries:
            if entry.lower() == wanted:
                return os.path.join(directory, entry)
        return None

    # ========================================================================
    # Exports
    # ========================================================================

    def _export_pdf(self, doc, filepath: str,
                    sheets: List[str] = None) -> bool:
        """
        Save a drawing to PDF, optionally restricted to some of its sheets.

        Returns whether the file is on disk afterwards; Extension.SaveAs
        reports success for a drawing whose views failed to load.
        """
        export_data = None
        if sheets:
            try:
                export_data = self._sw_app.GetExportFileData(EXPORT_PDF_DATA)
                export_data.SetSheets(EXPORT_SPECIFIED_SHEETS,
                                      array_string(sheets))
            except Exception as exc:
                logger.debug(f"PDF sheet selection failed: {exc}")
                export_data = None

        if export_data is not None:
            try:
                doc.Extension.SaveAs(filepath, 0, 1, export_data,
                                     out_i4(), out_i4())
            except Exception as exc:
                logger.debug(f"SaveAs with PDF data failed: {exc}")
            if os.path.exists(filepath):
                return True

        return self.export_file(filepath)["success"]

    def _export_drawing(self, doc, directory: str, stem: str,
                        per_sheet: bool) -> List[Dict]:
        """Write the PDFs of one drawing and report the files that appeared."""
        sheets = list(com_get(doc, "GetSheetNames", default=None) or [])
        jobs = ([(f"{stem}_{self._safe_stem(name)}", [name])
                 for name in sheets]
                if per_sheet and sheets else [(stem, None)])

        files = []
        for name, selection in jobs:
            path = os.path.join(directory, f"{name}.pdf")
            self._export_pdf(doc, path, selection)
            files.append(self._file_record("pdf", path,
                                           sheets=selection or sheets))
        return files

    @staticmethod
    def _safe_stem(value: str) -> str:
        """A file stem safe on Windows, for names that come from sheets."""
        cleaned = "".join("_" if c in '<>:"/\\|?*' else c
                          for c in str(value or "")).strip(" .")
        return cleaned or "sheet"

    @staticmethod
    def _file_record(kind: str, path: str, **extra) -> Dict:
        """One manifest row, with the file confirmed on disk."""
        exists = os.path.exists(path)
        return {"format": kind, "path": path,
                "file": os.path.basename(path),
                "written": exists,
                "size_bytes": os.path.getsize(path) if exists else 0,
                **extra}

    def _part_properties(self, unit: str = None) -> Dict:
        """Material and mass of the active part, for the manifest."""
        properties = {}
        try:
            material = self.get_material()
            if material["success"]:
                properties["material"] = material["data"].get("material")
        except Exception as exc:
            logger.debug(f"get_material failed: {exc}")
        try:
            mass = self.get_mass_properties(unit)
            if mass["success"]:
                properties["mass_kg"] = mass["data"].get("mass_kg")
        except Exception as exc:
            logger.debug(f"get_mass_properties failed: {exc}")
        return properties

    # ========================================================================
    # Tool
    # ========================================================================

    def export_manufacturing_package(self, output_dir: str,
                                     formats: List[str] = None,
                                     include_drawings: bool = True,
                                     per_sheet_pdf: bool = False,
                                     include_assembly: bool = True,
                                     overwrite: bool = False,
                                     unit: str = None) -> Dict:
        """
        Export everything a shop needs from the active document, in one call.

        Walks the document - a part on its own, or every distinct
        unsuppressed part of an assembly - and writes into output_dir:

        - a STEP for each part, and for the assembly itself;
        - a DXF flat pattern for each sheet metal part;
        - a PDF of the drawing sitting beside each model, by file name;
        - a manifest.json listing every file, material and mass.

        Documents that were not already open are closed again afterwards,
        and the originally active document is restored.

        Args:
            output_dir: Folder to write the package into; created if missing
            formats: Subset of step, dxf and pdf; all three by default
            include_drawings: Look for a drawing beside each model
            per_sheet_pdf: One PDF per sheet rather than one per drawing
            include_assembly: Export a STEP of the assembly itself too
            overwrite: Replace files that already exist in output_dir
            unit: Unit for the mass and extents reported in the manifest
        """
        opened: List[str] = []
        original = None
        try:
            doc, err = self.get_active_doc()
            if err:
                return err

            source_path = self._get_doc_path(doc)
            if not source_path:
                return self._result(False,
                    "export_manufacturing_package needs a saved document: "
                    "save the part or assembly first, so its components can "
                    "be found on disk.", SwErrors.swInvalidInput)
            original = source_path

            wanted = [f.strip().lower() for f in (ALL_FORMATS if formats is None else formats)]
            unknown = [f for f in wanted if f not in ALL_FORMATS]
            if unknown:
                return self._result(False,
                    f"Unknown format(s) {unknown}. "
                    f"Supported: {list(ALL_FORMATS)}",
                    SwErrors.swInvalidInput)
            if not wanted:
                return self._result(False, "formats must not be empty",
                                    SwErrors.swInvalidInput)

            directory = os.path.abspath(output_dir)
            os.makedirs(directory, exist_ok=True)

            targets = self._package_targets(doc, include_assembly)
            if not targets:
                return self._result(False,
                    "Nothing to export: the assembly has no unsuppressed "
                    "part components", SwErrors.swInvalidInput)

            items: List[Dict] = []
            warnings: List[str] = []
            used_stems: set = set()

            for target in targets:
                path = target["path"]
                stem = self._unique_stem(
                    self._safe_stem(os.path.splitext(
                        os.path.basename(path))[0]), used_stems)

                active, was_opened, activation_error = \
                    self._activate_document(path)
                if activation_error:
                    warnings.append(f"{os.path.basename(path)}: "
                                    f"{activation_error}")
                    items.append({"source": path, "kind": target["kind"],
                                  "files": [], "error": activation_error})
                    continue
                if was_opened:
                    opened.append(path)

                item = {"source": path, "kind": target["kind"],
                        "name": stem, "files": []}
                if target.get("component"):
                    item["component"] = target["component"]

                if target["kind"] == "drawing":
                    if "pdf" in wanted:
                        item["files"].extend(self._export_drawing(
                            active, directory, stem, per_sheet_pdf))
                    items.append(item)
                    continue

                if "step" in wanted:
                    step_path = os.path.join(directory, f"{stem}.step")
                    if os.path.exists(step_path) and not overwrite:
                        warnings.append(f"{stem}.step exists and overwrite "
                                        "is False")
                    else:
                        self.export_file(step_path)
                        item["files"].append(
                            self._file_record("step", step_path))

                if "dxf" in wanted and target["kind"] == "part":
                    if self._is_sheet_metal(active):
                        dxf_path = os.path.join(directory, f"{stem}.dxf")
                        flat = self.export_flat_pattern(dxf_path,
                                                        overwrite=overwrite)
                        if not flat["success"]:
                            warnings.append(f"{stem}: flat pattern - "
                                            f"{flat['message']}")
                        item["files"].append(
                            self._file_record("dxf", dxf_path))
                        item["sheet_metal"] = True
                    else:
                        item["sheet_metal"] = False

                if target["kind"] == "part":
                    item.update(self._part_properties(unit))

                if include_drawings and "pdf" in wanted:
                    drawing_path = self._sibling_drawing(path)
                    if drawing_path:
                        drawing, drawing_opened, drawing_error = \
                            self._activate_document(drawing_path)
                        if drawing_error:
                            warnings.append(f"{os.path.basename(drawing_path)}"
                                            f": {drawing_error}")
                        else:
                            if drawing_opened:
                                opened.append(drawing_path)
                            item["files"].extend(self._export_drawing(
                                drawing, directory, stem, per_sheet_pdf))
                            item["drawing"] = drawing_path

                items.append(item)

            written = [f for item in items for f in item["files"]
                       if f["written"]]
            missing = [f for item in items for f in item["files"]
                       if not f["written"]]
            for record in missing:
                warnings.append(f"{record['file']} was not written")

            manifest = {
                "generated": time.strftime("%Y-%m-%d %H:%M:%S"),
                "source_document": source_path,
                "unit": unit or self._units.default_unit.value,
                "formats": wanted,
                "items": items,
                "warnings": warnings,
            }
            manifest_path = os.path.join(directory, MANIFEST_NAME)
            with open(manifest_path, "w", encoding="utf-8") as handle:
                json.dump(manifest, handle, indent=2)

            total_bytes = sum(f["size_bytes"] for f in written)
            return self._result(bool(written),
                f"{len(written)} file(s) written to {directory} "
                f"({total_bytes} bytes) for {len(items)} document(s)"
                + (f"; {len(warnings)} warning(s)" if warnings else ""),
                SwErrors.swSuccess if written else SwErrors.swExportError,
                {"output_dir": directory, "manifest": manifest_path,
                 "items": items, "files_written": len(written),
                 "files_missing": len(missing), "warnings": warnings})
        except Exception as e:
            logger.error(f"export_manufacturing_package error: {e}\n"
                         f"{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swExportError)
        finally:
            for path in opened:
                self._close_document_by_path(path)
            if original:
                try:
                    self._activate_document(original)
                except Exception as exc:
                    logger.debug(f"restoring {original} failed: {exc}")
