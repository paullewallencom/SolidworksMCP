"""
SolidWorks MCP tool schemas: document search and references
-------------------------------------------------------------
Finding files on disk, and following the references between them in both
directions.
"""

from mcp.types import Tool

TOOLS = [
    Tool(
        name="search_documents",
        description="Find SolidWorks files in a folder by name fragment and "
                    "type. Use this to locate a part when you were given a "
                    "name rather than a path, before opening anything.",
        inputSchema={
            "type": "object",
            "properties": {
                "directory": {"type": "string",
                              "description": "Folder to search"},
                "pattern": {"type": "string",
                            "description": "Case-insensitive fragment of the "
                                           "file name; all files when "
                                           "omitted"},
                "doc_types": {"type": "array", "items": {"type": "string"},
                              "description": "Any of part, assembly and "
                                             "drawing; all three by default"},
                "recursive": {"type": "boolean", "default": True},
                "limit": {"type": "integer", "default": 500,
                          "description": "Maximum number of files to return"},
            },
            "required": ["directory"],
        },
    ),
    Tool(
        name="list_document_references",
        description="List the documents a part, assembly or drawing "
                    "references, each with the path SolidWorks recorded and "
                    "whether that file is still on disk. A missing reference "
                    "is the usual cause of a broken assembly and is "
                    "invisible until someone looks.",
        inputSchema={
            "type": "object",
            "properties": {
                "filepath": {"type": "string",
                             "description": "Document to inspect; the active "
                                            "one when omitted"},
            },
        },
    ),
    Tool(
        name="find_where_used",
        description="Find the assemblies and drawings that use a document - "
                    "the question to answer before changing a shared part. "
                    "SolidWorks keeps no reverse index, so this reads the "
                    "references of every assembly and drawing in a folder "
                    "tree; the files are read without being opened, which "
                    "makes scanning a project folder practical.",
        inputSchema={
            "type": "object",
            "properties": {
                "filepath": {"type": "string",
                             "description": "Document to look for; the active "
                                            "one when omitted"},
                "directory": {"type": "string",
                              "description": "Folder tree to scan; the "
                                             "document's own folder when "
                                             "omitted"},
                "recursive": {"type": "boolean", "default": True},
                "include_drawings": {"type": "boolean", "default": True,
                                     "description": "Report drawings as well "
                                                    "as assemblies"},
                "limit": {"type": "integer", "default": 500,
                          "description": "Maximum number of files to read"},
            },
        },
    ),
]
