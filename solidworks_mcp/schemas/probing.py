"""
SolidWorks MCP tool schemas: probing
------------------------------------
Ray and section probing of solid geometry.

Split out of server.py, which had grown past 3800 lines with roughly half of
that a single list literal. The schemas are data, not behaviour: keeping them
beside the dispatch code made both harder to find.
"""

from mcp.types import Tool

TOOLS = [
    Tool(
        name="probe_ray",
        description="Cast a ray, return the hit point (x,y,z) + body/entity "
                    "name. The workhorse for reverse-engineering reference "
                    "geometry. Coords/radius in user units (mm default). Hits "
                    "only VISIBLE bodies - show_body the target, hide occluders.",
        inputSchema={
            "type": "object",
            "properties": {
                "origin": {"type": "array", "items": {"type": "number"},
                           "description": "[x,y,z] ray origin"},
                "direction": {"type": "array", "items": {"type": "number"},
                              "description": "[dx,dy,dz] ray direction"},
                "sel_type": {"type": "string", "enum": ["face", "edge", "vertex", "body"],
                             "default": "face"},
                "radius": {"type": "number", "default": 0.01,
                           "description": "Ray radius / tolerance (user units)"},
                "unit": {"type": "string"}
            },
            "required": ["origin", "direction"]
        }
    ),
    Tool(
        name="probe_rays",
        description="Batch ray probing (many rays in one call) - for efficient "
                    "reverse-engineering of edges/thicknesses/radii. Coords in "
                    "user units; hits only VISIBLE bodies.",
        inputSchema={
            "type": "object",
            "properties": {
                "rays": {"type": "array",
                         "description": "List of {'origin':[x,y,z],'direction':[dx,dy,dz]}",
                         "items": {"type": "object"}},
                "sel_type": {"type": "string", "enum": ["face", "edge", "vertex", "body"],
                             "default": "face"},
                "radius": {"type": "number", "default": 0.01},
                "unit": {"type": "string"}
            },
            "required": ["rays"]
        }
    ),
    Tool(
        name="select_face_by_ray",
        description="Select a face by ray with a given Mark, for reference "
                    "end/start-conditions (more reliable than SelectByID2 at "
                    "rounded coordinates). Coords in user units; hits only "
                    "VISIBLE bodies.",
        inputSchema={
            "type": "object",
            "properties": {
                "origin": {"type": "array", "items": {"type": "number"}},
                "direction": {"type": "array", "items": {"type": "number"}},
                "mark": {"type": "integer", "default": 0},
                "append": {"type": "boolean", "default": False},
                "radius": {"type": "number", "default": 0.01},
                "unit": {"type": "string"}
            },
            "required": ["origin", "direction"]
        }
    ),
    Tool(
        name="probe_section",
        description="Section 'radar': cast a fan of rays inside the plane "
                    "axis=value (axis x|y|z) from origin and get the r(theta) "
                    "profile per body in ONE call - replaces dozens of manual "
                    "probe_rays for 'who is where' section analysis. theta=0 "
                    "along first in-plane axis (z->+X, x->+Y, y->+Z). Rays "
                    "hit only VISIBLE bodies (first hit per ray).",
        inputSchema={
            "type": "object",
            "properties": {
                "axis": {"type": "string", "enum": ["x", "y", "z"],
                         "default": "z", "description": "Section plane normal"},
                "value": {"type": "number", "default": 0,
                          "description": "Plane coordinate along axis (user units)"},
                "origin": {"type": "array", "items": {"type": "number"},
                           "description": "Fan centre [x,y,z] (axis component overridden by value). Default [0,0,0]"},
                "n_rays": {"type": "integer", "default": 36},
                "angle_start": {"type": "number", "default": 0},
                "angle_end": {"type": "number", "default": 360},
                "sel_type": {"type": "string", "enum": ["face", "edge", "vertex", "body"],
                             "default": "face"},
                "radius": {"type": "number", "default": 0.01},
                "unit": {"type": "string"}
            },
            "required": []
        }
    ),
]
