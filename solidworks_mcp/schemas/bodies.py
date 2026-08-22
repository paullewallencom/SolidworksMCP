"""
SolidWorks MCP tool schemas: bodies
-----------------------------------
Solid body listing, visibility and appearance.

Split out of server.py, which had grown past 3800 lines with roughly half of
that a single list literal. The schemas are data, not behaviour: keeping them
beside the dispatch code made both harder to find.
"""

from mcp.types import Tool

TOOLS = [
    Tool(
        name="list_bodies",
        description="List solid bodies: name, visibility, bbox, face count.",
        inputSchema={
            "type": "object",
            "properties": {
                "include_hidden": {"type": "boolean", "default": True},
                "unit": {"type": "string"}
            },
            "required": []
        }
    ),
    Tool(
        name="show_body",
        description="Show a hidden body by name.",
        inputSchema={
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"]
        }
    ),
    Tool(
        name="hide_body",
        description="Hide a body by name.",
        inputSchema={
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"]
        }
    ),
    Tool(
        name="rename_body",
        description="Rename a solid body.",
        inputSchema={
            "type": "object",
            "properties": {
                "old_name": {"type": "string"},
                "new_name": {"type": "string"}
            },
            "required": ["old_name", "new_name"]
        }
    ),
    Tool(
        name="set_body_transparency",
        description="Set ONLY body transparency (0.0 opaque .. 1.0 invisible), "
                    "preserving colour. Write goes through a proper VARIANT "
                    "array and is verified by read-back (raw writes corrupt "
                    "appearance on SW2026 - black body). Useful for overlaying "
                    "a result over a reference body.",
        inputSchema={
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "transparency": {"type": "number", "default": 0.5}
            },
            "required": ["name"]
        }
    ),
    Tool(
        name="set_body_color",
        description="Set body colour (and optionally transparency) preserving "
                    "other material properties. rgb=[r,g,b] as 0-255 (or 0-1 "
                    "if all <=1). Verified VARIANT write. Use to repair a "
                    "black body left by the old transparency bug.",
        inputSchema={
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "rgb": {"type": "array", "items": {"type": "number"},
                        "description": "[r,g,b] 0-255 (or 0-1)"},
                "transparency": {"type": "number",
                                 "description": "Optional 0.0-1.0 (unchanged if omitted)"}
            },
            "required": ["name", "rgb"]
        }
    ),
    Tool(
        name="body_volume",
        description="Volume, surface area and centre of mass of one body (or "
                    "all bodies if name omitted) via GetMassProperties. "
                    "Instant sanity check that a part is not a sliver and "
                    "that a feature did not unexpectedly change a body.",
        inputSchema={
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Body name (all bodies if omitted)"},
                "unit": {"type": "string"}
            },
            "required": []
        }
    ),
    Tool(
        name="check_clearance",
        description="Clearance / interference between two bodies: minimum "
                    "distance (IMeasure) + intersection volume & bbox (temp "
                    "copies + Operations2 SWBODYINTERSECT). ESSENTIAL for "
                    "print-in-place multibody: SolidWorks allows separate "
                    "bodies to overlap SILENTLY. Set min_clearance (e.g. 0.4 "
                    "nozzle width) to make the tool fail when the gap is too "
                    "small or bodies intersect.",
        inputSchema={
            "type": "object",
            "properties": {
                "body_a": {"type": "string"},
                "body_b": {"type": "string"},
                "min_clearance": {"type": "number",
                                  "description": "Required clearance in user units; below it -> success=false"},
                "unit": {"type": "string"}
            },
            "required": ["body_a", "body_b"]
        }
    ),
]
