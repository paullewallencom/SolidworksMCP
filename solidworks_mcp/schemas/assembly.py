"""
SolidWorks MCP tool schemas: assembly
-------------------------------------
Assembly components, mates and interference.

Split out of server.py, which had grown past 3800 lines with roughly half of
that a single list literal. The schemas are data, not behaviour: keeping them
beside the dispatch code made both harder to find.
"""

from mcp.types import Tool

TOOLS = [
    Tool(
        name="insert_component",
        description="Insert a part or sub-assembly into the active "
                    "assembly at the given assembly-space position. The "
                    "new instance is verified against the component list, "
                    "because AddComponent5 returns an object even when the "
                    "referenced file failed to load.",
        inputSchema={
            "type": "object",
            "properties": {
                "path": {"type": "string",
                         "description": "Absolute path of the .SLDPRT/.SLDASM to insert"},
                "x": {"type": "number", "default": 0},
                "y": {"type": "number", "default": 0},
                "z": {"type": "number", "default": 0},
                "configuration": {"type": "string",
                                  "description": "Existing configuration to reference"},
                "unit": {"type": "string"},
                "fix": {"type": "boolean", "default": False,
                        "description": "Fix the new instance in place instead of leaving it float"}
            },
            "required": ["path"]
        }
    ),
    Tool(
        name="list_components",
        description="List the components of the active assembly with "
                    "instance name, file, configuration, fixed state, "
                    "suppression and visibility.",
        inputSchema={
            "type": "object",
            "properties": {
                "top_level_only": {"type": "boolean", "default": True}
            },
            "required": []
        }
    ),
    Tool(
        name="set_component_fixed",
        description="Fix a component in place or let it float. The "
                    "resulting state is read back from IsFixed instead of "
                    "trusting FixComponent.",
        inputSchema={
            "type": "object",
            "properties": {
                "name": {"type": "string",
                         "description": "Component instance name, e.g. 'Bracket-1'"},
                "fixed": {"type": "boolean", "default": True}
            },
            "required": ["name"]
        }
    ),
    Tool(
        name="add_mate",
        description="Mate two references in the active assembly. The mate "
                    "is verified by reading the mate group back and "
                    "inspecting the document error list, because AddMate5 "
                    "can report success while leaving the mate in error.",
        inputSchema={
            "type": "object",
            "properties": {
                "entity1": {"description": 'Mate reference. Either a raw SelectByID2 name string, or an object: {component, plane|axis|origin|face|edge} for a component reference, {assembly_plane} for an assembly plane, {name, select_type} for a raw name, or {component, ray:{origin,direction,select_type_code,unit}} to pick a face by casting a ray in assembly space.'},
                "entity2": {"description": 'Mate reference. Either a raw SelectByID2 name string, or an object: {component, plane|axis|origin|face|edge} for a component reference, {assembly_plane} for an assembly plane, {name, select_type} for a raw name, or {component, ray:{origin,direction,select_type_code,unit}} to pick a face by casting a ray in assembly space.'},
                "mate_type": {"type": "string",
                              "enum": ["coincident", "concentric",
                                       "perpendicular", "parallel",
                                       "tangent", "distance", "angle",
                                       "lock", "width"]},
                "alignment": {"type": "string", "default": "closest",
                              "enum": ["aligned", "anti_aligned", "closest"]},
                "distance": {"type": "number",
                             "description": "Required for a distance mate (user units)"},
                "angle": {"type": "number",
                          "description": "Required for an angle mate (degrees)"},
                "flip": {"type": "boolean", "default": False},
                "lock_rotation": {"type": "boolean", "default": False},
                "unit": {"type": "string"},
                "name": {"type": "string",
                         "description": "Optional name for the created mate"}
            },
            "required": ["entity1", "entity2", "mate_type"]
        }
    ),
    Tool(
        name="list_mates",
        description="List every mate in the active assembly with type, "
                    "alignment, driving value, suppression, and which "
                    "mates the document reports as being in error.",
        inputSchema={"type": "object", "properties": {}, "required": []}
    ),
    Tool(
        name="delete_mate",
        description="Delete a mate by feature name. The mate list is read "
                    "back, because DeleteSelection2 reports success even "
                    "when the mate survives.",
        inputSchema={
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"]
        }
    ),
    Tool(
        name="check_assembly_interference",
        description="Run the assembly-level interference check over all "
                    "components and report the interfering component "
                    "pairs. success=false when interference exists.",
        inputSchema={
            "type": "object",
            "properties": {
                "coincident_is_interference": {"type": "boolean", "default": False},
                "unit": {"type": "string"}
            },
            "required": []
        }
    ),
    Tool(
        name="delete_component",
        description="Delete a component from the assembly. A component held "
                    "by a mate or a pattern must have that removed first.",
        inputSchema={
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "delete_children": {"type": "boolean", "default": False,
                                    "description": "Also delete features that depend on it"},
                "dry_run": {"type": "boolean", "default": False,
                            "description": "Only list the mates that use the component; delete nothing"}
            },
            "required": ["name"]
        }
    ),
    Tool(
        name="replace_component",
        description="Replace a component with a different part or assembly. "
                    "Verified by reading back which document the component "
                    "references, since the API reports success for a "
                    "replacement it silently rejected.",
        inputSchema={
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Component to replace"},
                "path": {"type": "string", "description": "Replacement .sldprt or .sldasm"},
                "configuration": {"type": "string"},
                "all_instances": {"type": "boolean", "default": False},
                "reattach_mates": {"type": "boolean", "default": True}
            },
            "required": ["name", "path"]
        }
    ),
    Tool(
        name="set_component_suppression",
        description="Suppress, resolve or lighten a component.",
        inputSchema={
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "state": {"type": "string", "default": "resolved",
                          "description": "suppressed, lightweight, resolved, fully_resolved"}
            },
            "required": ["name"]
        }
    ),
    Tool(
        name="pattern_components",
        description="Pattern components linearly or about an axis. Selection "
                    "marks follow the feature patterns: direction or axis 1, "
                    "seed components 4.",
        inputSchema={
            "type": "object",
            "properties": {
                "components": {"type": "array", "items": {"type": "string"},
                               "description": "Seed component names"},
                "pattern_type": {"type": "string", "default": "linear",
                                 "description": "linear or circular"},
                "count": {"type": "integer", "default": 3},
                "spacing": {"type": "number", "default": 50.0,
                            "description": "Distance, or angle in degrees for a circular pattern"},
                "direction_entity": {"type": "string",
                                     "description": "Edge or axis giving the direction"},
                "direction_edge_ray": {"type": "object", "additionalProperties": True,
                                       "description": "Ray picking that edge instead"},
                "reverse": {"type": "boolean", "default": False},
                "count2": {"type": "integer", "default": 1},
                "spacing2": {"type": "number", "default": 50.0},
                "direction2_entity": {"type": "string"},
                "direction2_edge_ray": {"type": "object", "additionalProperties": True},
                "reverse2": {"type": "boolean", "default": False},
                "equal_spacing": {"type": "boolean", "default": True,
                                  "description": "Circular only: spread evenly over the total angle"},
                "feature_name": {"type": "string"},
                "unit": {"type": "string"}
            },
            "required": ["components"]
        }
    ),
    Tool(
        name="explode_assembly",
        description="Build an exploded view automatically. Needs at least two "
                    "components that are mated rather than fixed.",
        inputSchema={
            "type": "object",
            "properties": {
                "configuration": {"type": "string"}
            },
            "required": []
        }
    ),
    Tool(
        name="show_exploded",
        description="Expand or collapse an exploded view.",
        inputSchema={
            "type": "object",
            "properties": {
                "show": {"type": "boolean", "default": True},
                "name": {"type": "string",
                         "description": "Exploded view; the only one if omitted"}
            },
            "required": []
        }
    ),
    Tool(
        name="list_exploded_views",
        description="List the exploded views of a configuration and whether "
                    "the assembly is currently exploded.",
        inputSchema={
            "type": "object",
            "properties": {
                "configuration": {"type": "string"}
            },
            "required": []
        }
    ),
]
