"""
SolidWorks MCP tool schemas: documents
--------------------------------------
Document lifecycle: create, open, save, close, inspect.

Split out of server.py, which had grown past 3800 lines with roughly half of
that a single list literal. The schemas are data, not behaviour: keeping them
beside the dispatch code made both harder to find.
"""

from mcp.types import Tool

TOOLS = [
    Tool(
        name="create_new_part",
        description="Create a new part document.",
        inputSchema={"type": "object", "properties": {}, "required": []}
    ),
    Tool(
        name="create_new_assembly",
        description="Create a new assembly document.",
        inputSchema={"type": "object", "properties": {}, "required": []}
    ),
    Tool(
        name="open_document",
        description="Open an existing SolidWorks document.",
        inputSchema={
            "type": "object",
            "properties": {
                "filepath": {"type": "string", "description": "Path to file"},
                "read_only": {"type": "boolean", "default": False,
                              "description": "Open read-only (no file lock)"},
                "silent": {"type": "boolean", "default": False,
                           "description": "Suppress SolidWorks prompts while loading"},
                "view_only": {"type": "boolean", "default": False,
                              "description": "View-only (Large Design Review) open"},
                "lightweight": {"type": "boolean", "default": False,
                                "description": "Load assembly components lightweight"},
                "configuration": {"type": "string",
                                  "description": "Configuration to open (default: last saved)"},
                "dont_load_hidden_components": {"type": "boolean", "default": False}
            },
            "required": ["filepath"]
        }
    ),
    Tool(
        name="save_document",
        description="Save the active document. Save3 handled with proper "
                    "out-parameters (no Type mismatch on SW2026). Refuses to overwrite an "
                    "existing different file unless overwrite=true, checks the "
                    "extension against the document type, and verifies the "
                    "file on disk afterwards.",
        inputSchema={
            "type": "object",
            "properties": {
                "filepath": {"type": "string", "description": "Path to save (optional for Save As)"},
                "overwrite": {"type": "boolean", "default": False,
                              "description": "Allow replacing an existing different file"},
                "copy": {"type": "boolean", "default": False,
                         "description": "Save a copy under filepath; the active document keeps its own path (needs filepath)"},
                "save_referenced": {"type": "boolean", "default": False,
                                    "description": "Also save referenced documents (assemblies/drawings; needs filepath)"}
            },
            "required": []
        }
    ),
    Tool(
        name="close_document",
        description="Close the active document. RECOVERY: close_document("
                    "save=false) then open_document reverts the model to the "
                    "untouched on-disk copy (use after Freeze Bar / in-memory "
                    "corruption). Refuses to close a document with unsaved "
                    "changes unless save=true or discard_changes=true.",
        inputSchema={
            "type": "object",
            "properties": {
                "save": {"type": "boolean", "default": False, "description": "Save before closing (aborts if save fails)"},
                "discard_changes": {"type": "boolean", "default": False,
                                    "description": "Allow closing a dirty document without saving"}
            },
            "required": []
        }
    ),
    Tool(
        name="get_document_info",
        description="Get info about the active document (title, type, "
                    "path, feature/body counts). FIXED for SW2026.",
        inputSchema={"type": "object", "properties": {}, "required": []}
    ),
    Tool(
        name="list_open_documents",
        description="List all open documents.",
        inputSchema={"type": "object", "properties": {}, "required": []}
    ),
]
