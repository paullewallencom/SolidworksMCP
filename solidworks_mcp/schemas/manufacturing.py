"""
SolidWorks MCP tool schemas: manufacturing package
---------------------------------------------------
One call that turns the active document into the folder a shop receives.
"""

from mcp.types import Tool

TOOLS = [
    Tool(
        name="export_manufacturing_package",
        description="Export everything a shop needs from the active document "
                    "in one call: a STEP for every part and for the assembly, "
                    "a DXF flat pattern for every sheet metal part, a PDF of "
                    "the drawing sitting beside each model, and a "
                    "manifest.json listing every file with its material and "
                    "mass. Walks an assembly component by component, so a "
                    "20-part machine takes one call rather than sixty. "
                    "Documents it had to open are closed again afterwards.",
        inputSchema={
            "type": "object",
            "properties": {
                "output_dir": {"type": "string",
                               "description": "Folder to write the package "
                                              "into; created if missing"},
                "formats": {"type": "array", "items": {"type": "string"},
                            "description": "Subset of step, dxf and pdf; all "
                                           "three by default"},
                "include_drawings": {"type": "boolean", "default": True,
                                     "description": "Look for a drawing of "
                                                    "the same name beside "
                                                    "each model"},
                "per_sheet_pdf": {"type": "boolean", "default": False,
                                  "description": "One PDF per sheet rather "
                                                 "than one per drawing"},
                "include_assembly": {"type": "boolean", "default": True,
                                     "description": "Export a STEP of the "
                                                    "assembly itself too"},
                "overwrite": {"type": "boolean", "default": False,
                              "description": "Replace files that already "
                                             "exist in output_dir"},
                "unit": {"type": "string"},
            },
            "required": ["output_dir"],
        },
    ),
]
