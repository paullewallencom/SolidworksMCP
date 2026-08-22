"""
SolidWorks MCP tool schemas: solid features
-------------------------------------------
Loft, rib, draft and hole features.

Split out of server.py, which had grown past 3800 lines with roughly half of
that a single list literal. The schemas are data, not behaviour: keeping them
beside the dispatch code made both harder to find.
"""

from mcp.types import Tool

TOOLS = [
    Tool(
        name="create_loft",
        description="Loft between two or more profiles, or cut a loft "
                    "through the model. Profile order is the loft order. "
                    "A loft that produces no geometry is deleted instead "
                    "of being reported as success.",
        inputSchema={
            "type": "object",
            "properties": {
                "profiles": {
                    "type": "array",
                    "description": "Two or more profile sketches: names, or "
                                   "{name, select_type} objects",
                    "items": {}},
                "guide_curves": {"type": "array", "items": {},
                                 "description": "Optional guide curves (sketches or edges)"},
                "centerline": {"description": "Optional centerline sketch"},
                "cut": {"type": "boolean", "default": False,
                        "description": "Remove material instead of adding it"},
                "closed": {"type": "boolean", "default": False},
                "keep_tangency": {"type": "boolean", "default": False},
                "merge": {"type": "boolean", "default": True},
                "thin": {"type": "boolean", "default": False},
                "thin_thickness": {"type": "number", "default": 1.0},
                "guide_curve_influence": {"type": "integer", "default": 0},
                "feature_name": {"type": "string"},
                "auto_verify": {"type": "boolean", "default": True},
                "unit": {"type": "string"}
            },
            "required": ["profiles"]
        }
    ),
    Tool(
        name="create_rib",
        description="Create a rib from an open profile sketch. An empty "
                    "result almost always means the material direction is "
                    "flipped: retry with reverse_material toggled.",
        inputSchema={
            "type": "object",
            "properties": {
                "sketch_name": {"type": "string",
                                "description": "Rib sketch; last sketch if omitted"},
                "thickness": {"type": "number", "default": 2.0},
                "both_sides": {"type": "boolean", "default": False},
                "reverse_thickness": {"type": "boolean", "default": False},
                "reverse_material": {"type": "boolean", "default": False},
                "draft_angle": {"type": "number", "default": 0.0,
                                "description": "Draft angle in degrees"},
                "draft_outward": {"type": "boolean", "default": False},
                "normal_to_sketch": {"type": "boolean", "default": True},
                "draft_from_wall": {"type": "boolean", "default": False},
                "feature_name": {"type": "string"},
                "auto_verify": {"type": "boolean", "default": True},
                "unit": {"type": "string"}
            },
            "required": []
        }
    ),
    Tool(
        name="apply_draft",
        description="Apply a neutral-plane draft to selected faces. The "
                    "neutral plane and the faces to draft are separate "
                    "selections: give one neutral reference and one or "
                    "more faces.",
        inputSchema={
            "type": "object",
            "properties": {
                "angle": {"type": "number", "default": 3.0,
                          "description": "Draft angle in degrees"},
                "neutral_plane": {"type": "string",
                                  "description": "Name of the neutral plane or face"},
                "neutral_plane_ray": {"type": "object",
                                      "additionalProperties": True,
                                      "description": 'Ray as {"origin": [x, y, z], "direction": [x, y, z], "radius": r} in user units; the hit point is also the placement point.'},
                "face_names": {"type": "array", "items": {"type": "string"}},
                "face_rays": {"type": "array", "items": {"type": "object",
                                                         "additionalProperties": True}},
                "reverse": {"type": "boolean", "default": False},
                "edge_draft": {"type": "boolean", "default": False},
                "feature_name": {"type": "string"},
                "auto_verify": {"type": "boolean", "default": True},
                "unit": {"type": "string"}
            },
            "required": []
        }
    ),
    Tool(
        name="simple_hole",
        description="Cut a plain cylindrical hole into a face. A face_ray "
                    "both picks the face and positions the hole: the ray "
                    "hit point becomes the hole centre. Prefer this over "
                    "hole_wizard unless a fastener standard is needed.",
        inputSchema={
            "type": "object",
            "properties": {
                "diameter": {"type": "number"},
                "depth": {"type": "number",
                          "description": "Blind depth; ignored when through_all"},
                "through_all": {"type": "boolean", "default": False},
                "face_name": {"type": "string"},
                "face_ray": {"type": "object", "additionalProperties": True,
                             "description": 'Ray as {"origin": [x, y, z], "direction": [x, y, z], "radius": r} in user units; the hit point is also the placement point.'},
                "reverse": {"type": "boolean", "default": False},
                "feature_name": {"type": "string"},
                "auto_verify": {"type": "boolean", "default": True},
                "unit": {"type": "string"}
            },
            "required": ["diameter"]
        }
    ),
    Tool(
        name="hole_wizard",
        description="Create a Hole Wizard feature driven by a fastener "
                    "standard. The standard/fastener/size indices come "
                    "from the installed hole tables and differ between "
                    "SolidWorks versions, so they are passed through as "
                    "raw swWzd* enum values. A wrong combination yields a "
                    "feature with no geometry, which is then deleted.",
        inputSchema={
            "type": "object",
            "properties": {
                "hole_type": {"type": "integer",
                              "description": "swWzdGeneralHoleTypes_e value"},
                "size": {"type": "string",
                         "description": "Size designation from the hole table, e.g. 'M6'"},
                "end_type": {"type": "integer", "default": 0,
                             "description": "swEndConditions_e for the hole depth"},
                "standard_index": {"type": "integer", "default": 0},
                "fastener_type_index": {"type": "integer", "default": 0},
                "diameter": {"type": "number"},
                "depth": {"type": "number"},
                "face_name": {"type": "string"},
                "face_ray": {"type": "object", "additionalProperties": True,
                             "description": 'Ray as {"origin": [x, y, z], "direction": [x, y, z], "radius": r} in user units; the hit point is also the placement point.'},
                "sketch_name": {"type": "string",
                                "description": "Existing sketch whose points position the holes"},
                "thread_class": {"type": "string"},
                "reverse": {"type": "boolean", "default": False},
                "feature_name": {"type": "string"},
                "auto_verify": {"type": "boolean", "default": True},
                "unit": {"type": "string"}
            },
            "required": ["hole_type", "size"]
        }
    ),
]
