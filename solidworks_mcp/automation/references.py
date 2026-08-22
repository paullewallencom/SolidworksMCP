"""
SolidWorks Document Search and References
------------------------------------------
An agent that can only see the open document is working blind in a real
project, where a part lives in a folder with two hundred siblings and is
used by assemblies nobody remembers. These tools answer the three
questions that come up before any edit:

- search_documents: which files exist, by name and by type;
- list_document_references: what does this document use, and is any of it
  missing;
- find_where_used: which assemblies and drawings use this part, so a
  change can be made knowing what it breaks.

SolidWorks keeps no reverse index outside PDM: a document records what it
references, never what references it. find_where_used therefore builds
the reverse map by reading the dependencies of every assembly and drawing
in a folder tree. That is affordable because
ISldWorks::GetDocumentDependencies2 reads a file's references without
opening it - no window, no rebuild, no load time.

GetDocumentDependencies2 returns a flat array of alternating name and
path entries rather than a list of pairs, which is why the parsing here
walks it two at a time.
"""

import logging
import os
import traceback
from typing import Dict, List, Optional

from ..constants import SwErrors

logger = logging.getLogger(__name__)

DOCUMENT_EXTENSIONS = {
    ".sldprt": "part",
    ".sldasm": "assembly",
    ".slddrw": "drawing",
}

REFERENCING_EXTENSIONS = (".sldasm", ".slddrw")

# GetDocumentDependencies2 returns [name, path, name, path, ...] when
# AddReadOnlyInfo is False.
DEPENDENCY_STRIDE = 2

# Scanning is capped so a tool call cannot walk a whole drive by accident.
DEFAULT_FILE_LIMIT = 500


class ReferenceOperations:
    """
    Mixin: find documents on disk and follow the references between them.

    Relies on the combined automation class for get_active_doc, _result,
    _get_doc_path and the connected SolidWorks application.
    """

    # ========================================================================
    # Helpers
    # ========================================================================

    @staticmethod
    def _document_kind(path: str) -> Optional[str]:
        """part, assembly, drawing - or None for anything else."""
        return DOCUMENT_EXTENSIONS.get(os.path.splitext(path)[1].lower())

    @staticmethod
    def _iter_documents(directory: str, recursive: bool,
                        extensions, limit: int):
        """
        Walk a folder for SolidWorks files, in directory order.

        Backup copies SolidWorks leaves behind (~$ prefixes) are skipped;
        they reference the same files and would double every answer.
        """
        found = []
        for root, folders, files in os.walk(directory):
            if not recursive:
                folders[:] = []
            for filename in files:
                if filename.startswith("~$"):
                    continue
                if filename.lower().endswith(tuple(extensions)):
                    found.append(os.path.join(root, filename))
                    if len(found) >= limit:
                        return found, True
        return found, False

    def _resolve_target(self, filepath: Optional[str]):
        """The file to work on: the argument, or the active document."""
        if filepath:
            path = os.path.abspath(filepath)
            if not os.path.exists(path):
                return None, self._result(False, f"File not found: {path}",
                                          SwErrors.swFileNotFoundError)
            return path, None

        doc, err = self.get_active_doc()
        if err:
            return None, err
        path = self._get_doc_path(doc)
        if not path:
            return None, self._result(False,
                "The active document has never been saved, so it has no "
                "path to look up. Save it first, or pass filepath.",
                SwErrors.swInvalidInput)
        return path, None

    def _dependencies_of(self, path: str) -> List[Dict]:
        """
        The documents one file references, read without opening it.

        Returns one entry per reference with the name SolidWorks recorded,
        the resolved path, and whether that path is actually on disk - a
        missing reference is the usual cause of a broken assembly, and it
        is invisible until someone looks.
        """
        try:
            raw = self._sw_app.GetDocumentDependencies2(path, True, False,
                                                        False)
        except Exception as exc:
            logger.debug(f"GetDocumentDependencies2({path}) failed: {exc}")
            return []
        if not raw:
            return []

        entries = list(raw)
        references = []
        seen = set()
        for index in range(0, len(entries) - 1, DEPENDENCY_STRIDE):
            name = str(entries[index] or "")
            reference = str(entries[index + 1] or "")
            if not reference:
                continue
            key = os.path.normcase(os.path.abspath(reference))
            if key in seen or key == os.path.normcase(os.path.abspath(path)):
                continue
            seen.add(key)
            references.append({
                "name": name,
                "path": reference,
                "file": os.path.basename(reference),
                "kind": self._document_kind(reference),
                "exists": os.path.exists(reference),
            })
        return references

    # ========================================================================
    # Tools
    # ========================================================================

    def search_documents(self, directory: str, pattern: str = None,
                         doc_types: List[str] = None,
                         recursive: bool = True,
                         limit: int = DEFAULT_FILE_LIMIT) -> Dict:
        """
        Find SolidWorks files in a folder, by name fragment and by type.

        This is how an agent locates the file it was asked about when it
        was given a name rather than a path.

        Args:
            directory: Folder to search
            pattern: Case-insensitive fragment of the file name; all files
                when omitted
            doc_types: Any of part, assembly and drawing; all three by
                default
            recursive: Search sub-folders too
            limit: Maximum number of files to return
        """
        try:
            root = os.path.abspath(directory or "")
            if not os.path.isdir(root):
                return self._result(False,
                    f"Not a folder: {root}", SwErrors.swFileNotFoundError)

            kinds = [k.strip().lower() for k in (doc_types or [])]
            unknown = [k for k in kinds
                       if k not in set(DOCUMENT_EXTENSIONS.values())]
            if unknown:
                return self._result(False,
                    f"Unknown doc_types {unknown}. "
                    f"Supported: {sorted(set(DOCUMENT_EXTENSIONS.values()))}",
                    SwErrors.swInvalidInput)

            extensions = [ext for ext, kind in DOCUMENT_EXTENSIONS.items()
                          if not kinds or kind in kinds]
            paths, truncated = self._iter_documents(
                root, recursive, extensions, max(1, int(limit)))

            needle = (pattern or "").strip().lower()
            documents = []
            for path in paths:
                if needle and needle not in os.path.basename(path).lower():
                    continue
                documents.append({
                    "path": path,
                    "file": os.path.basename(path),
                    "kind": self._document_kind(path),
                    "size_bytes": os.path.getsize(path),
                    "modified": os.path.getmtime(path),
                })
            documents.sort(key=lambda d: d["modified"], reverse=True)

            return self._result(True,
                f"{len(documents)} document(s) in {root}"
                + (f" (scan stopped at {limit} files)" if truncated else ""),
                SwErrors.swSuccess,
                {"directory": root, "documents": documents,
                 "count": len(documents), "truncated": truncated})
        except Exception as e:
            logger.error(f"search_documents error: {e}\n"
                         f"{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def list_document_references(self, filepath: str = None) -> Dict:
        """
        List the documents a part, assembly or drawing references.

        Reports each reference with the path SolidWorks has recorded and
        whether that file is on disk, so a broken reference is named rather
        than discovered later as a failed rebuild.

        Args:
            filepath: Document to inspect; the active one when omitted
        """
        try:
            path, err = self._resolve_target(filepath)
            if err:
                return err

            references = self._dependencies_of(path)
            missing = [r for r in references if not r["exists"]]
            counts = {}
            for reference in references:
                kind = reference["kind"] or "other"
                counts[kind] = counts.get(kind, 0) + 1

            message = (f"{os.path.basename(path)} references "
                       f"{len(references)} document(s)")
            if missing:
                message += f"; {len(missing)} MISSING from disk"
            return self._result(True, message, SwErrors.swSuccess,
                {"document": path, "references": references,
                 "count": len(references), "missing": missing,
                 "by_kind": counts})
        except Exception as e:
            logger.error(f"list_document_references error: {e}\n"
                         f"{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)

    def find_where_used(self, filepath: str = None,
                        directory: str = None,
                        recursive: bool = True,
                        include_drawings: bool = True,
                        limit: int = DEFAULT_FILE_LIMIT) -> Dict:
        """
        Find the assemblies and drawings that use a document.

        Answer this before changing a shared part: SolidWorks keeps no
        reverse index, so the question is answered by reading the
        references of every assembly and drawing in a folder tree. The
        files are read without being opened, which is what makes scanning
        a project folder practical.

        Args:
            filepath: Document to look for; the active one when omitted
            directory: Folder tree to scan; the document's own folder when
                omitted
            recursive: Scan sub-folders too
            include_drawings: Report drawings as well as assemblies
            limit: Maximum number of files to read
        """
        try:
            path, err = self._resolve_target(filepath)
            if err:
                return err

            root = os.path.abspath(directory or os.path.dirname(path))
            if not os.path.isdir(root):
                return self._result(False,
                    f"Not a folder: {root}", SwErrors.swFileNotFoundError)

            extensions = (REFERENCING_EXTENSIONS if include_drawings
                          else (".sldasm",))
            candidates, truncated = self._iter_documents(
                root, recursive, extensions, max(1, int(limit)))

            wanted = os.path.normcase(os.path.abspath(path))
            parents = []
            unreadable = []
            for candidate in candidates:
                if os.path.normcase(os.path.abspath(candidate)) == wanted:
                    continue
                references = self._dependencies_of(candidate)
                if not references:
                    # An assembly or drawing with no references at all is
                    # not a real case; the file could not be read.
                    unreadable.append(candidate)
                    continue
                for reference in references:
                    if os.path.normcase(
                            os.path.abspath(reference["path"])) == wanted:
                        parents.append({
                            "path": candidate,
                            "file": os.path.basename(candidate),
                            "kind": self._document_kind(candidate),
                            "reference_name": reference["name"],
                        })
                        break

            direct = [p for p in parents if p["kind"] == "assembly"]
            drawings = [p for p in parents if p["kind"] == "drawing"]
            message = (f"{os.path.basename(path)} is used by "
                       f"{len(direct)} assembly/assemblies")
            if include_drawings:
                message += f" and {len(drawings)} drawing(s)"
            message += f" in {root}"
            if truncated:
                message += f" (scan stopped at {limit} files)"

            return self._result(True, message, SwErrors.swSuccess,
                {"document": path, "directory": root,
                 "used_by": parents, "assemblies": direct,
                 "drawings": drawings, "count": len(parents),
                 "files_scanned": len(candidates),
                 "unreadable": unreadable, "truncated": truncated})
        except Exception as e:
            logger.error(f"find_where_used error: {e}\n"
                         f"{traceback.format_exc()}")
            return self._result(False, f"Error: {e}", SwErrors.swUnknownError)
