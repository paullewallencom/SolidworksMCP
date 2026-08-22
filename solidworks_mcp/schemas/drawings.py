"""
SolidWorks MCP tool schemas: drawings
-------------------------------------
Drawing sheets, views, annotations and bills of materials.

Split out of server.py, which had grown past 3800 lines with roughly half of
that a single list literal. The schemas are data, not behaviour: keeping them
beside the dispatch code made both harder to find.
"""

from mcp.types import Tool

TOOLS = [
    Tool(
        name="create_new_drawing",
        description="Create a new drawing document from the configured "
                    "drawing template and set up its first sheet. Export "
                    "the finished drawing to PDF/DXF/DWG with export_file.",
        inputSchema={
            "type": "object",
            "properties": {
                "paper_size": {"type": "string", "default": "a3",
                               "description": "a4, a3, a2, a1, a0, a, b, c, d, e, or custom"},
                "width": {"type": "number",
                          "description": "Sheet width, required for a custom paper size"},
                "height": {"type": "number",
                           "description": "Sheet height, required for a custom paper size"},
                "scale_numerator": {"type": "number", "default": 1.0},
                "scale_denominator": {"type": "number", "default": 1.0},
                "first_angle": {"type": "boolean", "default": False,
                                "description": "First-angle projection instead of third-angle"},
                "sheet_format": {"type": "string",
                                 "description": "Path to a .slddrt sheet format"},
                "unit": {"type": "string"}
            },
            "required": []
        }
    ),
    Tool(
        name="add_sheet",
        description="Add a sheet to the active drawing.",
        inputSchema={
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "paper_size": {"type": "string", "default": "a3"},
                "width": {"type": "number"},
                "height": {"type": "number"},
                "scale_numerator": {"type": "number", "default": 1.0},
                "scale_denominator": {"type": "number", "default": 1.0},
                "first_angle": {"type": "boolean", "default": False},
                "sheet_format": {"type": "string"},
                "unit": {"type": "string"}
            },
            "required": []
        }
    ),
    Tool(
        name="list_sheets",
        description="List the sheets of the active drawing and which one "
                    "is active.",
        inputSchema={"type": "object", "properties": {}, "required": []}
    ),
    Tool(
        name="activate_sheet",
        description="Activate a drawing sheet by name. Every view "
                    "operation acts on the active sheet.",
        inputSchema={
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"]
        }
    ),
    Tool(
        name="insert_drawing_view",
        description="Place one model view on the current sheet. The "
                    "referenced model is opened automatically when "
                    "model_path is given; without it, the model already "
                    "referenced by the drawing is used.",
        inputSchema={
            "type": "object",
            "properties": {
                "view_name": {"type": "string", "default": "*Front",
                              "description": "*Front, *Top, *Right, *Left, *Back, "
                                             "*Bottom, *Isometric, *Dimetric, "
                                             "*Trimetric, *Current, or a named view"},
                "x": {"type": "number", "default": 100.0,
                      "description": "Sheet position in user units"},
                "y": {"type": "number", "default": 150.0},
                "model_path": {"type": "string",
                               "description": "Path to the .sldprt/.sldasm to document"},
                "scale_numerator": {"type": "number"},
                "scale_denominator": {"type": "number"},
                "name": {"type": "string", "description": "Name for the created view"},
                "unit": {"type": "string"}
            },
            "required": []
        }
    ),
    Tool(
        name="insert_standard_views",
        description="Place the standard three-view layout of a model on "
                    "the current sheet.",
        inputSchema={
            "type": "object",
            "properties": {
                "model_path": {"type": "string"},
                "first_angle": {"type": "boolean", "default": False}
            },
            "required": []
        }
    ),
    Tool(
        name="insert_section_view",
        description="Cut a section view through an existing view. The "
                    "section line is drawn on the sheet from line_start to "
                    "line_end and must cross the parent view.",
        inputSchema={
            "type": "object",
            "properties": {
                "parent_view": {"type": "string"},
                "line_start": {"type": "array", "items": {"type": "number"},
                               "description": "[x, y] on the sheet, user units"},
                "line_end": {"type": "array", "items": {"type": "number"},
                             "description": "[x, y] on the sheet, user units"},
                "x": {"type": "number", "description": "Placement of the section view"},
                "y": {"type": "number"},
                "label": {"type": "string", "description": "Section label, e.g. 'A'"},
                "section_depth": {"type": "number", "default": 0.0,
                                  "description": "Partial-section depth; 0 cuts through"},
                "unit": {"type": "string"}
            },
            "required": ["parent_view", "line_start", "line_end", "x", "y"]
        }
    ),
    Tool(
        name="insert_detail_view",
        description="Create a detail view of a circular region of an "
                    "existing view. The detail circle must lie on the "
                    "parent view.",
        inputSchema={
            "type": "object",
            "properties": {
                "parent_view": {"type": "string"},
                "center": {"type": "array", "items": {"type": "number"},
                           "description": "Circle centre [x, y] on the sheet"},
                "radius": {"type": "number"},
                "x": {"type": "number", "description": "Placement of the detail view"},
                "y": {"type": "number"},
                "label": {"type": "string"},
                "style": {"type": "string", "default": "circle",
                          "description": "circle, profile, jagged_outline, "
                                         "with_leader, no_leader, connected"},
                "scale_numerator": {"type": "number", "default": 2.0},
                "scale_denominator": {"type": "number", "default": 1.0},
                "full_outline": {"type": "boolean", "default": False},
                "unit": {"type": "string"}
            },
            "required": ["parent_view", "center", "radius", "x", "y"]
        }
    ),
    Tool(
        name="list_drawing_views",
        description="List drawing views with position, scale and the "
                    "model each one references.",
        inputSchema={
            "type": "object",
            "properties": {
                "current_sheet_only": {"type": "boolean", "default": True}
            },
            "required": []
        }
    ),
    Tool(
        name="set_view_scale",
        description="Set the scale of one drawing view, detaching it from "
                    "the sheet scale.",
        inputSchema={
            "type": "object",
            "properties": {
                "view_name": {"type": "string"},
                "numerator": {"type": "number", "default": 1.0},
                "denominator": {"type": "number", "default": 1.0}
            },
            "required": ["view_name"]
        }
    ),
    Tool(
        name="insert_model_annotations",
        description="Import model dimensions and annotations into the "
                    "drawing views. The default imports dimensions marked "
                    "for drawing, which is what most models carry; if "
                    "nothing is inserted, retry with "
                    "types=['dimensions'].",
        inputSchema={
            "type": "object",
            "properties": {
                "types": {"type": "array", "items": {"type": "string"},
                          "description": "dimensions_marked_for_drawing, dimensions, "
                                         "dimensions_not_marked_for_drawing, notes, "
                                         "cosmetic_threads, datums, geometric_tolerances, "
                                         "surface_finish, axes, origins, planes, "
                                         "hole_callouts, hole_wizard_profile_dimensions, "
                                         "hole_wizard_location_dimensions, welds, "
                                         "toleranced_dimensions, center_of_mass"},
                "all_views": {"type": "boolean", "default": True},
                "duplicate_dimensions": {"type": "boolean", "default": False},
                "hidden_feature_dimensions": {"type": "boolean", "default": False},
                "use_sketch_placement": {"type": "boolean", "default": True}
            },
            "required": []
        }
    ),
    Tool(
        name="insert_bom_table",
        description="Insert a bill of materials anchored to a drawing "
                    "view of an assembly.",
        inputSchema={
            "type": "object",
            "properties": {
                "view_name": {"type": "string",
                              "description": "Anchor view; first view on the sheet if omitted"},
                "bom_type": {"type": "string", "default": "top_level_only",
                             "description": "parts_only, top_level_only, indented, flattened"},
                "x": {"type": "number", "default": 300.0},
                "y": {"type": "number", "default": 200.0},
                "configuration": {"type": "string"},
                "template": {"type": "string",
                             "description": "Path to a .sldbomtbt template"},
                "detailed_cut_list": {"type": "boolean", "default": False},
                "unit": {"type": "string"}
            },
            "required": []
        }
    ),
    Tool(
        name="add_drawing_dimension",
        description="Add a dimension to a drawing view by pointing at the "
                    "geometry with sheet coordinates. Use this when "
                    "insert_model_annotations imports nothing, which is the "
                    "usual case for a model whose dimensions were never "
                    "marked for drawing.",
        inputSchema={
            "type": "object",
            "properties": {
                "entities": {
                    "type": "array",
                    "description": "Geometry to dimension: [{\"point\": [x, y], "
                                   "\"select_type\": \"EDGE\"}]. Sheet "
                                   "coordinates in user units. One entity "
                                   "dimensions itself, two the distance "
                                   "between them.",
                    "items": {"type": "object", "additionalProperties": True}},
                "x": {"type": "number", "description": "Dimension placement on the sheet"},
                "y": {"type": "number"},
                "dimension_type": {"type": "string", "default": "smart",
                                   "description": "smart, horizontal, vertical, radial, diameter"},
                "view_name": {"type": "string"},
                "unit": {"type": "string"}
            },
            "required": ["entities", "x", "y"]
        }
    ),
    Tool(
        name="insert_drawing_note",
        description="Place a text note on the sheet, optionally with a leader "
                    "attached to drawing geometry.",
        inputSchema={
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "x": {"type": "number", "description": "Note position on the sheet"},
                "y": {"type": "number"},
                "leader_point": {"type": "array", "items": {"type": "number"},
                                 "description": "[x, y] the leader attaches to"},
                "leader_select_type": {"type": "string", "default": "EDGE"},
                "view_name": {"type": "string"},
                "unit": {"type": "string"}
            },
            "required": ["text", "x", "y"]
        }
    ),
    Tool(
        name="insert_balloons",
        description="Balloon every component in a drawing view of an "
                    "assembly. Pair with insert_bom_table so the balloon "
                    "numbers match the BOM.",
        inputSchema={
            "type": "object",
            "properties": {
                "view_name": {"type": "string",
                              "description": "View to balloon; first view on the sheet if omitted"},
                "layout": {"type": "string", "default": "square",
                           "description": "square, circle, top, bottom, left, right"},
                "style": {"type": "string", "default": "circular",
                          "description": "circular, triangle, hexagon, box, diamond, "
                                         "pentagon, split_circle, underline, square, "
                                         "inspection, none"},
                "size": {"type": "string", "default": "2_chars",
                         "description": "tightest, 1_char .. 5_chars, user_defined"},
                "upper_text_content": {"type": "string", "default": "item_number",
                                       "description": "item_number, quantity, custom, "
                                                      "file_name, part_number, "
                                                      "component_reference"},
                "upper_text": {"type": "string",
                               "description": "Text used when the content is 'custom'"},
                "lower_text_content": {"type": "string"},
                "lower_text": {"type": "string"},
                "ignore_multiple": {"type": "boolean", "default": False,
                                    "description": "Balloon only one instance of a repeated component"}
            },
            "required": []
        }
    ),
    Tool(
        name="insert_center_marks",
        description="Put center marks on circular edges picked by sheet "
                    "coordinate.",
        inputSchema={
            "type": "object",
            "properties": {
                "points": {"type": "array",
                           "items": {"type": "array", "items": {"type": "number"}},
                           "description": "[[x, y], ...] landing on the circular edges"},
                "view_name": {"type": "string"},
                "style": {"type": "string", "default": "single",
                          "description": "single, linear_group, circular_group"},
                "propagate": {"type": "boolean", "default": True,
                              "description": "Also mark the other circles of the same pattern"},
                "unit": {"type": "string"}
            },
            "required": ["points"]
        }
    ),
    Tool(
        name="list_drawing_annotations",
        description="List the annotations of the drawing, grouped by view, "
                    "with type, position and text or dimension value.",
        inputSchema={
            "type": "object",
            "properties": {
                "view_name": {"type": "string"},
                "annotation_type": {"type": "string",
                                    "description": "note, display_dimension, center_mark, "
                                                   "datum_tag, surface_finish, gtol"}
            },
            "required": []
        }
    ),
]
