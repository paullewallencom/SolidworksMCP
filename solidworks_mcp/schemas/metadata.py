"""
SolidWorks MCP tool schemas: metadata
-------------------------------------
Document metadata: configurations, properties, material, dimensions,
equations, mass properties and rebuild.

Split out of server.py, which had grown past 3800 lines with roughly half of
that a single list literal. The schemas are data, not behaviour: keeping them
beside the dispatch code made both harder to find.
"""

from mcp.types import Tool

TOOLS = [
    # ---- Configurations ----
    Tool(
        name="list_configurations",
        description="List all configurations of the active document and "
                    "indicate which one is active.",
        inputSchema={"type": "object", "properties": {}, "required": []}
    ),
    Tool(
        name="activate_configuration",
        description="Activate a configuration by name in the active document.",
        inputSchema={
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"]
        }
    ),

    # ---- Custom properties ----
    Tool(
        name="list_custom_properties",
        description="List custom properties of the active document. "
                    "Empty configuration = document-level (file) properties.",
        inputSchema={
            "type": "object",
            "properties": {
                "configuration": {"type": "string",
                                  "description": "Configuration name, or empty for document-level properties"}
            },
            "required": []
        }
    ),
    Tool(
        name="set_custom_property",
        description="Set (create or overwrite) a custom property on the "
                    "active document.",
        inputSchema={
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "value": {"type": "string"},
                "configuration": {"type": "string",
                                  "description": "Configuration name, or empty for document-level properties"},
                "type": {"type": "string", "default": "text",
                         "enum": ["text", "number", "double", "date", "yes_no"],
                         "description": "Property type"}
            },
            "required": ["name", "value"]
        }
    ),
    Tool(
        name="delete_custom_property",
        description="Delete a custom property from the active document.",
        inputSchema={
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "configuration": {"type": "string",
                                  "description": "Configuration name, or empty for document-level properties"}
            },
            "required": ["name"]
        }
    ),

    # ---- Material ----
    Tool(
        name="get_material",
        description="Get the material assigned to the active part.",
        inputSchema={
            "type": "object",
            "properties": {
                "configuration": {"type": "string",
                                  "description": "Configuration name, or empty for the active configuration"}
            },
            "required": []
        }
    ),
    Tool(
        name="set_material",
        description="Assign a material to the active part, e.g. "
                    "'1060 Alloy', 'AISI 304', 'ABS', 'Plain Carbon Steel'.",
        inputSchema={
            "type": "object",
            "properties": {
                "material_name": {"type": "string",
                                  "description": "Material name exactly as it appears in the SOLIDWORKS Materials database"},
                "configuration": {"type": "string",
                                  "description": "Configuration name, or empty for the active configuration"},
                "database": {"type": "string", "default": "SOLIDWORKS Materials",
                            "description": "Material database name"}
            },
            "required": ["material_name"]
        }
    ),

    # ---- Dimensions (existing, by name) ----
    Tool(
        name="get_dimension",
        description="Read a dimension value from the active document. Use "
                    "the full name shown in SolidWorks, e.g. 'D1@Sketch1' "
                    "or 'D1@Boss-Extrude1'.",
        inputSchema={
            "type": "object",
            "properties": {
                "dimension_name": {"type": "string"},
                "unit": {"type": "string"}
            },
            "required": ["dimension_name"]
        }
    ),
    Tool(
        name="set_dimension",
        description="Change an existing dimension value in the active "
                    "document and rebuild. Linear values in the given "
                    "unit (default mm), angular values in degrees.",
        inputSchema={
            "type": "object",
            "properties": {
                "dimension_name": {"type": "string"},
                "value": {"type": "number"},
                "is_angle": {"type": "boolean", "default": False},
                "unit": {"type": "string"}
            },
            "required": ["dimension_name", "value"]
        }
    ),

    # ---- Equations / global variables ----
    Tool(
        name="list_equations",
        description="List the equations and global variables of the "
                    "active document.",
        inputSchema={"type": "object", "properties": {}, "required": []}
    ),
    Tool(
        name="add_equation",
        description="Add an equation or global variable to the active "
                    "document. Examples: '\"Width\" = 50mm' (global "
                    "variable) or '\"D1@Sketch1\" = \"Width\" * 2' "
                    "(equation).",
        inputSchema={
            "type": "object",
            "properties": {"equation": {"type": "string"}},
            "required": ["equation"]
        }
    ),
    Tool(
        name="set_equation",
        description="Modify an existing equation by index (see "
                    "list_equations for indices).",
        inputSchema={
            "type": "object",
            "properties": {
                "index": {"type": "integer"},
                "equation": {"type": "string"}
            },
            "required": ["index", "equation"]
        }
    ),
    Tool(
        name="delete_equation",
        description="Delete an equation by index (see list_equations for "
                    "indices).",
        inputSchema={
            "type": "object",
            "properties": {"index": {"type": "integer"}},
            "required": ["index"]
        }
    ),

    # ---- Mass properties (whole document) ----
    Tool(
        name="get_mass_properties",
        description="Mass, volume, surface area and centre of mass of the "
                    "whole active Part or Assembly document (vs. "
                    "body_volume, which is per-body and Part-only).",
        inputSchema={
            "type": "object",
            "properties": {
                "unit": {"type": "string"},
                "include_moments": {"type": "boolean", "default": False,
                                    "description": "Add density and principal moments/axes of inertia (kg*m^2)"},
                "include_hidden": {"type": "boolean", "default": False,
                                   "description": "Count hidden bodies/components"}},
            "required": []
        }
    ),

    # ---- Bounding box ----
    Tool(
        name="get_bounding_box",
        description="Axis-aligned bounding box (min/max/size) of the active "
                    "Part (union of solid body boxes) or Assembly (union of "
                    "component boxes). Read-only. Optionally restrict to "
                    "named components (assembly) or bodies (part).",
        inputSchema={
            "type": "object",
            "properties": {
                "names": {"type": "array", "items": {"type": "string"},
                          "description": "Component names (assembly, e.g. 'Bracket-1') or body names (part); all if omitted"},
                "visible_only": {"type": "boolean", "default": False,
                                 "description": "Part: skip hidden bodies"},
                "unit": {"type": "string"}
            },
            "required": []
        }
    ),

    # ---- Rebuild ----
    Tool(
        name="rebuild_document",
        description="Rebuild the active document (Ctrl+B). Set force=true "
                    "for a full forced rebuild (Ctrl+Q).",
        inputSchema={
            "type": "object",
            "properties": {
                "force": {"type": "boolean", "default": False}
            },
            "required": []
        }
    ),
]
