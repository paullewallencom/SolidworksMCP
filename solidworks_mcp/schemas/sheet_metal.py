"""
SolidWorks MCP tool schemas: sheet metal
-----------------------------------------
Sheet metal bodies, flanges, flat pattern and flat pattern export.

The flat pattern DXF is the deliverable a laser or turret consumes, so these
tools exist mainly to make export_flat_pattern reachable: everything before
it is what a part needs in order to have a flat pattern at all.
"""

from mcp.types import Tool

_RAY = {
    "type": "object",
    "description": "Ray pick: the first entity of the right type that the "
                   "ray hits",
    "properties": {
        "origin": {"type": "array", "items": {"type": "number"},
                   "minItems": 3, "maxItems": 3,
                   "description": "Ray start point [x, y, z] in user units"},
        "direction": {"type": "array", "items": {"type": "number"},
                      "minItems": 3, "maxItems": 3,
                      "description": "Ray direction [x, y, z]"},
        "radius": {"type": "number", "default": 0.01,
                   "description": "Pick tolerance in user units"},
    },
    "required": ["origin", "direction"],
}

_ENTITY = {
    "oneOf": [
        {"type": "string", "description": "Entity name, e.g. 'Edge1'"},
        {"type": "object",
         "properties": {
             "name": {"type": "string"},
             "select_type": {"type": "string",
                             "description": "EDGE or FACE"},
             "ray": _RAY,
         }},
    ],
}

_RELIEF = {"type": "string", "default": "rectangular",
           "description": "rectangular, tear, obround, none or tear_bend"}

TOOLS = [
    Tool(
        name="create_base_flange",
        description="Thicken a sketch into a sheet metal body (base flange / "
                    "tab). A closed profile becomes a flat tab; an open "
                    "profile is swept along depth, so an L or U shaped "
                    "sketch becomes a bent part in one step. This is how a "
                    "sheet metal part starts from nothing.",
        inputSchema={
            "type": "object",
            "properties": {
                "thickness": {"type": "number",
                              "description": "Material thickness in user units"},
                "bend_radius": {"type": "number", "default": 1.0,
                                "description": "Inside bend radius"},
                "depth": {"type": "number", "default": 0.0,
                          "description": "Flange width for an open profile; "
                                         "ignored for a closed one"},
                "sketch": {"type": "string",
                           "description": "Profile sketch; the last sketch in "
                                          "the tree when omitted"},
                "direction": {"type": "string", "default": "side1",
                              "description": "Side of the sketch to thicken: "
                                             "side1, side2 or both"},
                "reverse_direction": {"type": "boolean", "default": False},
                "relief_type": _RELIEF,
                "relief_ratio": {"type": "number", "default": 0.5,
                                 "description": "Auto relief size as a ratio "
                                                "of thickness"},
                "merge": {"type": "boolean", "default": True},
                "feature_name": {"type": "string"},
                "auto_verify": {"type": "boolean", "default": True},
                "unit": {"type": "string"},
            },
            "required": ["thickness"],
        },
    ),
    Tool(
        name="convert_to_sheet_metal",
        description="Convert an existing solid into a sheet metal body. This "
                    "is the route for imported geometry: a STEP of a bent "
                    "bracket carries no bend information, and nothing "
                    "downstream - flat pattern, DXF, cost - works until it "
                    "is converted. SolidWorks finds the bends itself unless "
                    "bend_edges is given.",
        inputSchema={
            "type": "object",
            "properties": {
                "thickness": {"type": "number",
                              "description": "Wall thickness in user units"},
                "fixed_face": {**_ENTITY,
                               "description": "Face that stays put when the "
                                              "part is flattened"},
                "bend_radius": {"type": "number", "default": 1.0},
                "gap": {"type": "number", "default": 0.5,
                        "description": "Rip gap between separated walls"},
                "bend_edges": {"type": "array", "items": _ENTITY,
                               "description": "Edges to bend; SolidWorks "
                                              "finds them when omitted"},
                "relief_type": _RELIEF,
                "relief_ratio": {"type": "number", "default": 0.5},
                "overlap": {"type": "string", "default": "open_butt",
                            "description": "Corner treatment: open_butt, "
                                           "overlap or underlap"},
                "overlap_ratio": {"type": "number", "default": 0.5},
                "reverse_thickness": {"type": "boolean", "default": False},
                "keep_body": {"type": "boolean", "default": False,
                              "description": "Keep the original solid too"},
                "feature_name": {"type": "string"},
                "auto_verify": {"type": "boolean", "default": True},
                "unit": {"type": "string"},
            },
            "required": ["thickness", "fixed_face"],
        },
    ),
    Tool(
        name="create_edge_flange",
        description="Bend a flange off one or more edges of a sheet metal "
                    "body. The profile is left to SolidWorks, so the flange "
                    "is defined by length and angle rather than by a sketch. "
                    "Several edges in one call become one feature.",
        inputSchema={
            "type": "object",
            "properties": {
                "edges": {"type": "array", "items": _ENTITY,
                          "description": "Edges to flange"},
                "length": {"type": "number", "default": 10.0,
                           "description": "Flange length in user units"},
                "angle": {"type": "number", "default": 90.0,
                          "description": "Bend angle in degrees"},
                "position": {"type": "string", "default": "material_inside",
                             "description": "material_inside, "
                                            "material_outside, bend_outside, "
                                            "bend_center_line, bend_sharp or "
                                            "bend_tangent"},
                "bend_radius": {"type": "number",
                                "description": "Inside bend radius; the part "
                                               "default when omitted"},
                "length_from": {"type": "string",
                                "default": "outer_virtual_sharp",
                                "description": "outer_virtual_sharp, "
                                               "inner_virtual_sharp or "
                                               "bend_tangent_arc"},
                "flip": {"type": "boolean", "default": False},
                "offset": {"type": "number", "default": 0.0},
                "trim_side_bends": {"type": "boolean", "default": True},
                "relief_type": _RELIEF,
                "relief_ratio": {"type": "number", "default": 0.5},
                "feature_name": {"type": "string"},
                "auto_verify": {"type": "boolean", "default": True},
                "unit": {"type": "string"},
            },
            "required": ["edges"],
        },
    ),
    Tool(
        name="set_flat_pattern",
        description="Flatten or fold the sheet metal part. The flat pattern "
                    "is a suppressed feature at the end of the tree, so "
                    "flattening unsuppresses it; nothing about the folded "
                    "model is lost either way.",
        inputSchema={
            "type": "object",
            "properties": {
                "flatten": {"type": "boolean", "default": True,
                            "description": "True flattens, False folds back up"},
            },
        },
    ),
    Tool(
        name="export_flat_pattern",
        description="Export the flat pattern to DXF or DWG - the file a "
                    "laser or turret consumes. Works from the folded model; "
                    "the part does not have to be flattened first.",
        inputSchema={
            "type": "object",
            "properties": {
                "filepath": {"type": "string",
                             "description": "Output path; the extension "
                                            "selects DXF or DWG"},
                "remove_bends": {"type": "boolean", "default": False,
                                 "description": "Export the outline only, "
                                                "without bend lines"},
                "overwrite": {"type": "boolean", "default": True},
            },
            "required": ["filepath"],
        },
    ),
    Tool(
        name="get_sheet_metal_info",
        description="Report the sheet metal parameters of the part: "
                    "thickness, bend radius, K-factor, whether it is "
                    "currently flattened, and the flat pattern extents - the "
                    "numbers a quote or a nesting run needs.",
        inputSchema={
            "type": "object",
            "properties": {
                "unit": {"type": "string"},
            },
        },
    ),
]
