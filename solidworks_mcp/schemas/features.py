"""
SolidWorks MCP tool schemas: features
-------------------------------------
Feature modelling: extrude, cut, revolve, sweep, patterns.

Split out of server.py, which had grown past 3800 lines with roughly half of
that a single list literal. The schemas are data, not behaviour: keeping them
beside the dispatch code made both harder to find.
"""

from mcp.types import Tool

TOOLS = [
    Tool(
        name="extrude_sketch",
        description="DEPRECATED - use advanced_extrude. Legacy Boss-Extrude "
                    "(Blind/MidPlane only), NO Freeze Bar guard and NO result "
                    "verification (can silently leave a dead/frozen feature). "
                    "Depth in user units (mm default).",
        inputSchema={
            "type": "object",
            "properties": {
                "depth": {"type": "number", "default": 10},
                "both_directions": {"type": "boolean", "default": False},
                "unit": {"type": "string"}
            },
            "required": []
        }
    ),
    Tool(
        name="cut_extrude",
        description="DEPRECATED - use advanced_cut. Legacy Cut-Extrude "
                    "(Blind/ThroughAll only), NO feature scope (damages other "
                    "bodies in multibody parts), NO Freeze Bar guard, NO "
                    "verification. Depth in user units (mm default).",
        inputSchema={
            "type": "object",
            "properties": {
                "depth": {"type": "number", "default": 10},
                "through_all": {"type": "boolean", "default": False},
                "both_directions": {"type": "boolean", "default": False},
                "unit": {"type": "string"}
            },
            "required": []
        }
    ),
    Tool(
        name="advanced_extrude",
        description="Full Boss-Extrude via typed IFeatureManager (auto-verifies "
                    "via GetFaces and deletes dead 0-face features; Freeze Bar "
                    "guard runs first). end_condition: blind, through_all, "
                    "through_all_both, through_next, up_to_vertex, "
                    "up_to_surface, mid_plane, offset_from_surface. "
                    "start_condition: sketch_plane, surface, vertex, offset. "
                    "depth = offset distance for offset_from_surface. "
                    "merge=false makes a NEW body. Reference faces are picked by "
                    "ray (ref_face_ray/start_face_ray) and must be on a VISIBLE "
                    "body. Distances in user units (mm default). If the feature "
                    "comes out dead/wrong-side, set auto_flags=true. Returns "
                    "feature_bbox (WHERE the geometry landed - CHECK IT) and "
                    "merged body names; guards: expected_bbox and "
                    "expected_merge_bodies auto-rollback on violation.",
        inputSchema={
            "type": "object",
            "properties": {
                "sketch_name": {"type": "string", "description": "Profile sketch (last sketch if omitted)"},
                "end_condition": {"type": "string", "default": "blind"},
                "depth": {"type": "number", "default": 10,
                          "description": "Depth (or offset distance for offset_from_surface)"},
                "direction_flip": {"type": "boolean", "default": False},
                "offset_reverse": {"type": "boolean", "default": False},
                "translate_surface": {"type": "boolean", "default": False},
                "merge": {"type": "boolean", "default": True,
                          "description": "Merge result (False = new body)"},
                "start_condition": {"type": "string", "default": "sketch_plane"},
                "start_offset": {"type": "number", "default": 0},
                "flip_start_offset": {"type": "boolean", "default": False},
                "ref_face_ray": {"type": "object", "description": "Ray to pick end-condition reference face (Mark=1)"},
                "start_face_ray": {"type": "object", "description": "Ray to pick start-condition reference face (Mark=32)"},
                "feature_name": {"type": "string",
                                 "description": "Rename the created feature. ACTUAL name is returned (auto-suffix _2 on collision + warning)"},
                "auto_verify": {"type": "boolean", "default": True},
                "auto_flags": {"type": "boolean", "default": False,
                               "description": "Try flag combinations (direction_flip/offset_reverse/flip_start) and pick the one that yields a live feature"},
                "expected_bbox": {"type": "object",
                                  "description": "Guard zone {'min':[x,y,z],'max':[x,y,z],'tolerance':0.5} in user units: if the created feature's bbox falls outside, it is rolled back with an error. Combine with auto_flags to search for the combo landing in the right zone"},
                "draft_angle_deg": {"type": "number", "default": 0,
                                    "minimum": 0, "exclusiveMaximum": 90,
                                    "description": "Draft (taper) angle of the extrusion side walls in degrees; 0 = none"},
                "draft_outward": {"type": "boolean", "default": False,
                                  "description": "Draft outward instead of inward"},
                "depth2": {"type": "number", "exclusiveMinimum": 0,
                           "description": "Second direction depth (blind only): extrudes depth one way and depth2 the other"},
                "draft_angle2_deg": {"type": "number", "default": 0, "minimum": 0, "exclusiveMaximum": 90,
                                     "description": "Draft of the second direction (needs depth2)"},
                "expected_merge_bodies": {"type": "array", "items": {"type": "string"},
                                          "description": "Bodies ALLOWED to be swallowed by the merge; if any other body merges, the feature is rolled back with an error"},
                "unit": {"type": "string"}
            },
            "required": []
        }
    ),
    Tool(
        name="advanced_cut",
        description="Full Cut-Extrude via typed IFeatureManager (same "
                    "conditions as advanced_extrude; auto-verifies & deletes "
                    "dead features). scope_bodies limits the cut to named "
                    "bodies (Mark=8) - ESSENTIAL in multibody parts (an "
                    "unscoped cut damages other bodies). NOTE: Cut flag "
                    "semantics differ from Boss (Cut offset-from-surface "
                    "usually needs direction_flip=True); set auto_flags=true if "
                    "unsure. Distances in user units; ref faces must be VISIBLE. "
                    "Returns feature_bbox (CHECK it - auto_flags can pick a "
                    "live-but-wrong-side cut) and merged body names; guards: "
                    "expected_bbox / expected_merge_bodies auto-rollback.",
        inputSchema={
            "type": "object",
            "properties": {
                "sketch_name": {"type": "string"},
                "end_condition": {"type": "string", "default": "blind"},
                "depth": {"type": "number", "default": 10},
                "direction_flip": {"type": "boolean", "default": False},
                "offset_reverse": {"type": "boolean", "default": False},
                "translate_surface": {"type": "boolean", "default": False},
                "start_condition": {"type": "string", "default": "sketch_plane"},
                "start_offset": {"type": "number", "default": 0},
                "flip_start_offset": {"type": "boolean", "default": False},
                "ref_face_ray": {"type": "object"},
                "start_face_ray": {"type": "object"},
                "scope_bodies": {"type": "array", "items": {"type": "string"},
                                 "description": "Body names to limit the cut to (Mark=8)"},
                "normal_cut": {"type": "boolean", "default": False},
                "optimize_geometry": {"type": "boolean", "default": False},
                "feature_name": {"type": "string",
                                 "description": "Rename the created feature. ACTUAL name is returned (auto-suffix _2 on collision + warning)"},
                "auto_verify": {"type": "boolean", "default": True},
                "auto_flags": {"type": "boolean", "default": False,
                               "description": "Try flag combinations and pick the one that yields a live feature"},
                "expected_bbox": {"type": "object",
                                  "description": "Guard zone {'min':[x,y,z],'max':[x,y,z],'tolerance':0.5} in user units: feature outside the zone is rolled back with an error. Combine with auto_flags to find the combo landing in the right zone"},
                "draft_angle_deg": {"type": "number", "default": 0,
                                    "minimum": 0, "exclusiveMaximum": 90,
                                    "description": "Draft (taper) angle of the extrusion side walls in degrees; 0 = none"},
                "draft_outward": {"type": "boolean", "default": False,
                                  "description": "Draft outward instead of inward"},
                "depth2": {"type": "number", "exclusiveMinimum": 0,
                           "description": "Second direction depth (blind only): extrudes depth one way and depth2 the other"},
                "draft_angle2_deg": {"type": "number", "default": 0, "minimum": 0, "exclusiveMaximum": 90,
                                     "description": "Draft of the second direction (needs depth2)"},
                "expected_merge_bodies": {"type": "array", "items": {"type": "string"},
                                          "description": "Bodies ALLOWED to be merged/swallowed; any other merged body rolls the feature back with an error"},
                "unit": {"type": "string"}
            },
            "required": []
        }
    ),
    Tool(
        name="fillet_edges",
        description="Constant-radius fillet. Edges are picked by rays "
                    "(edge_rays, hit only VISIBLE bodies) or must be "
                    "pre-selected. Radius in user units (mm default). "
                    "Auto-verifies (GetFaces) and deletes dead features.",
        inputSchema={
            "type": "object",
            "properties": {
                "radius": {"type": "number", "default": 2},
                "edge_rays": {"type": "array",
                              "description": "Rays selecting edges: [{'origin':[x,y,z],'direction':[dx,dy,dz]}]",
                              "items": {"type": "object"}},
                "require_all_selections": {"type": "boolean", "default": True,
                                           "description": "Fail (creating nothing) when only some rays hit an entity; set false to accept a partial selection"},
                "propagate_tangent": {"type": "boolean", "default": True,
                                      "description": "Continue along tangent-connected edges"},
                "keep_features": {"type": "boolean", "default": True,
                                  "description": "Keep features the fillet would consume"},
                "feature_name": {"type": "string"},
                "auto_verify": {"type": "boolean", "default": True},
                "unit": {"type": "string"}
            },
            "required": []
        }
    ),
    Tool(
        name="chamfer_edges",
        description="Distance-angle chamfer. Edges picked by rays (edge_rays, "
                    "hit only VISIBLE bodies) or pre-selected. distance in user "
                    "units, angle in degrees. Auto-verifies the result.",
        inputSchema={
            "type": "object",
            "properties": {
                "distance": {"type": "number", "default": 2},
                "angle": {"type": "number", "default": 45},
                "edge_rays": {"type": "array",
                              "description": "Rays selecting edges",
                              "items": {"type": "object"}},
                "require_all_selections": {"type": "boolean", "default": True,
                                           "description": "Fail (creating nothing) when only some rays hit an entity; set false to accept a partial selection"},
                "chamfer_type": {"type": "string",
                                 "enum": ["angle_distance", "distance_distance", "equal_distance"],
                                 "default": "angle_distance"},
                "distance2": {"type": "number", "exclusiveMinimum": 0,
                              "description": "Second distance (chamfer_type=distance_distance)"},
                "flip_direction": {"type": "boolean", "default": False,
                                   "description": "Swap which face receives the first distance"},
                "propagate_tangent": {"type": "boolean", "default": False,
                                      "description": "Continue along tangent-connected edges"},
                "keep_features": {"type": "boolean", "default": False},
                "feature_name": {"type": "string"},
                "auto_verify": {"type": "boolean", "default": True},
                "unit": {"type": "string"}
            },
            "required": []
        }
    ),
    Tool(
        name="revolve_boss",
        description="Revolve a profile sketch into a solid (FeatureRevolve2). "
                    "The sketch must contain a centerline (sketch_contour type "
                    "'centerline') or provide axis_name. angle in degrees "
                    "(360=full); thin_thickness in user units. Auto-verifies.",
        inputSchema={
            "type": "object",
            "properties": {
                "sketch_name": {"type": "string"},
                "angle": {"type": "number", "default": 360},
                "axis_name": {"type": "string", "description": "Axis entity name (else sketch centerline)"},
                "reverse": {"type": "boolean", "default": False},
                "merge": {"type": "boolean", "default": True},
                "thin": {"type": "boolean", "default": False},
                "thin_thickness": {"type": "number", "default": 1},
                "both_directions": {"type": "boolean", "default": False,
                                    "description": "Also revolve in the second direction (needs angle2)"},
                "angle2": {"type": "number", "exclusiveMinimum": 0, "maximum": 360,
                           "description": "Second-direction angle (both_directions); angle + angle2 <= 360"},
                "mid_plane": {"type": "boolean", "default": False,
                              "description": "Revolve symmetrically about the sketch plane (angle split both ways)"},
                "thin_type": {"type": "string",
                              "enum": ["one_direction", "opposite", "mid_plane", "two_direction"],
                              "default": "one_direction"},
                "thin_thickness2": {"type": "number", "exclusiveMinimum": 0,
                                    "description": "Second wall thickness (thin_type=two_direction)"},
                "feature_name": {"type": "string"},
                "auto_verify": {"type": "boolean", "default": True},
                "unit": {"type": "string"}
            },
            "required": []
        }
    ),
    Tool(
        name="revolve_cut",
        description="Revolved cut: remove material by revolving the profile "
                    "sketch about its centerline (or axis_name). Same "
                    "parameters as revolve_boss (angle, both_directions + "
                    "angle2, mid_plane, thin walls) except merge. "
                    "Auto-verifies and deletes dead features.",
        inputSchema={
            "type": "object",
            "properties": {
                "sketch_name": {"type": "string"},
                "angle": {"type": "number", "default": 360},
                "axis_name": {"type": "string", "description": "Axis entity name (else sketch centerline)"},
                "reverse": {"type": "boolean", "default": False},
                "thin": {"type": "boolean", "default": False},
                "thin_thickness": {"type": "number", "default": 1},
                "both_directions": {"type": "boolean", "default": False,
                                    "description": "Also revolve in the second direction (needs angle2)"},
                "angle2": {"type": "number", "exclusiveMinimum": 0, "maximum": 360,
                           "description": "Second-direction angle (both_directions); angle + angle2 <= 360"},
                "mid_plane": {"type": "boolean", "default": False,
                              "description": "Revolve symmetrically about the sketch plane (angle split both ways)"},
                "thin_type": {"type": "string",
                              "enum": ["one_direction", "opposite", "mid_plane", "two_direction"],
                              "default": "one_direction"},
                "thin_thickness2": {"type": "number", "exclusiveMinimum": 0,
                                    "description": "Second wall thickness (thin_type=two_direction)"},
                "feature_name": {"type": "string"},
                "auto_verify": {"type": "boolean", "default": True},
                "unit": {"type": "string"}
            },
            "required": []
        }
    ),
    Tool(
        name="shell",
        description="Hollow the body to a wall thickness, removing the faces "
                    "hit by face_rays (which hit only VISIBLE bodies). No "
                    "face_rays = closed hollow. thickness in user units. "
                    "Auto-verifies.",
        inputSchema={
            "type": "object",
            "properties": {
                "thickness": {"type": "number", "default": 2},
                "face_rays": {"type": "array",
                              "description": "Rays selecting faces to remove",
                              "items": {"type": "object"}},
                "require_all_selections": {"type": "boolean", "default": True,
                                           "description": "Fail (creating nothing) when only some rays hit an entity; set false to accept a partial selection"},
                "outward": {"type": "boolean", "default": False},
                "feature_name": {"type": "string"},
                "auto_verify": {"type": "boolean", "default": True},
                "unit": {"type": "string"}
            },
            "required": []
        }
    ),
    Tool(
        name="reference_plane",
        description="Create a reference plane offset from a plane or planar "
                    "face (source by name, or source_ray to pick a face). "
                    "offset in user units (mm default).",
        inputSchema={
            "type": "object",
            "properties": {
                "source": {"type": "string", "description": "Source plane/face name, e.g. 'Front Plane'"},
                "source_ray": {"type": "object", "description": "Ray to pick a planar face"},
                "offset": {"type": "number", "default": 10},
                "reverse": {"type": "boolean", "default": False},
                "feature_name": {"type": "string"},
                "unit": {"type": "string"},
                "mode": {"type": "string", "enum": ["offset", "mid_plane"],
                         "default": "offset",
                         "description": "mid_plane: halfway between source and second_source(_ray) (parallel planes/faces)"},
                "second_source": {"type": "string",
                                  "description": "mode=mid_plane: second plane/face name"},
                "second_source_ray": {"type": "object",
                                      "description": "mode=mid_plane: ray picking the second planar face"}
            },
            "required": []
        }
    ),
    Tool(
        name="reference_axis",
        description="Create a reference axis (InsertAxis2) from defining "
                    "entities, e.g. two planes.",
        inputSchema={
            "type": "object",
            "properties": {
                "entity_names": {"type": "array",
                                 "description": "Entities 'name:type' (type PLANE/FACE/EDGE/VERTEX), e.g. ['Front Plane:PLANE','Right Plane:PLANE']",
                                 "items": {"type": "string"}},
                "feature_name": {"type": "string"}
            },
            "required": ["entity_names"]
        }
    ),
    Tool(
        name="linear_pattern",
        description="Linear pattern of feature(s) along a direction (edge/axis "
                    "by ray or name). spacing in user units. NOTE: patterning a "
                    "lone base body (no cuts/bosses) does not materialize on "
                    "SW2026 - pattern the cut/boss feature instead. Auto-verifies.",
        inputSchema={
            "type": "object",
            "properties": {
                "seed_features": {"type": "array", "items": {"type": "string"}},
                "direction_edge_ray": {"type": "object"},
                "direction_entity": {"type": "string", "description": "Edge/axis/plane name for direction 1"},
                "count": {"type": "integer", "default": 3},
                "spacing": {"type": "number", "default": 20},
                "reverse": {"type": "boolean", "default": False},
                "count2": {"type": "integer", "default": 1},
                "spacing2": {"type": "number", "default": 20},
                "direction2_edge_ray": {"type": "object"},
                "direction2_entity": {"type": "string"},
                "reverse2": {"type": "boolean", "default": False},
                "skip_instances": {"type": "array",
                                   "items": {"type": "array", "items": {"type": "integer", "minimum": 0},
                                             "minItems": 2, "maxItems": 2},
                                   "description": "0-based [column,row] instances to leave out; the seed [0,0] cannot be skipped"},
                "geometry_pattern": {"type": "boolean", "default": False,
                                     "description": "Pattern geometry only (fails for some features on SW2026)"},
                "feature_name": {"type": "string"},
                "auto_verify": {"type": "boolean", "default": True},
                "unit": {"type": "string"}
            },
            "required": ["seed_features"]
        }
    ),
    Tool(
        name="circular_pattern",
        description="Circular pattern of feature(s) about an axis (axis_entity "
                    "name or axis_edge_ray). angle in degrees. Auto-verifies.",
        inputSchema={
            "type": "object",
            "properties": {
                "seed_features": {"type": "array", "items": {"type": "string"}},
                "axis_entity": {"type": "string", "description": "Reference axis / circular edge name"},
                "axis_edge_ray": {"type": "object"},
                "count": {"type": "integer", "default": 4},
                "angle": {"type": "number", "default": 360},
                "equal_spacing": {"type": "boolean", "default": True},
                "reverse": {"type": "boolean", "default": False},
                "geometry_pattern": {"type": "boolean", "default": True},
                "symmetric": {"type": "boolean", "default": False,
                              "description": "Spread instances symmetrically about the seed"},
                "feature_name": {"type": "string"},
                "auto_verify": {"type": "boolean", "default": True},
                "unit": {"type": "string"}
            },
            "required": ["seed_features"]
        }
    ),
    Tool(
        name="mirror_feature",
        description="Mirror feature(s) or bodies about a plane/planar face "
                    "(mirror_plane name or mirror_face_ray). Provide "
                    "seed_features OR mirror_bodies.",
        inputSchema={
            "type": "object",
            "properties": {
                "mirror_plane": {"type": "string", "description": "Mirror plane/face name, e.g. 'Right Plane'"},
                "mirror_face_ray": {"type": "object"},
                "seed_features": {"type": "array", "items": {"type": "string"}},
                "mirror_bodies": {"type": "array", "items": {"type": "string"}},
                "merge": {"type": "boolean", "default": True},
                "geometry_pattern": {"type": "boolean", "default": False,
                                     "description": "Mirror geometry only (no feature rebuild)"},
                "knit_surfaces": {"type": "boolean", "default": False,
                                  "description": "Knit mirrored surface bodies together"},
                "feature_name": {"type": "string"},
                "auto_verify": {"type": "boolean", "default": True},
                "unit": {"type": "string"}
            },
            "required": []
        }
    ),
    Tool(
        name="export_file",
        description="Export the active document by extension: STEP, STL, "
                    "IGES, Parasolid (.x_t/.x_b), 3MF, SAT, WRL, PLY, etc. "
                    "Refuses to overwrite an existing file unless "
                    "overwrite=true and verifies the output was freshly written.",
        inputSchema={
            "type": "object",
            "properties": {
                "filepath": {"type": "string", "description": "Output path; extension selects format"},
                "overwrite": {"type": "boolean", "default": False,
                              "description": "Allow replacing an existing file"},
                "step_ap": {"type": "integer", "enum": [203, 214, 242],
                            "description": "STEP application protocol (.step/.stp only)"},
                "configuration": {"type": "string",
                                  "description": "Export this configuration; the active one is restored afterwards"},
                "stl": {"type": "object",
                        "description": "STL options (.stl only)",
                        "properties": {
                            "binary": {"type": "boolean"},
                            "units": {"type": "string", "enum": ["mm", "cm", "m", "in", "ft"]},
                            "quality": {"type": "string", "enum": ["coarse", "fine"]}}}
            },
            "required": ["filepath"]
        }
    ),
    Tool(
        name="list_features",
        description="List all features in the model.",
        inputSchema={"type": "object", "properties": {}, "required": []}
    ),
    Tool(
        name="delete_feature",
        description="Delete a feature by name. Set delete_absorbed=true to also "
                    "remove the absorbed sketch (else it orphans on SW2026).",
        inputSchema={
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "delete_absorbed": {"type": "boolean", "default": False,
                                    "description": "Also delete absorbed sketches/features"},
                "dry_run": {"type": "boolean", "default": False,
                            "description": "Only list the features that depend on it; delete nothing"}
            },
            "required": ["name"]
        }
    ),
    Tool(
        name="rename_feature",
        description="Rename a feature. Reads back the ACTUAL resulting name "
                    "(SolidWorks silently keeps the old name on collision); "
                    "on collision an auto-suffixed name (_2) is applied and "
                    "reported with a warning.",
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
        name="get_feature_status",
        description="Feature health: GetFaces count (0 = dead feature that "
                    "SolidWorks created silently), suppressed state, type. "
                    "Critical after feature operations.",
        inputSchema={
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"]
        }
    ),
]
