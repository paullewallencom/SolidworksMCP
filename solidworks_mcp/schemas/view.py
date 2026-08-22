"""
SolidWorks MCP tool schemas: view
---------------------------------
Camera orientation, zoom and screenshots.

Split out of server.py, which had grown past 3800 lines with roughly half of
that a single list literal. The schemas are data, not behaviour: keeping them
beside the dispatch code made both harder to find.
"""

from mcp.types import Tool

TOOLS = [
    Tool(
        name="take_screenshot",
        description="Save a screenshot of the active document. Optional "
                    "camera orientation (named or custom view_direction), "
                    "zoom-to-fit or framing on bodies/bbox (zoom_to_bodies/"
                    "zoom_bbox). Detects black, solid-fill, and background-"
                    "gradient-only frames from central model-edge content; "
                    "a blank SaveAs3 export is replaced by a DPI-correct "
                    "on-screen viewport capture. If frame_unreadable=true, "
                    "do NOT use the frame as visual verification.",
        inputSchema={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Output image path (.jpg/.png)"},
                "orientation": {"type": "string",
                                "description": "isometric, front, back, left, right, top, bottom, trimetric, dimetric"},
                "view_direction": {"type": "array", "items": {"type": "number"},
                                   "description": "Custom look direction [dx,dy,dz]"},
                "up_direction": {"type": "array", "items": {"type": "number"}},
                "zoom_to_fit": {"type": "boolean", "default": True,
                                "description": "Fit part to window before capture (default on)"},
                "zoom_to_bodies": {"type": "array", "items": {"type": "string"},
                                   "description": "Frame the view on these bodies (overrides zoom_to_fit)"},
                "zoom_bbox": {"type": "object",
                              "description": "Frame on {'min':[x,y,z],'max':[x,y,z]} in user units (overrides zoom_to_fit)"},
                "width": {"type": "integer"},
                "height": {"type": "integer"},
                "compress": {"type": "boolean", "default": True},
                "full_window": {"type": "boolean", "default": False,
                                "description": "Capture the WHOLE SolidWorks window (ribbon, tree, status bar) for debugging, not just the model. Overlapping windows will appear."},
                "unit": {"type": "string"}
            },
            "required": ["path"]
        }
    ),
    Tool(
        name="section_screenshot",
        description="Section-view screenshot in ONE call: enables Section "
                    "View on a plane (Front/Top/Right or any plane feature "
                    "name) with offset/flip, frames (zoom_to_bodies/zoom_bbox/"
                    "fit), captures, then switches the section OFF. The "
                    "cheapest 'X-ray' for inspecting internals (hinges in "
                    "pockets etc.) - transparency overlays are unreadable "
                    "for nested parts. Includes unreadable-frame detection "
                    "and verifies section cleanup with active-view data.",
        inputSchema={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Output image path (.jpg/.png)"},
                "plane": {"type": "string", "default": "Front",
                          "description": "Front | Top | Right or exact plane feature name"},
                "offset": {"type": "number", "default": 0,
                           "description": "Section plane offset (user units)"},
                "flip": {"type": "boolean", "default": False,
                         "description": "Flip which side is cut away"},
                "orientation": {"type": "string",
                                "description": "Optional named view before capture"},
                "view_direction": {"type": "array", "items": {"type": "number"}},
                "up_direction": {"type": "array", "items": {"type": "number"}},
                "zoom_to_bodies": {"type": "array", "items": {"type": "string"}},
                "zoom_bbox": {"type": "object"},
                "zoom_to_fit": {"type": "boolean", "default": True},
                "keep_section": {"type": "boolean", "default": False,
                                 "description": "Leave the section view ON after capture"},
                "width": {"type": "integer"},
                "height": {"type": "integer"},
                "compress": {"type": "boolean", "default": True},
                "unit": {"type": "string"}
            },
            "required": ["path"]
        }
    ),
    Tool(
        name="zoom_to",
        description="Frame the view on bodies / a feature / an explicit bbox "
                    "(union bbox + margin -> ViewZoomTo2). Use instead of "
                    "guessing ViewZoomTo2 coordinates (which produced "
                    "unreadable close-ups).",
        inputSchema={
            "type": "object",
            "properties": {
                "bodies": {"type": "array", "items": {"type": "string"},
                           "description": "Body names to frame"},
                "feature": {"type": "string", "description": "Feature name to frame"},
                "bbox": {"type": "object",
                         "description": "{'min':[x,y,z],'max':[x,y,z]} in user units"},
                "margin": {"type": "number", "default": 0.15,
                           "description": "Margin fraction of the largest span"},
                "unit": {"type": "string"}
            },
            "required": []
        }
    ),
    Tool(
        name="normal_to_sketch",
        description="Reliably orient the active sketch face-on without "
                    "Ctrl+8's already-aligned side toggle. Reads the current "
                    "view, chooses the nearest side/up, tries native Normal "
                    "To, falls back to Orientation3, and verifies angular "
                    "read-back. By default always invokes Fit on the active "
                    "geometry and verifies its pixel occupancy/centering.",
        inputSchema={
            "type": "object",
            "properties": {
                "zoom_to_fit": {"type": "boolean", "default": True},
                "angular_tolerance_deg": {
                    "type": "number", "default": 0.1,
                    "minimum": 0.001, "maximum": 5.0},
                "prefer_native": {"type": "boolean", "default": True}
            },
            "required": []
        }
    ),
    Tool(
        name="set_view_orientation",
        description="Set the camera orientation (named view or custom "
                    "view_direction/up_direction) and optionally zoom to fit.",
        inputSchema={
            "type": "object",
            "properties": {
                "orientation": {"type": "string", "default": "isometric"},
                "view_direction": {"type": "array", "items": {"type": "number"}},
                "up_direction": {"type": "array", "items": {"type": "number"}},
                "zoom_to_fit": {"type": "boolean", "default": True}
            },
            "required": []
        }
    ),
]
