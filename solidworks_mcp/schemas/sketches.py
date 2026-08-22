"""
SolidWorks MCP tool schemas: sketches
-------------------------------------
Sketch creation, 2D geometry and sketch management.

Split out of server.py, which had grown past 3800 lines with roughly half of
that a single list literal. The schemas are data, not behaviour: keeping them
beside the dispatch code made both harder to find.
"""

from mcp.types import Tool

TOOLS = [
    # ---- Sketch ----
    Tool(
        name="create_sketch",
        description="Create a new sketch on a standard plane (Front/Top/Right) "
                    "with geometrically verified Normal To and Fit to Screen.",
        inputSchema={
            "type": "object",
            "properties": {
                "plane": {"type": "string", "enum": ["Front", "Top", "Right"],
                          "default": "Front", "description": "Plane to sketch on"}
            },
            "required": []
        }
    ),
    Tool(
        name="create_sketch_on_face",
        description="Create a sketch on an existing body face, picked by a 3D "
                    "point that must lie ON that face (user units, mm default). "
                    "Applies verified Normal To and Fit to Screen.",
        inputSchema={
            "type": "object",
            "properties": {
                "x": {"type": "number", "default": 0},
                "y": {"type": "number", "default": 0},
                "z": {"type": "number", "default": 0},
                "unit": {"type": "string", "description": "Unit (mm, inch, m)"}
            },
            "required": []
        }
    ),
    Tool(
        name="draw_line",
        description="Draw a line in the ACTIVE sketch (sketch-local 2D coords, "
                    "user units). For reference-accurate outlines in model "
                    "coordinates use sketch_contour. Normal To and pixel-"
                    "verified Fit to Screen are enforced before/after mutation.",
        inputSchema={
            "type": "object",
            "properties": {
                "x1": {"type": "number", "default": 0},
                "y1": {"type": "number", "default": 0},
                "x2": {"type": "number", "default": 100},
                "y2": {"type": "number", "default": 0},
                "unit": {"type": "string"}
            },
            "required": []
        }
    ),
    Tool(
        name="draw_circle",
        description="Draw a circle in the active sketch (sketch-local 2D "
                    "coords, user units) with verified Normal To / Fit.",
        inputSchema={
            "type": "object",
            "properties": {
                "x": {"type": "number", "default": 0},
                "y": {"type": "number", "default": 0},
                "radius": {"type": "number", "default": 25},
                "unit": {"type": "string"}
            },
            "required": []
        }
    ),
    Tool(
        name="draw_rectangle",
        description="Draw a rectangle in the active sketch (sketch-local 2D "
                    "coords, user units) with verified Normal To / Fit.",
        inputSchema={
            "type": "object",
            "properties": {
                "x1": {"type": "number", "default": -50},
                "y1": {"type": "number", "default": -25},
                "x2": {"type": "number", "default": 50},
                "y2": {"type": "number", "default": 25},
                "unit": {"type": "string"}
            },
            "required": []
        }
    ),
    Tool(
        name="draw_arc",
        description="Draw an arc by center and angles in the active sketch "
                    "(sketch-local 2D coords) with verified Normal To / Fit.",
        inputSchema={
            "type": "object",
            "properties": {
                "cx": {"type": "number", "default": 0},
                "cy": {"type": "number", "default": 0},
                "radius": {"type": "number", "default": 25},
                "start_angle": {"type": "number", "default": 0},
                "end_angle": {"type": "number", "default": 90},
                "unit": {"type": "string"}
            },
            "required": []
        }
    ),
    Tool(
        name="draw_polygon",
        description="Draw a regular polygon in the active sketch (sketch-local "
                    "2D coords) with verified Normal To / Fit.",
        inputSchema={
            "type": "object",
            "properties": {
                "cx": {"type": "number", "default": 0},
                "cy": {"type": "number", "default": 0},
                "radius": {"type": "number", "default": 25},
                "sides": {"type": "integer", "default": 6},
                "unit": {"type": "string"}
            },
            "required": []
        }
    ),
    Tool(
        name="sketch_contour",
        description="Draw a CLOSED contour from exact MODEL coordinates (user "
                    "units, mm default), transformed into the sketch CS via "
                    "ModelToSketchTransform; AddToDB avoids inference snapping. "
                    "Segment types: line, arc, centerline (revolve axis). "
                    "Provide 'plane' or 'face_ray' to auto-create the sketch, "
                    "or draw into the active one. Enforces geometrically "
                    "verified Normal To and pixel-verified Fit to Screen. "
                    "VALIDATES closure: returns closed_contours, "
                    "open_endpoints, contour_bbox; errors immediately on an "
                    "open or self-intersecting contour (wrong arc direction "
                    "+-1) instead of failing later at the extrude. Pass "
                    "close=false when intentionally drawing a partial chain.",
        inputSchema={
            "type": "object",
            "properties": {
                "plane": {"type": "string", "enum": ["Front", "Top", "Right"],
                          "description": "Plane to create sketch on (if no active sketch)"},
                "face_ray": {"type": "object",
                             "description": "{'origin':[x,y,z],'direction':[dx,dy,dz]} to sketch on a face",
                             "properties": {
                                 "origin": {"type": "array", "items": {"type": "number"}},
                                 "direction": {"type": "array", "items": {"type": "number"}}}},
                "segments": {"type": "array",
                             "description": "Segments in MODEL coords. line: {type,start[x,y,z],end}. arc: {type,center,start,end,direction}. centerline: {type,start,end} (construction/revolve axis)",
                             "items": {"type": "object"}},
                "add_to_db": {"type": "boolean", "default": True},
                "close": {"type": "boolean", "default": True,
                          "description": "Expect a closed contour and error if it is not (false = partial chain, skip strict check)"},
                "unit": {"type": "string"}
            },
            "required": ["segments"]
        }
    ),

    # ---- Sketch management ----
    Tool(
        name="close_sketch",
        description="Close/exit the active sketch.",
        inputSchema={"type": "object", "properties": {}, "required": []}
    ),
    Tool(
        name="get_sketch_status",
        description="Diagnostic: active sketch state, sketch count, sketch names.",
        inputSchema={"type": "object", "properties": {}, "required": []}
    ),
]
