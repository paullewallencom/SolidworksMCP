"""Characterization tests for MCP routing, using distinct argument sentinels."""
import asyncio
import tempfile
import unittest
from unittest.mock import Mock, patch
from solidworks_mcp import server


class ServerRoutingTests(unittest.TestCase):
    def check_route(self, name, method, values, expected):
        sw = Mock()
        sw.app.ActiveDoc = None
        sw._runtime.report.return_value = {"rebuilds":0,"solver_time_sec":0,"rollbacks":0}
        sw._runtime.budget_violation.return_value = None
        sw._runtime.finish_tool.return_value = 0.01
        sw._document_snapshot.return_value = {"solid_body_count":0}
        sw.ui_preflight.return_value = None
        sw.ui_postflight.side_effect = lambda name,result,mutating:result
        sw._get_doc_path.return_value = "test.SLDPRT"
        operation = getattr(sw,method)
        operation.return_value = {"success":True,"message":"routed","data":{}}
        with tempfile.TemporaryDirectory() as root, patch.object(server, "_recovery_admission", server.RecoveryAdmission(root)), patch.object(server,"sw_automation",sw):
            blocks = asyncio.run(server.call_tool(name,values))
        self.assertIn("[SUCCESS] routed",blocks[0].text)
        operation.assert_called_once_with(*expected[0],**expected[1])


def expected(*args, **kwargs):
    return args, kwargs

def test_connect_solidworks(self):
    values = {key: "sentinel:" + key for key in []}
    self.check_route("connect_solidworks", "connect", values, expected())

ServerRoutingTests.test_connect_solidworks = test_connect_solidworks

def test_create_new_part(self):
    values = {key: "sentinel:" + key for key in []}
    self.check_route("create_new_part", "create_new_part", values, expected())

ServerRoutingTests.test_create_new_part = test_create_new_part

def test_create_new_assembly(self):
    values = {key: "sentinel:" + key for key in []}
    self.check_route("create_new_assembly", "create_new_assembly", values, expected())

ServerRoutingTests.test_create_new_assembly = test_create_new_assembly

def test_open_document(self):
    values = {key: "sentinel:" + key for key in ["filepath","read_only","silent","view_only","lightweight","configuration","dont_load_hidden_components"]}
    self.check_route("open_document", "open_document", values, expected(values["filepath"],
                read_only=values["read_only"],
                silent=values["silent"],
                view_only=values["view_only"],
                lightweight=values["lightweight"],
                configuration=values["configuration"],
                dont_load_hidden_components=values["dont_load_hidden_components"]))

ServerRoutingTests.test_open_document = test_open_document

def test_save_document(self):
    values = {key: "sentinel:" + key for key in ["filepath","overwrite","copy","save_referenced"]}
    self.check_route("save_document", "save_document", values, expected(values["filepath"], values["overwrite"],
                copy=values["copy"],
                save_referenced=values["save_referenced"]))

ServerRoutingTests.test_save_document = test_save_document

def test_close_document(self):
    values = {key: "sentinel:" + key for key in ["save","discard_changes"]}
    self.check_route("close_document", "close_document", values, expected(values["save"],
                values["discard_changes"]))

ServerRoutingTests.test_close_document = test_close_document

def test_get_document_info(self):
    values = {key: "sentinel:" + key for key in []}
    self.check_route("get_document_info", "get_document_info", values, expected())

ServerRoutingTests.test_get_document_info = test_get_document_info

def test_list_open_documents(self):
    values = {key: "sentinel:" + key for key in []}
    self.check_route("list_open_documents", "list_open_documents", values, expected())

ServerRoutingTests.test_list_open_documents = test_list_open_documents

def test_create_sketch(self):
    values = {key: "sentinel:" + key for key in ["plane"]}
    self.check_route("create_sketch", "create_sketch", values, expected(values["plane"]))

ServerRoutingTests.test_create_sketch = test_create_sketch

def test_create_sketch_on_face(self):
    values = {key: "sentinel:" + key for key in ["x","y","z","unit"]}
    self.check_route("create_sketch_on_face", "create_sketch_on_face", values, expected(values["x"], values["y"],
                values["z"], values["unit"]))

ServerRoutingTests.test_create_sketch_on_face = test_create_sketch_on_face

def test_draw_line(self):
    values = {key: "sentinel:" + key for key in ["x1","y1","x2","y2","unit"]}
    self.check_route("draw_line", "draw_line", values, expected(values["x1"], values["y1"],
                values["x2"], values["y2"],
                values["unit"]))

ServerRoutingTests.test_draw_line = test_draw_line

def test_draw_circle(self):
    values = {key: "sentinel:" + key for key in ["x","y","radius","unit"]}
    self.check_route("draw_circle", "draw_circle", values, expected(values["x"], values["y"],
                values["radius"], values["unit"]))

ServerRoutingTests.test_draw_circle = test_draw_circle

def test_draw_rectangle(self):
    values = {key: "sentinel:" + key for key in ["x1","y1","x2","y2","unit"]}
    self.check_route("draw_rectangle", "draw_rectangle", values, expected(values["x1"], values["y1"],
                values["x2"], values["y2"],
                values["unit"]))

ServerRoutingTests.test_draw_rectangle = test_draw_rectangle

def test_draw_arc(self):
    values = {key: "sentinel:" + key for key in ["cx","cy","radius","start_angle","end_angle","unit"]}
    self.check_route("draw_arc", "draw_arc_center", values, expected(values["cx"], values["cy"],
                values["radius"], values["start_angle"],
                values["end_angle"], values["unit"]))

ServerRoutingTests.test_draw_arc = test_draw_arc

def test_draw_polygon(self):
    values = {key: "sentinel:" + key for key in ["cx","cy","radius","sides","unit"]}
    self.check_route("draw_polygon", "draw_polygon", values, expected(values["cx"], values["cy"],
                values["radius"], values["sides"],
                values["unit"]))

ServerRoutingTests.test_draw_polygon = test_draw_polygon

def test_sketch_contour(self):
    values = {key: "sentinel:" + key for key in ["plane","segments","face_ray","add_to_db","close","unit"]}
    self.check_route("sketch_contour", "sketch_contour", values, expected(plane=values["plane"],
                segments=values["segments"],
                face_ray=values["face_ray"],
                add_to_db=values["add_to_db"],
                close=values["close"],
                unit=values["unit"]))

ServerRoutingTests.test_sketch_contour = test_sketch_contour

def test_extrude_sketch(self):
    values = {key: "sentinel:" + key for key in ["depth","both_directions","unit"]}
    self.check_route("extrude_sketch", "extrude_sketch", values, expected(values["depth"],
                values["both_directions"],
                values["unit"]))

ServerRoutingTests.test_extrude_sketch = test_extrude_sketch

def test_cut_extrude(self):
    values = {key: "sentinel:" + key for key in ["depth","through_all","both_directions","unit"]}
    self.check_route("cut_extrude", "cut_extrude", values, expected(values["depth"],
                values["through_all"],
                values["both_directions"],
                values["unit"]))

ServerRoutingTests.test_cut_extrude = test_cut_extrude

def test_advanced_extrude(self):
    values = {key: "sentinel:" + key for key in ["sketch_name","end_condition","depth","direction_flip","offset_reverse","translate_surface","merge","start_condition","start_offset","flip_start_offset","ref_face_ray","start_face_ray","feature_name","auto_verify","auto_flags","expected_bbox","expected_merge_bodies","unit","draft_angle_deg","draft_outward","depth2","draft_angle2_deg"]}
    self.check_route("advanced_extrude", "advanced_extrude", values, expected(sketch_name=values["sketch_name"],
                end_condition=values["end_condition"],
                depth=values["depth"],
                direction_flip=values["direction_flip"],
                offset_reverse=values["offset_reverse"],
                translate_surface=values["translate_surface"],
                merge=values["merge"],
                start_condition=values["start_condition"],
                start_offset=values["start_offset"],
                flip_start_offset=values["flip_start_offset"],
                ref_face_ray=values["ref_face_ray"],
                start_face_ray=values["start_face_ray"],
                feature_name=values["feature_name"],
                auto_verify=values["auto_verify"],
                auto_flags=values["auto_flags"],
                expected_bbox=values["expected_bbox"],
                expected_merge_bodies=values["expected_merge_bodies"],
                unit=values["unit"],
                draft_angle_deg=values["draft_angle_deg"],
                draft_outward=values["draft_outward"],
                depth2=values["depth2"],
                draft_angle2_deg=values["draft_angle2_deg"]))

ServerRoutingTests.test_advanced_extrude = test_advanced_extrude

def test_advanced_cut(self):
    values = {key: "sentinel:" + key for key in ["sketch_name","end_condition","depth","direction_flip","offset_reverse","translate_surface","start_condition","start_offset","flip_start_offset","ref_face_ray","start_face_ray","scope_bodies","normal_cut","optimize_geometry","feature_name","auto_verify","auto_flags","expected_bbox","expected_merge_bodies","unit","draft_angle_deg","draft_outward","depth2","draft_angle2_deg"]}
    self.check_route("advanced_cut", "advanced_cut", values, expected(sketch_name=values["sketch_name"],
                end_condition=values["end_condition"],
                depth=values["depth"],
                direction_flip=values["direction_flip"],
                offset_reverse=values["offset_reverse"],
                translate_surface=values["translate_surface"],
                start_condition=values["start_condition"],
                start_offset=values["start_offset"],
                flip_start_offset=values["flip_start_offset"],
                ref_face_ray=values["ref_face_ray"],
                start_face_ray=values["start_face_ray"],
                scope_bodies=values["scope_bodies"],
                normal_cut=values["normal_cut"],
                optimize_geometry=values["optimize_geometry"],
                feature_name=values["feature_name"],
                auto_verify=values["auto_verify"],
                auto_flags=values["auto_flags"],
                expected_bbox=values["expected_bbox"],
                expected_merge_bodies=values["expected_merge_bodies"],
                unit=values["unit"],
                draft_angle_deg=values["draft_angle_deg"],
                draft_outward=values["draft_outward"],
                depth2=values["depth2"],
                draft_angle2_deg=values["draft_angle2_deg"]))

ServerRoutingTests.test_advanced_cut = test_advanced_cut

def test_fillet_edges(self):
    values = {key: "sentinel:" + key for key in ["radius","edge_rays","feature_name","auto_verify","unit","require_all_selections","propagate_tangent","keep_features"]}
    self.check_route("fillet_edges", "fillet_edges", values, expected(radius=values["radius"],
                edge_rays=values["edge_rays"],
                feature_name=values["feature_name"],
                auto_verify=values["auto_verify"],
                unit=values["unit"],
                require_all_selections=values["require_all_selections"],
                propagate_tangent=values["propagate_tangent"],
                keep_features=values["keep_features"]))

ServerRoutingTests.test_fillet_edges = test_fillet_edges

def test_chamfer_edges(self):
    values = {key: "sentinel:" + key for key in ["distance","angle","edge_rays","feature_name","auto_verify","unit","require_all_selections","chamfer_type","distance2","flip_direction","propagate_tangent","keep_features"]}
    self.check_route("chamfer_edges", "chamfer_edges", values, expected(distance=values["distance"],
                angle=values["angle"],
                edge_rays=values["edge_rays"],
                feature_name=values["feature_name"],
                auto_verify=values["auto_verify"],
                unit=values["unit"],
                require_all_selections=values["require_all_selections"],
                chamfer_type=values["chamfer_type"],
                distance2=values["distance2"],
                flip_direction=values["flip_direction"],
                propagate_tangent=values["propagate_tangent"],
                keep_features=values["keep_features"]))

ServerRoutingTests.test_chamfer_edges = test_chamfer_edges

def test_revolve_boss(self):
    values = {key: "sentinel:" + key for key in ["sketch_name","angle","axis_name","reverse","merge","thin","thin_thickness","feature_name","auto_verify","unit","both_directions","angle2","mid_plane","thin_type","thin_thickness2"]}
    self.check_route("revolve_boss", "revolve_boss", values, expected(sketch_name=values["sketch_name"],
                angle=values["angle"],
                axis_name=values["axis_name"],
                reverse=values["reverse"],
                merge=values["merge"],
                thin=values["thin"],
                thin_thickness=values["thin_thickness"],
                feature_name=values["feature_name"],
                auto_verify=values["auto_verify"],
                unit=values["unit"],
                both_directions=values["both_directions"],
                angle2=values["angle2"],
                mid_plane=values["mid_plane"],
                thin_type=values["thin_type"],
                thin_thickness2=values["thin_thickness2"]))

ServerRoutingTests.test_revolve_boss = test_revolve_boss

def test_revolve_cut(self):
    values = {key: "sentinel:" + key for key in ["sketch_name","angle","axis_name","reverse","thin","thin_thickness","feature_name","auto_verify","unit","both_directions","angle2","mid_plane","thin_type","thin_thickness2"]}
    self.check_route("revolve_cut", "revolve_cut", values, expected(sketch_name=values["sketch_name"],
                angle=values["angle"],
                axis_name=values["axis_name"],
                reverse=values["reverse"],
                thin=values["thin"],
                thin_thickness=values["thin_thickness"],
                feature_name=values["feature_name"],
                auto_verify=values["auto_verify"],
                unit=values["unit"],
                both_directions=values["both_directions"],
                angle2=values["angle2"],
                mid_plane=values["mid_plane"],
                thin_type=values["thin_type"],
                thin_thickness2=values["thin_thickness2"]))

ServerRoutingTests.test_revolve_cut = test_revolve_cut

def test_shell(self):
    values = {key: "sentinel:" + key for key in ["thickness","face_rays","outward","feature_name","auto_verify","unit","require_all_selections"]}
    self.check_route("shell", "shell", values, expected(thickness=values["thickness"],
                face_rays=values["face_rays"],
                outward=values["outward"],
                feature_name=values["feature_name"],
                auto_verify=values["auto_verify"],
                unit=values["unit"],
                require_all_selections=values["require_all_selections"]))

ServerRoutingTests.test_shell = test_shell

def test_reference_plane(self):
    values = {key: "sentinel:" + key for key in ["source","source_ray","offset","reverse","feature_name","unit","mode","second_source","second_source_ray"]}
    self.check_route("reference_plane", "reference_plane", values, expected(source=values["source"],
                source_ray=values["source_ray"],
                offset=values["offset"],
                reverse=values["reverse"],
                feature_name=values["feature_name"],
                unit=values["unit"],
                mode=values["mode"],
                second_source=values["second_source"],
                second_source_ray=values["second_source_ray"]))

ServerRoutingTests.test_reference_plane = test_reference_plane

def test_reference_axis(self):
    values = {key: "sentinel:" + key for key in ["entity_names","feature_name"]}
    self.check_route("reference_axis", "reference_axis", values, expected(entity_names=values["entity_names"],
                feature_name=values["feature_name"]))

ServerRoutingTests.test_reference_axis = test_reference_axis

def test_linear_pattern(self):
    values = {key: "sentinel:" + key for key in ["seed_features","direction_edge_ray","direction_entity","count","spacing","reverse","count2","spacing2","direction2_edge_ray","direction2_entity","reverse2","feature_name","auto_verify","unit","skip_instances","geometry_pattern"]}
    self.check_route("linear_pattern", "linear_pattern", values, expected(seed_features=values["seed_features"],
                direction_edge_ray=values["direction_edge_ray"],
                direction_entity=values["direction_entity"],
                count=values["count"],
                spacing=values["spacing"],
                reverse=values["reverse"],
                count2=values["count2"],
                spacing2=values["spacing2"],
                direction2_edge_ray=values["direction2_edge_ray"],
                direction2_entity=values["direction2_entity"],
                reverse2=values["reverse2"],
                feature_name=values["feature_name"],
                auto_verify=values["auto_verify"],
                unit=values["unit"],
                skip_instances=values["skip_instances"],
                geometry_pattern=values["geometry_pattern"]))

ServerRoutingTests.test_linear_pattern = test_linear_pattern

def test_circular_pattern(self):
    values = {key: "sentinel:" + key for key in ["seed_features","axis_entity","axis_edge_ray","count","angle","equal_spacing","reverse","feature_name","auto_verify","unit","geometry_pattern","symmetric"]}
    self.check_route("circular_pattern", "circular_pattern", values, expected(seed_features=values["seed_features"],
                axis_entity=values["axis_entity"],
                axis_edge_ray=values["axis_edge_ray"],
                count=values["count"],
                angle=values["angle"],
                equal_spacing=values["equal_spacing"],
                reverse=values["reverse"],
                feature_name=values["feature_name"],
                auto_verify=values["auto_verify"],
                unit=values["unit"],
                geometry_pattern=values["geometry_pattern"],
                symmetric=values["symmetric"]))

ServerRoutingTests.test_circular_pattern = test_circular_pattern

def test_mirror_feature(self):
    values = {key: "sentinel:" + key for key in ["mirror_plane","mirror_face_ray","seed_features","mirror_bodies","merge","feature_name","auto_verify","unit","geometry_pattern","knit_surfaces"]}
    self.check_route("mirror_feature", "mirror_feature", values, expected(mirror_plane=values["mirror_plane"],
                mirror_face_ray=values["mirror_face_ray"],
                seed_features=values["seed_features"],
                mirror_bodies=values["mirror_bodies"],
                merge=values["merge"],
                feature_name=values["feature_name"],
                auto_verify=values["auto_verify"],
                unit=values["unit"],
                geometry_pattern=values["geometry_pattern"],
                knit_surfaces=values["knit_surfaces"]))

ServerRoutingTests.test_mirror_feature = test_mirror_feature

def test_export_file(self):
    values = {key: "sentinel:" + key for key in ["filepath","overwrite","step_ap","configuration","stl"]}
    self.check_route("export_file", "export_file", values, expected(values["filepath"], values["overwrite"],
                step_ap=values["step_ap"],
                configuration=values["configuration"],
                stl=values["stl"]))

ServerRoutingTests.test_export_file = test_export_file

def test_delete_feature(self):
    values = {key: "sentinel:" + key for key in ["name","delete_absorbed","dry_run"]}
    self.check_route("delete_feature", "delete_feature", values, expected(values["name"],
                values["delete_absorbed"],
                values["dry_run"]))

ServerRoutingTests.test_delete_feature = test_delete_feature

def test_rename_feature(self):
    values = {key: "sentinel:" + key for key in ["old_name","new_name"]}
    self.check_route("rename_feature", "rename_feature", values, expected(values["old_name"], values["new_name"]))

ServerRoutingTests.test_rename_feature = test_rename_feature

def test_get_feature_status(self):
    values = {key: "sentinel:" + key for key in ["name"]}
    self.check_route("get_feature_status", "get_feature_status", values, expected(values["name"]))

ServerRoutingTests.test_get_feature_status = test_get_feature_status

def test_list_bodies(self):
    values = {key: "sentinel:" + key for key in ["include_hidden","unit"]}
    self.check_route("list_bodies", "list_bodies", values, expected(values["include_hidden"], values["unit"]))

ServerRoutingTests.test_list_bodies = test_list_bodies

def test_show_body(self):
    values = {key: "sentinel:" + key for key in ["name"]}
    self.check_route("show_body", "set_body_visibility", values, expected(values["name"], True))

ServerRoutingTests.test_show_body = test_show_body

def test_hide_body(self):
    values = {key: "sentinel:" + key for key in ["name"]}
    self.check_route("hide_body", "set_body_visibility", values, expected(values["name"], False))

ServerRoutingTests.test_hide_body = test_hide_body

def test_rename_body(self):
    values = {key: "sentinel:" + key for key in ["old_name","new_name"]}
    self.check_route("rename_body", "rename_body", values, expected(values["old_name"], values["new_name"]))

ServerRoutingTests.test_rename_body = test_rename_body

def test_set_body_transparency(self):
    values = {key: "sentinel:" + key for key in ["name","transparency"]}
    self.check_route("set_body_transparency", "set_body_transparency", values, expected(values["name"], values["transparency"]))

ServerRoutingTests.test_set_body_transparency = test_set_body_transparency

def test_set_body_color(self):
    values = {key: "sentinel:" + key for key in ["name","rgb","transparency"]}
    self.check_route("set_body_color", "set_body_color", values, expected(values["name"], values["rgb"],
                values["transparency"]))

ServerRoutingTests.test_set_body_color = test_set_body_color

def test_body_volume(self):
    values = {key: "sentinel:" + key for key in ["name","unit"]}
    self.check_route("body_volume", "body_volume", values, expected(values["name"], values["unit"]))

ServerRoutingTests.test_body_volume = test_body_volume

def test_check_clearance(self):
    values = {key: "sentinel:" + key for key in ["body_a","body_b","min_clearance","unit"]}
    self.check_route("check_clearance", "check_clearance", values, expected(values["body_a"], values["body_b"],
                values["min_clearance"], values["unit"]))

ServerRoutingTests.test_check_clearance = test_check_clearance

def test_list_configurations(self):
    values = {key: "sentinel:" + key for key in []}
    self.check_route("list_configurations", "list_configurations", values, expected())

ServerRoutingTests.test_list_configurations = test_list_configurations

def test_activate_configuration(self):
    values = {key: "sentinel:" + key for key in ["name"]}
    self.check_route("activate_configuration", "activate_configuration", values, expected(values["name"]))

ServerRoutingTests.test_activate_configuration = test_activate_configuration

def test_list_custom_properties(self):
    values = {key: "sentinel:" + key for key in ["configuration"]}
    self.check_route("list_custom_properties", "list_custom_properties", values, expected(values["configuration"]))

ServerRoutingTests.test_list_custom_properties = test_list_custom_properties

def test_set_custom_property(self):
    values = {key: "sentinel:" + key for key in ["name","value","configuration","type"]}
    self.check_route("set_custom_property", "set_custom_property", values, expected(values["name"], values["value"],
                values["configuration"],
                values["type"]))

ServerRoutingTests.test_set_custom_property = test_set_custom_property

def test_delete_custom_property(self):
    values = {key: "sentinel:" + key for key in ["name","configuration"]}
    self.check_route("delete_custom_property", "delete_custom_property", values, expected(values["name"], values["configuration"]))

ServerRoutingTests.test_delete_custom_property = test_delete_custom_property

def test_get_material(self):
    values = {key: "sentinel:" + key for key in ["configuration"]}
    self.check_route("get_material", "get_material", values, expected(values["configuration"]))

ServerRoutingTests.test_get_material = test_get_material

def test_set_material(self):
    values = {key: "sentinel:" + key for key in ["material_name","configuration","database"]}
    self.check_route("set_material", "set_material", values, expected(values["material_name"],
                values["configuration"],
                values["database"]))

ServerRoutingTests.test_set_material = test_set_material

def test_get_dimension(self):
    values = {key: "sentinel:" + key for key in ["dimension_name","unit"]}
    self.check_route("get_dimension", "get_dimension", values, expected(values["dimension_name"], values["unit"]))

ServerRoutingTests.test_get_dimension = test_get_dimension

def test_set_dimension(self):
    values = {key: "sentinel:" + key for key in ["dimension_name","value","is_angle","unit"]}
    self.check_route("set_dimension", "set_dimension", values, expected(values["dimension_name"], values["value"],
                values["is_angle"], values["unit"]))

ServerRoutingTests.test_set_dimension = test_set_dimension

def test_list_equations(self):
    values = {key: "sentinel:" + key for key in []}
    self.check_route("list_equations", "list_equations", values, expected())

ServerRoutingTests.test_list_equations = test_list_equations

def test_add_equation(self):
    values = {key: "sentinel:" + key for key in ["equation"]}
    self.check_route("add_equation", "add_equation", values, expected(values["equation"]))

ServerRoutingTests.test_add_equation = test_add_equation

def test_set_equation(self):
    values = {key: "sentinel:" + key for key in ["index","equation"]}
    self.check_route("set_equation", "set_equation", values, expected(values["index"], values["equation"]))

ServerRoutingTests.test_set_equation = test_set_equation

def test_delete_equation(self):
    values = {key: "sentinel:" + key for key in ["index"]}
    self.check_route("delete_equation", "delete_equation", values, expected(values["index"]))

ServerRoutingTests.test_delete_equation = test_delete_equation

def test_get_mass_properties(self):
    values = {key: "sentinel:" + key for key in ["unit","include_moments","include_hidden"]}
    self.check_route("get_mass_properties", "get_mass_properties", values, expected(values["unit"],
                include_moments=values["include_moments"],
                include_hidden=values["include_hidden"]))

ServerRoutingTests.test_get_mass_properties = test_get_mass_properties

def test_get_bounding_box(self):
    values = {key: "sentinel:" + key for key in ["names","visible_only","unit"]}
    self.check_route("get_bounding_box", "get_bounding_box", values, expected(values["names"], values["visible_only"],
                values["unit"]))

ServerRoutingTests.test_get_bounding_box = test_get_bounding_box

def test_rebuild_document(self):
    values = {key: "sentinel:" + key for key in ["force"]}
    self.check_route("rebuild_document", "rebuild_document", values, expected(values["force"]))

ServerRoutingTests.test_rebuild_document = test_rebuild_document

def test_create_loft(self):
    values = {key: "sentinel:" + key for key in ["profiles","guide_curves","centerline","cut","closed","keep_tangency","merge","thin","thin_thickness","guide_curve_influence","feature_name","auto_verify","unit"]}
    self.check_route("create_loft", "create_loft", values, expected(values["profiles"], values["guide_curves"],
                values["centerline"], values["cut"],
                values["closed"],
                values["keep_tangency"],
                values["merge"], values["thin"],
                values["thin_thickness"],
                values["guide_curve_influence"],
                values["feature_name"],
                values["auto_verify"], values["unit"]))

ServerRoutingTests.test_create_loft = test_create_loft

def test_create_rib(self):
    values = {key: "sentinel:" + key for key in ["sketch_name","thickness","both_sides","reverse_thickness","reverse_material","draft_angle","draft_outward","normal_to_sketch","draft_from_wall","feature_name","auto_verify","unit"]}
    self.check_route("create_rib", "create_rib", values, expected(values["sketch_name"], values["thickness"],
                values["both_sides"],
                values["reverse_thickness"],
                values["reverse_material"],
                values["draft_angle"],
                values["draft_outward"],
                values["normal_to_sketch"],
                values["draft_from_wall"],
                values["feature_name"],
                values["auto_verify"], values["unit"]))

ServerRoutingTests.test_create_rib = test_create_rib

def test_apply_draft(self):
    values = {key: "sentinel:" + key for key in ["angle","neutral_plane","neutral_plane_ray","face_names","face_rays","reverse","edge_draft","feature_name","auto_verify","unit"]}
    self.check_route("apply_draft", "apply_draft", values, expected(values["angle"], values["neutral_plane"],
                values["neutral_plane_ray"],
                values["face_names"], values["face_rays"],
                values["reverse"],
                values["edge_draft"],
                values["feature_name"],
                values["auto_verify"], values["unit"]))

ServerRoutingTests.test_apply_draft = test_apply_draft

def test_simple_hole(self):
    values = {key: "sentinel:" + key for key in ["diameter","depth","through_all","face_name","face_ray","reverse","feature_name","auto_verify","unit"]}
    self.check_route("simple_hole", "simple_hole", values, expected(values["diameter"], values["depth"],
                values["through_all"],
                values["face_name"], values["face_ray"],
                values["reverse"],
                values["feature_name"],
                values["auto_verify"], values["unit"]))

ServerRoutingTests.test_simple_hole = test_simple_hole

def test_hole_wizard(self):
    values = {key: "sentinel:" + key for key in ["hole_type","size","end_type","standard_index","fastener_type_index","diameter","depth","face_name","face_ray","sketch_name","thread_class","reverse","feature_name","auto_verify","unit"]}
    self.check_route("hole_wizard", "hole_wizard", values, expected(values["hole_type"], values["size"],
                values["end_type"],
                values["standard_index"],
                values["fastener_type_index"],
                values["diameter"], values["depth"],
                values["face_name"], values["face_ray"],
                values["sketch_name"],
                values["thread_class"],
                values["reverse"],
                values["feature_name"],
                values["auto_verify"], values["unit"]))

ServerRoutingTests.test_hole_wizard = test_hole_wizard

def test_insert_component(self):
    values = {key: "sentinel:" + key for key in ["path","x","y","z","configuration","unit","fix"]}
    self.check_route("insert_component", "insert_component", values, expected(values["path"], values["x"],
                values["y"], values["z"],
                values["configuration"], values["unit"],
                values["fix"]))

ServerRoutingTests.test_insert_component = test_insert_component

def test_list_components(self):
    values = {key: "sentinel:" + key for key in ["top_level_only"]}
    self.check_route("list_components", "list_components", values, expected(values["top_level_only"]))

ServerRoutingTests.test_list_components = test_list_components

def test_set_component_fixed(self):
    values = {key: "sentinel:" + key for key in ["name","fixed"]}
    self.check_route("set_component_fixed", "set_component_fixed", values, expected(values["name"], values["fixed"]))

ServerRoutingTests.test_set_component_fixed = test_set_component_fixed

def test_add_mate(self):
    values = {key: "sentinel:" + key for key in ["entity1","entity2","mate_type","alignment","distance","angle","flip","lock_rotation","unit","name"]}
    self.check_route("add_mate", "add_mate", values, expected(values["entity1"], values["entity2"],
                values["mate_type"],
                values["alignment"],
                values["distance"], values["angle"],
                values["flip"],
                values["lock_rotation"],
                values["unit"], values["name"]))

ServerRoutingTests.test_add_mate = test_add_mate

def test_list_mates(self):
    values = {key: "sentinel:" + key for key in []}
    self.check_route("list_mates", "list_mates", values, expected())

ServerRoutingTests.test_list_mates = test_list_mates

def test_delete_mate(self):
    values = {key: "sentinel:" + key for key in ["name"]}
    self.check_route("delete_mate", "delete_mate", values, expected(values["name"]))

ServerRoutingTests.test_delete_mate = test_delete_mate

def test_check_assembly_interference(self):
    values = {key: "sentinel:" + key for key in ["coincident_is_interference","unit"]}
    self.check_route("check_assembly_interference", "check_assembly_interference", values, expected(values["coincident_is_interference"],
                values["unit"]))

ServerRoutingTests.test_check_assembly_interference = test_check_assembly_interference

def test_create_new_drawing(self):
    values = {key: "sentinel:" + key for key in ["paper_size","width","height","scale_numerator","scale_denominator","first_angle","sheet_format","unit"]}
    self.check_route("create_new_drawing", "create_new_drawing", values, expected(values["paper_size"], values["width"],
                values["height"], values["scale_numerator"],
                values["scale_denominator"],
                values["first_angle"],
                values["sheet_format"], values["unit"]))

ServerRoutingTests.test_create_new_drawing = test_create_new_drawing

def test_add_sheet(self):
    values = {key: "sentinel:" + key for key in ["name","paper_size","width","height","scale_numerator","scale_denominator","first_angle","sheet_format","unit"]}
    self.check_route("add_sheet", "add_sheet", values, expected(values["name"], values["paper_size"],
                values["width"], values["height"],
                values["scale_numerator"],
                values["scale_denominator"],
                values["first_angle"],
                values["sheet_format"], values["unit"]))

ServerRoutingTests.test_add_sheet = test_add_sheet

def test_list_sheets(self):
    values = {key: "sentinel:" + key for key in []}
    self.check_route("list_sheets", "list_sheets", values, expected())

ServerRoutingTests.test_list_sheets = test_list_sheets

def test_activate_sheet(self):
    values = {key: "sentinel:" + key for key in ["name"]}
    self.check_route("activate_sheet", "activate_sheet", values, expected(values["name"]))

ServerRoutingTests.test_activate_sheet = test_activate_sheet

def test_insert_standard_views(self):
    values = {key: "sentinel:" + key for key in ["model_path","first_angle"]}
    self.check_route("insert_standard_views", "insert_standard_views", values, expected(values["model_path"],
                values["first_angle"]))

ServerRoutingTests.test_insert_standard_views = test_insert_standard_views

def test_insert_section_view(self):
    values = {key: "sentinel:" + key for key in ["parent_view","line_start","line_end","x","y","label","section_depth","unit"]}
    self.check_route("insert_section_view", "insert_section_view", values, expected(values["parent_view"], values["line_start"],
                values["line_end"], values["x"],
                values["y"], values["label"],
                values["section_depth"], values["unit"]))

ServerRoutingTests.test_insert_section_view = test_insert_section_view

def test_insert_detail_view(self):
    values = {key: "sentinel:" + key for key in ["parent_view","center","radius","x","y","label","style","scale_numerator","scale_denominator","full_outline","unit"]}
    self.check_route("insert_detail_view", "insert_detail_view", values, expected(values["parent_view"], values["center"],
                values["radius"], values["x"],
                values["y"], values["label"],
                values["style"],
                values["scale_numerator"],
                values["scale_denominator"],
                values["full_outline"], values["unit"]))

ServerRoutingTests.test_insert_detail_view = test_insert_detail_view

def test_list_drawing_views(self):
    values = {key: "sentinel:" + key for key in ["current_sheet_only"]}
    self.check_route("list_drawing_views", "list_drawing_views", values, expected(values["current_sheet_only"]))

ServerRoutingTests.test_list_drawing_views = test_list_drawing_views

def test_set_view_scale(self):
    values = {key: "sentinel:" + key for key in ["view_name","numerator","denominator"]}
    self.check_route("set_view_scale", "set_view_scale", values, expected(values["view_name"], values["numerator"],
                values["denominator"]))

ServerRoutingTests.test_set_view_scale = test_set_view_scale

def test_insert_model_annotations(self):
    values = {key: "sentinel:" + key for key in ["types","all_views","duplicate_dimensions","hidden_feature_dimensions","use_sketch_placement"]}
    self.check_route("insert_model_annotations", "insert_model_annotations", values, expected(values["types"], values["all_views"],
                values["duplicate_dimensions"],
                values["hidden_feature_dimensions"],
                values["use_sketch_placement"]))

ServerRoutingTests.test_insert_model_annotations = test_insert_model_annotations

def test_insert_bom_table(self):
    values = {key: "sentinel:" + key for key in ["view_name","bom_type","x","y","configuration","template","detailed_cut_list","unit"]}
    self.check_route("insert_bom_table", "insert_bom_table", values, expected(values["view_name"],
                values["bom_type"],
                values["x"], values["y"],
                values["configuration"], values["template"],
                values["detailed_cut_list"],
                values["unit"]))

ServerRoutingTests.test_insert_bom_table = test_insert_bom_table

def test_add_drawing_dimension(self):
    values = {key: "sentinel:" + key for key in ["entities","x","y","dimension_type","view_name","unit"]}
    self.check_route("add_drawing_dimension", "add_drawing_dimension", values, expected(values["entities"], values["x"],
                values["y"],
                values["dimension_type"],
                values["view_name"], values["unit"]))

ServerRoutingTests.test_add_drawing_dimension = test_add_drawing_dimension

def test_insert_drawing_note(self):
    values = {key: "sentinel:" + key for key in ["text","x","y","leader_point","leader_select_type","view_name","unit"]}
    self.check_route("insert_drawing_note", "insert_drawing_note", values, expected(values["text"], values["x"],
                values["y"], values["leader_point"],
                values["leader_select_type"],
                values["view_name"], values["unit"]))

ServerRoutingTests.test_insert_drawing_note = test_insert_drawing_note

def test_insert_balloons(self):
    values = {key: "sentinel:" + key for key in ["view_name","layout","style","size","upper_text_content","upper_text","lower_text_content","lower_text","ignore_multiple"]}
    self.check_route("insert_balloons", "insert_balloons", values, expected(values["view_name"],
                values["layout"],
                values["style"],
                values["size"],
                values["upper_text_content"],
                values["upper_text"],
                values["lower_text_content"],
                values["lower_text"],
                values["ignore_multiple"]))

ServerRoutingTests.test_insert_balloons = test_insert_balloons

def test_insert_center_marks(self):
    values = {key: "sentinel:" + key for key in ["points","view_name","style","propagate","unit"]}
    self.check_route("insert_center_marks", "insert_center_marks", values, expected(values["points"], values["view_name"],
                values["style"],
                values["propagate"], values["unit"]))

ServerRoutingTests.test_insert_center_marks = test_insert_center_marks

def test_list_drawing_annotations(self):
    values = {key: "sentinel:" + key for key in ["view_name","annotation_type"]}
    self.check_route("list_drawing_annotations", "list_drawing_annotations", values, expected(values["view_name"], values["annotation_type"]))

ServerRoutingTests.test_list_drawing_annotations = test_list_drawing_annotations

def test_delete_component(self):
    values = {key: "sentinel:" + key for key in ["name","delete_children","dry_run"]}
    self.check_route("delete_component", "delete_component", values, expected(values["name"],
                values["delete_children"],
                values["dry_run"]))

ServerRoutingTests.test_delete_component = test_delete_component

def test_replace_component(self):
    values = {key: "sentinel:" + key for key in ["name","path","configuration","all_instances","reattach_mates"]}
    self.check_route("replace_component", "replace_component", values, expected(values["name"], values["path"],
                values["configuration"],
                values["all_instances"],
                values["reattach_mates"]))

ServerRoutingTests.test_replace_component = test_replace_component

def test_set_component_suppression(self):
    values = {key: "sentinel:" + key for key in ["name","state"]}
    self.check_route("set_component_suppression", "set_component_suppression", values, expected(values["name"], values["state"]))

ServerRoutingTests.test_set_component_suppression = test_set_component_suppression

def test_pattern_components(self):
    values = {key: "sentinel:" + key for key in ["components","pattern_type","count","spacing","direction_entity","direction_edge_ray","reverse","count2","spacing2","direction2_entity","direction2_edge_ray","reverse2","equal_spacing","feature_name","unit"]}
    self.check_route("pattern_components", "pattern_components", values, expected(values["components"],
                values["pattern_type"],
                values["count"], values["spacing"],
                values["direction_entity"],
                values["direction_edge_ray"],
                values["reverse"],
                values["count2"], values["spacing2"],
                values["direction2_entity"],
                values["direction2_edge_ray"],
                values["reverse2"],
                values["equal_spacing"],
                values["feature_name"], values["unit"]))

ServerRoutingTests.test_pattern_components = test_pattern_components

def test_explode_assembly(self):
    values = {key: "sentinel:" + key for key in ["configuration"]}
    self.check_route("explode_assembly", "explode_assembly", values, expected(values["configuration"]))

ServerRoutingTests.test_explode_assembly = test_explode_assembly

def test_show_exploded(self):
    values = {key: "sentinel:" + key for key in ["show","name"]}
    self.check_route("show_exploded", "show_exploded", values, expected(values["show"], values["name"]))

ServerRoutingTests.test_show_exploded = test_show_exploded

def test_list_exploded_views(self):
    values = {key: "sentinel:" + key for key in ["configuration"]}
    self.check_route("list_exploded_views", "list_exploded_views", values, expected(values["configuration"]))

ServerRoutingTests.test_list_exploded_views = test_list_exploded_views

def test_create_base_flange(self):
    values = {key: "sentinel:" + key for key in ["thickness","bend_radius","depth","sketch","direction","reverse_direction","relief_type","relief_ratio","merge","feature_name","auto_verify","unit"]}
    self.check_route("create_base_flange", "create_base_flange", values, expected(values["thickness"],
                values["bend_radius"],
                values["depth"],
                values["sketch"],
                values["direction"],
                values["reverse_direction"],
                values["relief_type"],
                values["relief_ratio"],
                values["merge"],
                values["feature_name"],
                values["auto_verify"],
                values["unit"]))

ServerRoutingTests.test_create_base_flange = test_create_base_flange

def test_convert_to_sheet_metal(self):
    values = {key: "sentinel:" + key for key in ["thickness","fixed_face","bend_radius","gap","bend_edges","relief_type","relief_ratio","overlap","overlap_ratio","reverse_thickness","keep_body","feature_name","auto_verify","unit"]}
    self.check_route("convert_to_sheet_metal", "convert_to_sheet_metal", values, expected(values["thickness"],
                values["fixed_face"],
                values["bend_radius"],
                values["gap"],
                values["bend_edges"],
                values["relief_type"],
                values["relief_ratio"],
                values["overlap"],
                values["overlap_ratio"],
                values["reverse_thickness"],
                values["keep_body"],
                values["feature_name"],
                values["auto_verify"],
                values["unit"]))

ServerRoutingTests.test_convert_to_sheet_metal = test_convert_to_sheet_metal

def test_create_edge_flange(self):
    values = {key: "sentinel:" + key for key in ["edges","length","angle","position","bend_radius","length_from","flip","offset","trim_side_bends","relief_type","relief_ratio","feature_name","auto_verify","unit"]}
    self.check_route("create_edge_flange", "create_edge_flange", values, expected(values["edges"],
                values["length"],
                values["angle"],
                values["position"],
                values["bend_radius"],
                values["length_from"],
                values["flip"],
                values["offset"],
                values["trim_side_bends"],
                values["relief_type"],
                values["relief_ratio"],
                values["feature_name"],
                values["auto_verify"],
                values["unit"]))

ServerRoutingTests.test_create_edge_flange = test_create_edge_flange

def test_set_flat_pattern(self):
    values = {key: "sentinel:" + key for key in ["flatten"]}
    self.check_route("set_flat_pattern", "set_flat_pattern", values, expected(values["flatten"]))

ServerRoutingTests.test_set_flat_pattern = test_set_flat_pattern

def test_export_flat_pattern(self):
    values = {key: "sentinel:" + key for key in ["filepath","remove_bends","overwrite"]}
    self.check_route("export_flat_pattern", "export_flat_pattern", values, expected(values["filepath"],
                values["remove_bends"],
                values["overwrite"]))

ServerRoutingTests.test_export_flat_pattern = test_export_flat_pattern

def test_get_sheet_metal_info(self):
    values = {key: "sentinel:" + key for key in ["unit"]}
    self.check_route("get_sheet_metal_info", "get_sheet_metal_info", values, expected(values["unit"]))

ServerRoutingTests.test_get_sheet_metal_info = test_get_sheet_metal_info

def test_search_documents(self):
    values = {key: "sentinel:" + key for key in ["directory","pattern","doc_types","recursive","limit"]}
    self.check_route("search_documents", "search_documents", values, expected(values["directory"],
                values["pattern"],
                values["doc_types"],
                values["recursive"],
                values["limit"]))

ServerRoutingTests.test_search_documents = test_search_documents

def test_list_document_references(self):
    values = {key: "sentinel:" + key for key in ["filepath"]}
    self.check_route("list_document_references", "list_document_references", values, expected(values["filepath"]))

ServerRoutingTests.test_list_document_references = test_list_document_references

def test_find_where_used(self):
    values = {key: "sentinel:" + key for key in ["filepath","directory","recursive","include_drawings","limit"]}
    self.check_route("find_where_used", "find_where_used", values, expected(values["filepath"],
                values["directory"],
                values["recursive"],
                values["include_drawings"],
                values["limit"]))

ServerRoutingTests.test_find_where_used = test_find_where_used

def test_export_manufacturing_package(self):
    values = {key: "sentinel:" + key for key in ["output_dir","formats","include_drawings","per_sheet_pdf","include_assembly","overwrite","unit"]}
    self.check_route("export_manufacturing_package", "export_manufacturing_package", values, expected(values["output_dir"],
                values["formats"],
                values["include_drawings"],
                values["per_sheet_pdf"],
                values["include_assembly"],
                values["overwrite"],
                values["unit"]))

ServerRoutingTests.test_export_manufacturing_package = test_export_manufacturing_package

def test_probe_ray(self):
    values = {key: "sentinel:" + key for key in ["origin","direction","sel_type","radius","unit"]}
    self.check_route("probe_ray", "probe_ray", values, expected(values["origin"], values["direction"],
                values["sel_type"],
                values["radius"], values["unit"]))

ServerRoutingTests.test_probe_ray = test_probe_ray

def test_probe_rays(self):
    values = {key: "sentinel:" + key for key in ["rays","sel_type","radius","unit"]}
    self.check_route("probe_rays", "probe_rays", values, expected(values["rays"], values["sel_type"],
                values["radius"], values["unit"]))

ServerRoutingTests.test_probe_rays = test_probe_rays

def test_select_face_by_ray(self):
    values = {key: "sentinel:" + key for key in ["origin","direction","mark","append","radius","unit"]}
    self.check_route("select_face_by_ray", "select_face_by_ray", values, expected(values["origin"], values["direction"],
                values["mark"], values["append"],
                values["radius"], values["unit"]))

ServerRoutingTests.test_select_face_by_ray = test_select_face_by_ray

def test_probe_section(self):
    values = {key: "sentinel:" + key for key in ["axis","value","origin","n_rays","angle_start","angle_end","sel_type","radius","unit"]}
    self.check_route("probe_section", "probe_section", values, expected(axis=values["axis"],
                value=values["value"],
                origin=values["origin"],
                n_rays=values["n_rays"],
                angle_start=values["angle_start"],
                angle_end=values["angle_end"],
                sel_type=values["sel_type"],
                radius=values["radius"],
                unit=values["unit"]))

ServerRoutingTests.test_probe_section = test_probe_section

def test_take_screenshot(self):
    values = {key: "sentinel:" + key for key in ["path","orientation","view_direction","up_direction","zoom_to_fit","zoom_to_bodies","zoom_bbox","width","height","compress","full_window","unit"]}
    self.check_route("take_screenshot", "take_screenshot", values, expected(path=values["path"],
                orientation=values["orientation"],
                view_direction=values["view_direction"],
                up_direction=values["up_direction"],
                zoom_to_fit=values["zoom_to_fit"],
                zoom_to_bodies=values["zoom_to_bodies"],
                zoom_bbox=values["zoom_bbox"],
                width=values["width"], height=values["height"],
                compress=values["compress"],
                full_window=values["full_window"],
                unit=values["unit"]))

ServerRoutingTests.test_take_screenshot = test_take_screenshot

def test_section_screenshot(self):
    values = {key: "sentinel:" + key for key in ["path","plane","offset","flip","orientation","view_direction","up_direction","zoom_to_bodies","zoom_bbox","zoom_to_fit","keep_section","width","height","compress","unit"]}
    self.check_route("section_screenshot", "section_screenshot", values, expected(path=values["path"],
                plane=values["plane"],
                offset=values["offset"],
                flip=values["flip"],
                orientation=values["orientation"],
                view_direction=values["view_direction"],
                up_direction=values["up_direction"],
                zoom_to_bodies=values["zoom_to_bodies"],
                zoom_bbox=values["zoom_bbox"],
                zoom_to_fit=values["zoom_to_fit"],
                keep_section=values["keep_section"],
                width=values["width"], height=values["height"],
                compress=values["compress"],
                unit=values["unit"]))

ServerRoutingTests.test_section_screenshot = test_section_screenshot

def test_zoom_to(self):
    values = {key: "sentinel:" + key for key in ["bodies","feature","bbox","margin","unit"]}
    self.check_route("zoom_to", "zoom_to", values, expected(bodies=values["bodies"],
                feature=values["feature"],
                bbox=values["bbox"],
                margin=values["margin"],
                unit=values["unit"]))

ServerRoutingTests.test_zoom_to = test_zoom_to

def test_normal_to_sketch(self):
    values = {key: "sentinel:" + key for key in ["zoom_to_fit","angular_tolerance_deg","prefer_native"]}
    self.check_route("normal_to_sketch", "orient_normal_to_active_sketch", values, expected(zoom_to_fit=values["zoom_to_fit"],
                angular_tolerance_deg=values["angular_tolerance_deg"],
                prefer_native=values["prefer_native"]))

ServerRoutingTests.test_normal_to_sketch = test_normal_to_sketch

def test_set_view_orientation(self):
    values = {key: "sentinel:" + key for key in ["orientation","view_direction","up_direction","zoom_to_fit"]}
    self.check_route("set_view_orientation", "set_view_orientation", values, expected(orientation=values["orientation"],
                view_direction=values["view_direction"],
                up_direction=values["up_direction"],
                zoom_to_fit=values["zoom_to_fit"]))

ServerRoutingTests.test_set_view_orientation = test_set_view_orientation
