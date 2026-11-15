"""
SolidWorks Document Operations
------------------------------
Create, open, save, and manage SolidWorks documents.
"""

import os
import logging
import traceback
from typing import Optional, Dict

import win32com.client
import pythoncom

from ..constants import SwErrors, SwDocumentTypes, SwFileTypes, SwSaveAsOptions
from ..utils import find_template
from .com_utils import com_get, resolve_solidworks_constant, typed

logger = logging.getLogger(__name__)


class DocumentOperations:
    """
    Mixin class for document operations

    Requires parent class to have:
    - self._sw_app: SolidWorks application object
    - self.is_connected: Connection status property
    - self.connect(): Connection method
    - self._result(): Result factory method
    - self._units: UnitConverter instance
    """

    def _resolve_document_template(self, document_type):
        """Resolve configured, discovered, or SOLIDWORKS-default template."""
        kind = str(document_type).lower()
        attributes = {
            "part": "part_template",
            "assembly": "assembly_template",
            "drawing": "drawing_template",
        }
        preference_names = {
            "part": "swDefaultTemplatePart",
            "assembly": "swDefaultTemplateAssembly",
            "drawing": "swDefaultTemplateDrawing",
        }
        if kind not in attributes:
            return None, "unsupported"
        configured = str(getattr(
            self._config, attributes[kind], "auto") or "auto")
        if configured.lower() != "auto":
            path = os.path.abspath(configured)
            return (path, "mcp_config") if os.path.isfile(path) else (
                None, "configured_path_missing")
        discovered = find_template(kind)
        if discovered and os.path.isfile(discovered):
            return os.path.abspath(discovered), "filesystem_discovery"
        try:
            preference = resolve_solidworks_constant(preference_names[kind])
            native_default = str(com_get(
                self._sw_app, "GetUserPreferenceStringValue", preference,
                default="") or "")
            if native_default and os.path.isfile(native_default):
                return os.path.abspath(native_default), "solidworks_user_preference"
        except (LookupError, OSError):
            pass
        return None, "not_configured"

    def _create_from_template(self, document_type):
        template, source = self._resolve_document_template(document_type)
        if not template:
            return None, self._error(
                "CAPABILITY_UNAVAILABLE",
                f"No valid {document_type} template is configured",
                recoverable=True,
                recommended_actions=[
                    "Set the default template in SOLIDWORKS System Options, "
                    "or configure its absolute path in solidworks_mcp/config.json."],
                details={"document_type": document_type,
                         "template_source": source})
        doc = self._sw_app.NewDocument(template, 0, 0, 0)
        if doc is None:
            return None, self._error(
                "COM_MEMBER_MISMATCH",
                f"SOLIDWORKS rejected the {document_type} template",
                recoverable=True,
                details={"template": template, "template_source": source})
        return doc, {"template": template, "template_source": source}

    def create_new_part(self) -> Dict:
        """
        Create a new part document

        Returns:
            Result dictionary with document info
        """
        try:
            if not self.is_connected:
                r = self.connect()
                if not r["success"]:
                    return r

            doc, template_info = self._create_from_template("part")
            if doc is None:
                return template_info

            # Set view
            try:
                doc.ShowNamedView2("*Isometric", 7)
                doc.ViewZoomtofit2()
            except:
                pass

            title = self._get_doc_title(doc)

            return self._result(True, f"Created part: {title}",
                              SwErrors.swSuccess,
                              {"name": title, "type": "Part",
                               **template_info})

        except Exception as e:
            logger.error(f"Create part error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swFileLoadError)

    def create_new_assembly(self) -> Dict:
        """
        Create a new assembly document

        Returns:
            Result dictionary with document info
        """
        try:
            if not self.is_connected:
                r = self.connect()
                if not r["success"]:
                    return r

            doc, template_info = self._create_from_template("assembly")
            if doc is None:
                return template_info

            try:
                doc.ShowNamedView2("*Isometric", 7)
                doc.ViewZoomtofit2()
            except:
                pass

            title = self._get_doc_title(doc)

            return self._result(True, f"Created assembly: {title}",
                              SwErrors.swSuccess,
                              {"name": title, "type": "Assembly",
                               **template_info})

        except Exception as e:
            logger.error(f"Create assembly error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swFileLoadError)

    NEUTRAL_IMPORT_EXTENSIONS = (".step", ".stp", ".iges", ".igs", ".x_t",
                                 ".x_b", ".sat", ".stl")

    def _import_neutral_file(self, filepath: str, ext: str) -> Dict:
        """Import a STEP/IGES/Parasolid/ACIS/STL file as a new part."""
        errors = win32com.client.VARIANT(
            pythoncom.VT_BYREF | pythoncom.VT_I4, 0)
        import_data = None
        try:
            import_data = self._sw_app.GetImportFileData(filepath)
        except Exception as exc:
            logger.debug(f"GetImportFileData failed: {exc}")
        if import_data is None:
            # Formats without import options (e.g. STL) need an explicit
            # null dispatch - plain None is a type mismatch.
            import_data = win32com.client.VARIANT(pythoncom.VT_DISPATCH, None)
        doc = self._sw_app.LoadFile4(filepath, "", import_data, errors)
        if doc is None or errors.value != 0:
            return self._result(False,
                f"Failed to import {ext} file (error {errors.value})",
                SwErrors.swFileLoadError, {"errors": int(errors.value)})
        title = self._get_doc_title(doc)
        return self._result(True, f"Imported: {title}", SwErrors.swSuccess,
                            {"name": title, "path": filepath,
                             "imported_format": ext.lstrip("."),
                             "note": "Imported as a new unsaved part; "
                                     "open options do not apply"})

    def open_document(self, filepath: str, read_only: bool = False,
                      silent: bool = False, view_only: bool = False,
                      lightweight: bool = False,
                      configuration: str = "",
                      dont_load_hidden_components: bool = False) -> Dict:
        """
        Open an existing document

        Args:
            filepath: Path to SolidWorks file
            read_only: Open read-only (no lock on the file)
            silent: Suppress SolidWorks prompts while loading
            view_only: Large Design Review style view-only open
            lightweight: Load assembly components lightweight
            configuration: Configuration to open (default: last saved)
            dont_load_hidden_components: Skip hidden components (assemblies)

        Returns:
            Result dictionary
        """
        try:
            if not self.is_connected:
                r = self.connect()
                if not r["success"]:
                    return r

            if not os.path.exists(filepath):
                return self._result(False, f"File not found: {filepath}",
                                  SwErrors.swFileNotFoundError)

            # Determine document type from extension
            ext = os.path.splitext(filepath)[1].lower()

            # Neutral CAD formats cannot go through OpenDoc6 (it fails with
            # error 2097152); they are imported with LoadFile4.
            if ext in self.NEUTRAL_IMPORT_EXTENSIONS:
                return self._import_neutral_file(filepath, ext)
            type_map = {
                ".sldprt": SwDocumentTypes.swDocPART,
                ".sldasm": SwDocumentTypes.swDocASSEMBLY,
                ".slddrw": SwDocumentTypes.swDocDRAWING,
            }
            doc_type = type_map.get(ext, SwDocumentTypes.swDocPART)

            # Open document
            errors = win32com.client.VARIANT(pythoncom.VT_BYREF | pythoncom.VT_I4, 0)
            warnings = win32com.client.VARIANT(pythoncom.VT_BYREF | pythoncom.VT_I4, 0)

            # swOpenDocOptions_e bits (values from swconst.tlb)
            options = 0
            if silent:
                options |= 1
            if read_only:
                options |= 2
            if view_only:
                options |= 4
            if lightweight:
                options |= 128 | 64   # load lightweight + override user pref
            if dont_load_hidden_components:
                options |= 256

            doc = self._sw_app.OpenDoc6(filepath, int(doc_type), options,
                                        configuration or "", errors, warnings)

            if doc is None or errors.value != 0:
                return self._result(False, f"Failed to open (error {errors.value})",
                                  SwErrors.swFileLoadError,
                                  {"errors": int(errors.value),
                                   "warnings": int(warnings.value)})

            title = self._get_doc_title(doc)
            data = {"name": title, "path": filepath, "options": options,
                    "warnings": int(warnings.value)}
            if configuration:
                data["configuration"] = configuration

            return self._result(True, f"Opened: {title}",
                              SwErrors.swSuccess, data)

        except Exception as e:
            logger.error(f"Open document error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swFileLoadError)

    def save_document(self, filepath: str = None,
                      overwrite: bool = True, copy: bool = False,
                      save_referenced: bool = False) -> Dict:
        """
        Save the active document
        FIXED v4.1: Use doc.SaveAs() as primary method (avoids COM type mismatch
        with Extension.SaveAs where None parameter fails in SW 2025).

        Args:
            filepath: Path to save (None = save in place)
            overwrite: Allow replacing an existing different file (the MCP
                tool layer defaults this to False; internal callers True)
            copy: Save a copy under filepath; the active document keeps its
                own path and stays open (needs filepath)
            save_referenced: Also save referenced documents (assemblies and
                drawings; needs filepath)

        Returns:
            Result dictionary
        """
        try:
            doc, err = self.get_active_doc()
            if err:
                return err

            if (copy or save_referenced) and not filepath:
                return self._result(False,
                    "copy / save_referenced need a filepath",
                    SwErrors.swInvalidInput)

            if filepath:
                # Ensure absolute path
                filepath = os.path.abspath(filepath)

                # Guard: extension must match the document type, and an
                # existing different file must not be clobbered silently.
                ext = os.path.splitext(filepath)[1].lower()
                doc_type = com_get(doc, "GetType", default=-1)
                native = {int(SwDocumentTypes.swDocPART): ".sldprt",
                          int(SwDocumentTypes.swDocASSEMBLY): ".sldasm",
                          int(SwDocumentTypes.swDocDRAWING): ".slddrw"}
                if (ext in (".sldprt", ".sldasm", ".slddrw")
                        and native.get(doc_type) not in (None, ext)):
                    return self._result(False,
                        f"Extension '{ext}' does not match the active "
                        f"document type (expected '{native.get(doc_type)}')",
                        SwErrors.swInvalidFileType)
                current = self._get_doc_path(doc)
                same_file = bool(current) and (
                    os.path.normcase(os.path.abspath(current))
                    == os.path.normcase(filepath))
                if (os.path.exists(filepath) and not overwrite
                        and not same_file):
                    return self._result(False,
                        f"File already exists: {filepath}. Pass "
                        f"overwrite=true to replace it.",
                        SwErrors.swInvalidInput, {"path": filepath})
                before_mtime = (os.path.getmtime(filepath)
                                if os.path.exists(filepath) else None)

                # Ensure directory exists
                dir_path = os.path.dirname(filepath)
                if dir_path and not os.path.exists(dir_path):
                    os.makedirs(dir_path)

                saved = False
                method_used = ""
                # swSaveAsOptions_e: Silent=1, Copy=2, SaveReferenced=4
                extra_options = (2 if copy else 0) | (4 if save_referenced else 0)
                ext_options = (1 | extra_options) if extra_options else 0
                path_before = self._get_doc_path(doc)

                # Method 1: doc.SaveAs (simplest, most reliable for SW 2025);
                # it cannot express copy / save-referenced.
                if not extra_options:
                    try:
                        result = doc.SaveAs(filepath)
                        if result:
                            saved = True
                            method_used = "SaveAs"
                    except Exception as e:
                        logger.debug(f"doc.SaveAs failed: {e}")

                # Method 2: Extension.SaveAs with proper VARIANT null dispatch
                if not saved:
                    try:
                        empty_export = win32com.client.VARIANT(pythoncom.VT_DISPATCH, None)
                        errors = win32com.client.VARIANT(pythoncom.VT_BYREF | pythoncom.VT_I4, 0)
                        warnings = win32com.client.VARIANT(pythoncom.VT_BYREF | pythoncom.VT_I4, 0)

                        result = doc.Extension.SaveAs(
                            filepath, 0, ext_options, empty_export, errors,
                            warnings
                        )
                        if result and errors.value == 0:
                            saved = True
                            method_used = "Extension.SaveAs"
                    except Exception as e:
                        logger.debug(f"Extension.SaveAs failed: {e}")

                # Method 3: Extension.SaveAs2
                if not saved:
                    try:
                        errors = win32com.client.VARIANT(pythoncom.VT_BYREF | pythoncom.VT_I4, 0)
                        warnings = win32com.client.VARIANT(pythoncom.VT_BYREF | pythoncom.VT_I4, 0)

                        result = doc.Extension.SaveAs2(
                            filepath, 0, ext_options, None, "", False, errors,
                            warnings
                        )
                        if result:
                            saved = True
                            method_used = "Extension.SaveAs2"
                    except Exception as e:
                        logger.debug(f"Extension.SaveAs2 failed: {e}")

                if not saved:
                    return self._result(False, "Save failed - all methods attempted",
                                      SwErrors.swFileSaveError)

                # Read-back: the file must exist and be freshly written.
                if not os.path.exists(filepath):
                    return self._result(False,
                        f"Save reported success but file is missing: {filepath}",
                        SwErrors.swFileSaveError)
                if (before_mtime is not None
                        and os.path.getmtime(filepath) <= before_mtime):
                    return self._result(False,
                        f"Save reported success but file was not updated: "
                        f"{filepath}", SwErrors.swFileSaveError)

                if copy and self._get_doc_path(doc) != path_before:
                    return self._result(False,
                        "Copy was written but the active document was "
                        "re-pointed to the new file",
                        SwErrors.swFileSaveError,
                        {"path": filepath,
                         "active_path": self._get_doc_path(doc)})

                return self._result(True, f"Saved: {filepath} [{method_used}]",
                                  SwErrors.swSuccess,
                                  {"path": filepath, "method": method_used,
                                   "copy": bool(copy),
                                   "save_referenced": bool(save_referenced)})
            else:
                if not self._get_doc_path(doc):
                    return self._result(False,
                        "Document has never been saved - pass a filepath "
                        "(in-place save would open a dialog).",
                        SwErrors.swFileSaveError)
                # Save in place. Save3 has [in,out] errors/warnings params:
                # the typed wrapper requires explicit placeholders and
                # returns a tuple (ok, errors, warnings); calling the
                # dynamic version without them raises Type mismatch.
                ok = False
                errors_v = 0
                warnings_v = 0
                saved_via = ""

                md_typed = typed(doc, "IModelDoc2")
                if md_typed is not None:
                    try:
                        ret = md_typed.Save3(
                            int(SwSaveAsOptions.swSaveAsOptions_Silent), 0, 0)
                        if isinstance(ret, tuple):
                            ok = bool(ret[0])
                            errors_v = ret[1] if len(ret) > 1 else 0
                            warnings_v = ret[2] if len(ret) > 2 else 0
                        else:
                            ok = bool(ret)
                        saved_via = "IModelDoc2.Save3(typed)"
                    except Exception as e:
                        logger.debug(f"Typed Save3 failed: {e}")

                if not ok and not saved_via:
                    # Dynamic fallback with VARIANT byref out-params
                    try:
                        errors = win32com.client.VARIANT(
                            pythoncom.VT_BYREF | pythoncom.VT_I4, 0)
                        warnings = win32com.client.VARIANT(
                            pythoncom.VT_BYREF | pythoncom.VT_I4, 0)
                        ok = bool(doc.Save3(
                            int(SwSaveAsOptions.swSaveAsOptions_Silent),
                            errors, warnings))
                        errors_v = errors.value
                        warnings_v = warnings.value
                        saved_via = "Save3(dynamic)"
                    except Exception as e:
                        logger.debug(f"Dynamic Save3 failed: {e}")

                if not ok:
                    return self._result(False,
                        f"Save failed (errors={errors_v}, warnings={warnings_v})",
                        SwErrors.swFileSaveError,
                        {"errors": errors_v, "warnings": warnings_v})

                path = self._get_doc_path(doc)
                return self._result(True, f"Saved: {path}",
                                  SwErrors.swSuccess,
                                  {"path": path, "method": saved_via,
                                   "errors": errors_v, "warnings": warnings_v})

        except Exception as e:
            logger.error(f"Save error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swFileSaveError)

    def close_document(self, save: bool = False,
                       discard_changes: bool = False) -> Dict:
        """
        Close the active document

        Args:
            save: Save before closing (abort if the save fails)
            discard_changes: Required to close a document with unsaved
                changes when save=False (guards against silent data loss)

        Returns:
            Result dictionary
        """
        try:
            doc, err = self.get_active_doc()
            if err:
                # Only "nothing open" is a benign no-op; a connection
                # failure must not be reported as a successful close.
                if err.get("error_code") == int(SwErrors.swNoActiveDocument):
                    return self._result(True, "No document to close")
                return err

            title = self._get_doc_title(doc)

            if save:
                # Reuse save_document: raw doc.Save3(0,0,0) mishandles the
                # [in,out] errors/warnings params (Type mismatch on SW2026)
                saved = self.save_document()
                if not saved.get("success"):
                    saved["message"] = (f"Not closed - save failed: "
                                        f"{saved.get('message')}")
                    return saved
            elif not discard_changes:
                dirty = com_get(doc, "GetSaveFlag", default=False)
                if dirty:
                    return self._result(False,
                        f"'{title}' has unsaved changes. Pass save=true to "
                        f"save them, or discard_changes=true to close "
                        f"without saving.", SwErrors.swInvalidInput,
                        {"document": title, "unsaved_changes": True})

            self._sw_app.CloseDoc(title)

            # Verify it is really gone
            still_open = False
            try:
                nxt = self._sw_app.ActiveDoc
                still_open = (nxt is not None and
                              self._get_doc_title(nxt) == title)
            except Exception:
                pass
            if still_open:
                return self._result(False,
                    f"'{title}' is still open after CloseDoc",
                    SwErrors.swUnknownError, {"document": title})

            return self._result(True, f"Closed: {title}",
                              SwErrors.swSuccess, {"document": title})

        except Exception as e:
            logger.error(f"Close error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def get_document_info(self) -> Dict:
        """
        Get information about the active document.
        FIXED v5.0: GetType is a PROPERTY (int) in SW 2025/2026 dynamic COM -
        calling it as doc.GetType() raised "'int' object is not callable".
        All member access now goes through com_get().

        Returns:
            Result dictionary with document details
        """
        try:
            doc, err = self.get_active_doc()
            if err:
                return err

            type_names = {
                0: "None",
                1: "Part",
                2: "Assembly",
                3: "Drawing"
            }

            doc_type = com_get(doc, "GetType", default=-1)
            title = self._get_doc_title(doc)
            path = self._get_doc_path(doc)

            info = {
                "title": title,
                "path": path if path else "Not saved",
                "type": type_names.get(doc_type, "Unknown"),
                "type_code": doc_type,
            }

            # Extra diagnostics (best effort)
            try:
                info["feature_count"] = com_get(
                    doc, "GetFeatureCount", default=None)
            except Exception:
                pass
            try:
                active_sketch = doc.SketchManager.ActiveSketch
                info["has_active_sketch"] = active_sketch is not None
            except Exception:
                info["has_active_sketch"] = None
            if doc_type == int(SwDocumentTypes.swDocPART):
                try:
                    bodies = doc.GetBodies2(0, False)  # solid bodies incl. hidden
                    info["solid_body_count"] = len(bodies) if bodies else 0
                except Exception:
                    info["solid_body_count"] = None

            return self._result(True, f"{title} ({info['type']})",
                              SwErrors.swSuccess, info)

        except Exception as e:
            logger.error(f"Get info error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def list_open_documents(self) -> Dict:
        """
        List all open documents

        Returns:
            Result dictionary with document list
        """
        try:
            if not self.is_connected:
                r = self.connect()
                if not r["success"]:
                    return r

            docs = []

            # GetFirstDocument is a PROPERTY in SW 2025 COM, not a method.
            # Calling it as a method raises DISP_E_MEMBERNOTFOUND
            # (-2147352573, "Member not found").
            try:
                doc = self._sw_app.GetFirstDocument
            except AttributeError:
                doc = self._sw_app.GetFirstDocument()

            while doc:
                try:
                    # GetTitle / GetType are properties in SW 2025
                    title = doc.GetTitle
                    try:
                        doc_type = doc.GetType
                    except:
                        doc_type = doc.GetType()

                    type_names = {1: "Part", 2: "Assembly", 3: "Drawing"}

                    docs.append({
                        "title": title,
                        "type": type_names.get(doc_type, "Unknown")
                    })
                except:
                    pass

                # GetNext is a PROPERTY in SW 2025 COM
                try:
                    doc = doc.GetNext
                except:
                    break

            return self._result(True, f"{len(docs)} document(s) open",
                              SwErrors.swSuccess, {"documents": docs})

        except Exception as e:
            logger.error(f"List documents error: {e}\n{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)
