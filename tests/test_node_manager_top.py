# -*- coding: utf-8 -*-

import unittest

try:
    import hou
except Exception:
    hou = None

from core.node_manager import NodeManager
from core.wedge_manager import WedgeManager


@unittest.skipIf(hou is None, "Houdini hou module is unavailable")
class NodeManagerTopTests(unittest.TestCase):
    def test_full_abc_node_path_is_independent_from_group_nodes(self):
        manager = NodeManager({
            "alembic_node": "/obj/full_abc",
            "abc_groups": {
                "collision": {"alembic": "/obj/collision_abc"},
                "cloth": {"alembic": "/obj/cloth_abc"},
                "output": {"alembic": "/obj/output_abc"}
            }
        })

        self.assertEqual(manager.get_full_abc_node_path(), "/obj/full_abc")
        self.assertEqual(
            manager.get_abc_group_node_path("collision"),
            "/obj/collision_abc"
        )

    def test_scene_role_binding_recovers_renamed_entry_nodes(self):
        obj = hou.node("/obj")
        geo = obj.createNode("geo", "cloth_tool_role_binding_test_geo")
        try:
            full_abc = geo.createNode("null", "full_abc")
            collision_abc = geo.createNode("null", "collision_abc")
            cloth_abc = geo.createNode("null", "cloth_abc")
            output_abc = geo.createNode("null", "output_abc")
            cloth_root = geo.createNode("null", "cloth_root")
            warp_output = geo.createNode("null", "warp_output")
            vellum_output = geo.createNode("null", "vellum_output")
            manager = NodeManager({
                "alembic_node": full_abc.path(),
                "alembic_display": full_abc.path(),
                "cloth_parts_root": cloth_root.path(),
                "warp_output_source": warp_output.path(),
                "warp_dynamic_source": vellum_output.path(),
                "abc_groups": {
                    "collision": {
                        "alembic": collision_abc.path(),
                        "display": collision_abc.path(),
                    },
                    "cloth": {
                        "alembic": cloth_abc.path(),
                        "display": cloth_abc.path(),
                    },
                    "output": {
                        "alembic": output_abc.path(),
                        "display": output_abc.path(),
                    },
                },
            })

            bound = manager.bind_scene_node_roles()
            self.assertIn("full_abc", bound["bound"])
            self.assertIn("cloth_parts_root", bound["bound"])
            self.assertIn("full_abc", manager._node_roles(full_abc))
            self.assertIn("full_abc_display", manager._node_roles(full_abc))
            self.assertTrue(manager.has_scene_role_bindings())

            full_abc.setName("full_abc_moved", unique_name=True)
            cloth_root.setName("cloth_root_moved", unique_name=True)
            manager.node_config["alembic_node"] = "/obj/missing_full_abc"
            manager.node_config["alembic_display"] = "/obj/missing_full_abc_display"
            manager.node_config["cloth_parts_root"] = "/obj/missing_cloth_root"

            located = manager.auto_locate_scene_nodes()
            self.assertEqual(manager.node_config["alembic_node"], full_abc.path())
            self.assertEqual(manager.node_config["alembic_display"], full_abc.path())
            self.assertEqual(manager.node_config["cloth_parts_root"], cloth_root.path())
            self.assertIn("full_abc", located["updated"])
            self.assertIn("cloth_parts_root", located["updated"])
        finally:
            geo.destroy()

    def test_scene_sync_does_not_create_missing_cloth_root(self):
        obj = hou.node("/obj")
        geo = obj.createNode("geo", "cloth_tool_no_implicit_root_test_geo")
        try:
            missing_root_path = geo.path() + "/not_created_by_sync"
            manager = NodeManager({"cloth_parts_root": missing_root_path})
            self.assertEqual(manager.sync_existing_part_nodes_from_scene(), {})
            self.assertIsNone(hou.node(missing_root_path))
        finally:
            geo.destroy()

    def test_abc_display_node_prefers_display_path(self):
        manager = NodeManager({
            "alembic_node": "/obj/full_abc",
            "alembic_display": "/obj/display_full_abc",
            "abc_groups": {
                "collision": {
                    "alembic": "/obj/collision_abc",
                    "display": "/obj/display_collision"
                },
                "cloth": {"alembic": "/obj/cloth_abc"}
            }
        })

        self.assertEqual(
            manager.get_abc_group_display_node_path("collision"),
            "/obj/display_collision"
        )
        self.assertEqual(
            manager.get_abc_group_display_node_path("cloth"),
            "/obj/cloth_abc"
        )
        self.assertEqual(
            manager.get_full_abc_display_node_path(),
            "/obj/display_full_abc"
        )

    def test_abc_file_path_and_basename_object_path_are_read_from_scene(self):
        obj = hou.node("/obj")
        geo = obj.createNode("geo", "cloth_tool_abc_read_test_geo")
        try:
            abc = geo.createNode("alembic", "abc_source")
            abc.parm("fileName").set("Z:/show/cache/cloth.abc")
            abc.parm("objectPath").set("coat_body")
            manager = NodeManager({
                "alembic_node": abc.path(),
                "abc_groups": {
                    "cloth": {
                        "alembic": abc.path(),
                        "file_parm": "fileName",
                        "object_path_parm": "objectPath"
                    }
                }
            })

            self.assertEqual(manager.get_abc_file_path(), "Z:/show/cache/cloth.abc")
            self.assertEqual(
                manager.get_abc_group_object_paths(
                    "cloth",
                    ["/char/coat_body", "/char/pants_body"]
                ),
                ["/char/coat_body"]
            )
        finally:
            geo.destroy()

    def test_part_display_node_prefers_same_named_null_after_blast(self):
        obj = hou.node("/obj")
        geo = obj.createNode("geo", "cloth_tool_display_test_geo")
        try:
            blast = geo.createNode("blast", "part_blast")
            manager = NodeManager({
                "parts": {
                    "coat": {
                        "blast": blast.path(),
                        "blast_group_parm": "group"
                    }
                }
            })

            display_path = manager.get_part_display_node_path("coat")
            display_node = hou.node(display_path)
            self.assertIsNotNone(display_node)
            self.assertEqual(display_node.type().name(), "null")
            self.assertEqual(display_node.name(), "null_coat")
            self.assertEqual(display_node.input(0), blast)
            self.assertEqual(
                manager.node_config["parts"]["coat"]["display_null"],
                display_node.path()
            )
        finally:
            geo.destroy()

    def test_empty_part_blast_group_uses_wildcard(self):
        obj = hou.node("/obj")
        geo = obj.createNode("geo", "cloth_tool_empty_part_blast_test_geo")
        try:
            root = geo.createNode("null", "out_cloth")
            manager = NodeManager({
                "cloth_parts_root": root.path(),
                "parts": {
                    "coat": {
                        "blast": "",
                        "display_null": "",
                        "blast_group_parm": "group"
                    }
                }
            })
            manager.sync_part_nodes("coat", [])
            blast = hou.node(manager.node_config["parts"]["coat"]["blast"])
            self.assertEqual(blast.parm("group").eval(), "*")
        finally:
            geo.destroy()

    def test_isolate_preview_creates_temporary_blast_and_null(self):
        obj = hou.node("/obj")
        geo = obj.createNode("geo", "cloth_tool_iso_preview_test_geo")
        try:
            source = geo.createNode("null", "cloth_display")
            manager = NodeManager({})
            preview_path = manager.display_isolate_preview(
                source.path(),
                ["/char/coat/body", "/char/coat/sleeve"],
                "cloth"
            )
            blast = geo.node("blast_iso_cloth")
            preview = geo.node("null_iso_cloth")
            self.assertEqual(preview_path, preview.path())
            self.assertIsNotNone(blast)
            self.assertIsNotNone(preview)
            self.assertEqual(blast.input(0), source)
            self.assertEqual(preview.input(0), blast)
            self.assertEqual(blast.parm("group").eval(), "body sleeve")
            self.assertEqual(blast.parm("negate").eval(), 1)
        finally:
            geo.destroy()

    def test_part_blast_and_display_null_can_be_created_from_root(self):
        obj = hou.node("/obj")
        geo = obj.createNode("geo", "cloth_tool_root_display_test_geo")
        try:
            root = geo.createNode("null", "out_cloth")
            manager = NodeManager({
                "cloth_parts_root": root.path(),
                "parts": {
                    "coat": {
                        "blast": "",
                        "display_null": "",
                        "blast_group_parm": "group"
                    }
                }
            })

            self.assertTrue(manager.sync_part_nodes("coat", ["/coat_body"])["blast"])
            blast = hou.node(manager.node_config["parts"]["coat"]["blast"])
            display_null = hou.node(manager.node_config["parts"]["coat"]["display_null"])
            self.assertIsNotNone(blast)
            self.assertIsNotNone(display_null)
            self.assertEqual(blast.name(), "blast_coat")
            self.assertEqual(display_null.name(), "null_coat")
            self.assertEqual(blast.input(0), root)
            self.assertEqual(blast.parm("negate").eval(), 1)
            self.assertEqual(display_null.input(0), blast)
            attribute_wrangle = hou.node(manager.node_config["parts"]["coat"]["attribute_wrangle"])
            attribute_paint = hou.node(manager.node_config["parts"]["coat"]["attribute_paint"])
            primitive_group = hou.node(manager.node_config["parts"]["coat"]["primitive_group"])
            constraint_group = hou.node(manager.node_config["parts"]["coat"]["constraint_group"])
            self.assertIsNotNone(attribute_wrangle)
            self.assertIsNotNone(attribute_paint)
            self.assertIsNotNone(primitive_group)
            self.assertIsNotNone(constraint_group)
            self.assertEqual(attribute_wrangle.name(), "attribwrangle_coat")
            self.assertEqual(attribute_paint.name(), "attribpaint_coat")
            self.assertEqual(primitive_group.name(), "primitive_coat")
            self.assertEqual(constraint_group.name(), "point_constraint_coat")
            self.assertEqual(primitive_group.input(0), display_null)
            self.assertEqual(constraint_group.input(0), primitive_group)
            self.assertEqual(attribute_wrangle.input(0), constraint_group)
            self.assertEqual(attribute_paint.input(0), attribute_wrangle)
            self.assertEqual(primitive_group.parm("groupname").eval(), "yifu_coat")
            self.assertEqual(primitive_group.parm("basegroup").eval(), "")
            self.assertEqual(primitive_group.parm("grouptype").evalAsString(), "primitive")
            self.assertEqual(
                manager._group_parm_geometry_type(primitive_group),
                hou.geometryType.Primitives
            )
            self.assertEqual(constraint_group.parm("groupname").eval(), "pin_coat")
            self.assertEqual(constraint_group.parm("basegroup").eval(), "")
            self.assertEqual(constraint_group.parm("grouptype").evalAsString(), "point")
            self.assertEqual(
                manager._group_parm_geometry_type(constraint_group),
                hou.geometryType.Points
            )
            constraint_group.parm("basegroup").set("0 1 2")
            manager.ensure_part_flow_nodes("coat")
            self.assertEqual(constraint_group.parm("basegroup").eval(), "0 1 2")
            self.assertEqual(attribute_wrangle.parm("group").eval(), "pin_coat")
            self.assertEqual(attribute_paint.parm("attribname1").eval(), "gluecoat")
            flow = manager.ensure_part_flow_nodes("coat")
            vlp_trans = flow["vlp_trans"]
            time_blend = flow["time_blend"]
            point_velocity = flow["point_velocity"]
            vellumcloth = flow["vellumcloth"]
            attach = flow["vellumconstraint_attach"]
            pin = flow["vellumconstraint_pin"]
            vellumpack = flow["vellumpack"]
            self.assertIsNotNone(vlp_trans)
            self.assertIsNotNone(time_blend)
            self.assertIsNotNone(point_velocity)
            self.assertIsNotNone(vellumcloth)
            self.assertIsNotNone(attach)
            self.assertIsNotNone(pin)
            self.assertIsNotNone(vellumpack)
            self.assertEqual(vlp_trans.name(), "vlp_trans_coat")
            self.assertEqual(time_blend.name(), "retime_coat")
            self.assertEqual(time_blend.type().name().split("::", 1)[0], "retime")
            self.assertEqual(point_velocity.name(), "pointvelocity_coat")
            self.assertEqual(vellumcloth.name(), "vellumcloth_coat")
            self.assertEqual(attach.name(), "vellumconstraint_attachtogeometry_coat")
            self.assertEqual(pin.name(), "vellumconstraint_pintotarget_coat")
            self.assertEqual(vellumpack.name(), "vellumpack_coat")
            self.assertEqual(vlp_trans.input(0), attribute_paint)
            self.assertEqual(time_blend.input(0), vlp_trans)
            self.assertEqual(point_velocity.input(0), time_blend)
            self.assertEqual(vellumcloth.input(0), point_velocity)
            self.assertEqual(attach.input(0), vellumcloth)
            self.assertEqual(attach.input(1), vellumcloth)
            self.assertEqual(pin.input(0), attach)
            self.assertEqual(pin.input(1), attach)
            self.assertEqual(vellumpack.input(0), pin)
            self.assertEqual(vellumpack.input(1), pin)
            self.assertEqual(time_blend.parm("evalmode").evalAsString(), "shift")
            self.assertEqual(time_blend.parm("inputrangex").expression(), "$FSTART")
            self.assertEqual(time_blend.parm("inputrangey").expression(), "$FEND")
            self.assertEqual(vellumcloth.parm("constrainttype").evalAsString(), "cloth")
            self.assertEqual(attach.parm("constrainttype").evalAsString(), "attach")
            self.assertEqual(pin.parm("constrainttype").evalAsString(), "pin")
            self.assertEqual(vellumcloth.parm("group").eval(), "yifu_coat")
            self.assertEqual(vellumcloth.parm("grouptype").evalAsString(), "prims")
            self.assertEqual(vellumcloth.parm("pingroup").eval(), "")
            self.assertEqual(attach.parm("group").eval(), "pin_coat")
            self.assertEqual(attach.parm("grouptype").evalAsString(), "points")
            self.assertEqual(pin.parm("group").eval(), "yifu_coat")
            self.assertEqual(pin.parm("grouptype").evalAsString(), "prims")
            self.assertEqual(pin.parm("matchanimation").eval(), 1)
            self.assertEqual(pin.parm("stretchstiffnessscalemode").evalAsString(), "attrib")
            self.assertEqual(pin.parm("stretchstiffnessattrib").eval(), "gluecoat")
            if time_blend.parm("firstframe") is not None:
                self.assertEqual(time_blend.parm("firstframe").expression(), "$FSTART")
            if time_blend.parm("lastframe") is not None:
                self.assertEqual(time_blend.parm("lastframe").expression(), "$FEND")
        finally:
            geo.destroy()

    def test_abc_object_path_uses_compact_parent_paths_but_part_blast_uses_basename(self):
        obj = hou.node("/obj")
        geo = obj.createNode("geo", "cloth_tool_compact_object_path_test_geo")
        try:
            abc = geo.createNode("alembic", "cloth_abc")
            root = geo.createNode("null", "out_cloth")
            manager = NodeManager({
                "cloth_parts_root": root.path(),
                "abc_groups": {
                    "cloth": {
                        "alembic": abc.path(),
                        "object_path_parm": "objectPath"
                    }
                },
                "parts": {
                    "coat": {
                        "blast": "",
                        "display_null": "",
                        "blast_group_parm": "group"
                    }
                }
            })
            all_objects = [
                "/char/coat/body",
                "/char/coat/sleeve",
                "/char/pants/leg",
                "/char/pants/belt",
            ]

            self.assertTrue(manager.set_abc_group_object_paths(
                "cloth",
                ["/char/coat/body", "/char/coat/sleeve"],
                all_objects=all_objects
            ))
            self.assertEqual(abc.parm("objectPath").eval(), "/char/coat")
            self.assertEqual(
                manager.get_abc_group_object_paths("cloth", all_objects),
                ["/char/coat/body", "/char/coat/sleeve"]
            )

            manager.sync_part_nodes(
                "coat",
                ["/char/coat/body", "/char/coat/sleeve"]
            )
            blast = hou.node(manager.node_config["parts"]["coat"]["blast"])
            self.assertEqual(blast.parm("group").eval(), "body sleeve")
            self.assertEqual(
                manager._resolve_path_expression(
                    blast.parm("group").eval(),
                    all_objects,
                    True
                ),
                ["/char/coat/body", "/char/coat/sleeve"]
            )

            manager.sync_part_nodes(
                "coat",
                ["/char/coat/body"]
            )
            self.assertEqual(blast.parm("group").eval(), "body")
            self.assertEqual(
                manager._resolve_path_expression(
                    blast.parm("group").eval(),
                    all_objects,
                    True
                ),
                ["/char/coat/body"]
            )
        finally:
            geo.destroy()

    def test_part_root_can_be_created_and_flow_is_boxed(self):
        obj = hou.node("/obj")
        geo = obj.createNode("geo", "cloth_tool_root_box_test_geo")
        try:
            root_path = geo.path() + "/cloth_out"
            manager = NodeManager({
                "cloth_parts_root": root_path,
                "parts": {
                    "coat": {
                        "blast": "",
                        "display_null": "",
                        "blast_group_parm": "group"
                    }
                }
            })

            flow_nodes = manager.ensure_part_flow_nodes("coat")
            root = hou.node(root_path)
            blast = hou.node(manager.node_config["parts"]["coat"]["blast"])
            box = manager.ensure_part_network_box("coat")
            self.assertIsNotNone(root)
            self.assertEqual(root.type().name(), "null")
            self.assertIsNotNone(blast)
            self.assertEqual(blast.input(0), root)
            self.assertIsNotNone(flow_nodes.get("vellumpack"))
            self.assertIsNotNone(box)
            box_items = list(box.items())
            self.assertIn(blast, box_items)
            self.assertIn(flow_nodes["vellumpack"], box_items)
        finally:
            geo.destroy()

    def test_scene_state_round_trip_and_existing_node_positions_are_preserved(self):
        obj = hou.node("/obj")
        geo = obj.createNode("geo", "cloth_tool_state_position_test_geo")
        try:
            root = geo.createNode("null", "cloth_out")
            manager = NodeManager({
                "cloth_parts_root": root.path(),
                "parts": {
                    "coat": {
                        "blast": "",
                        "display_null": "",
                        "blast_group_parm": "group"
                    }
                }
            })
            manager.sync_part_nodes("coat", ["/coat_body"])
            blast = hou.node(manager.node_config["parts"]["coat"]["blast"])
            custom_position = hou.Vector2(11.0, -7.0)
            blast.setPosition(custom_position)
            manager.sync_part_nodes("coat", ["/coat_body"])
            self.assertEqual(blast.position(), custom_position)

            payload = {
                "active_part": "coat",
                "cloth_parts": {"coat": ["/coat_body"]},
            }
            self.assertTrue(manager.save_tool_state_to_scene(payload))
            self.assertEqual(manager.load_tool_state_from_scene(), payload)
        finally:
            geo.destroy()

    def test_hair_groups_are_built_from_curve_parent_groups(self):
        obj = hou.node("/obj")
        geo = obj.createNode("geo", "hair_tool_build_test_geo")
        try:
            manager = NodeManager({
                "hair_abc_node": "/obj/xuezu/alembic27",
                "hair_display_node": "/obj/xuezu/hair",
                "hair_root": geo.path() + "/hair_out",
            })
            groups = manager.group_hair_curve_paths([
                "/hair_grp/bangs/curve_01",
                "/hair_grp/bangs/curve_02",
                "/hair_grp/back/curve_01",
                "/hair_grp/back",
            ])
            self.assertEqual(sorted(groups), ["back", "bangs"])
            self.assertEqual(groups["bangs"], [
                "/hair_grp/bangs/curve_01",
                "/hair_grp/bangs/curve_02",
            ])
            grandparent_groups = manager.group_hair_curve_paths([
                "/hair_grp/front/bangs/curve_01",
                "/hair_grp/back/long/curve_01",
            ], group_level="grandparent")
            self.assertEqual(sorted(grandparent_groups), ["back", "front"])
            manager.parse_hair_curve_groups = lambda *args, **kwargs: groups
            result = manager.build_hair_groups()
            self.assertTrue(result["created"])
            bangs = result["groups"]["bangs"]
            blast = hou.node(bangs["blast"])
            group_node = hou.node(bangs["group"])
            null_node = hou.node(bangs["null"])
            merge_node = hou.node(result["merge"])
            self.assertIsNotNone(blast)
            self.assertIsNotNone(group_node)
            self.assertIsNotNone(null_node)
            self.assertIsNotNone(merge_node)
            self.assertEqual(blast.name(), "blast_bangs")
            self.assertEqual(group_node.name(), "grp_bangs")
            self.assertEqual(null_node.name(), "null_bangs")
            self.assertEqual(merge_node.name(), "merge_hair")
            self.assertEqual(blast.input(0).name(), "hair_out")
            self.assertEqual(group_node.input(0), blast)
            self.assertEqual(null_node.input(0), group_node)
            self.assertEqual(
                [input_node.name() for input_node in merge_node.inputs()],
                ["null_back", "null_bangs"]
            )
            self.assertEqual(manager.node_config["hair"]["merge"], merge_node.path())
            self.assertEqual(blast.parm("group").eval(), "@path=/hair_grp/bangs*")
            self.assertEqual(bangs["group_pattern"], "@path=/hair_grp/bangs*")
            self.assertEqual(blast.parm("negate").eval(), 1)
            self.assertEqual(group_node.parm("groupname").eval(), "bangs")

            manager.parse_hair_curve_groups = lambda *args, **kwargs: grandparent_groups
            grandparent_result = manager.build_hair_groups(group_level="grandparent")
            front = grandparent_result["groups"]["front"]
            self.assertEqual(front["group_pattern"], "@path=/hair_grp/front*")
        finally:
            geo.destroy()

    def test_part_nodes_rename_and_delete_with_network_box(self):
        obj = hou.node("/obj")
        geo = obj.createNode("geo", "cloth_tool_rename_delete_test_geo")
        try:
            root = geo.createNode("null", "cloth_out")
            manager = NodeManager({
                "cloth_parts_root": root.path(),
                "parts": {
                    "coat": {
                        "blast": "",
                        "display_null": "",
                        "blast_group_parm": "group"
                    }
                }
            })
            manager.sync_part_nodes("coat", ["/coat_body"])
            manager.ensure_part_flow_nodes("coat")
            self.assertIsNotNone(geo.node("blast_coat"))
            self.assertIsNotNone(manager._find_network_box(geo, "box_coat"))

            manager.node_config["parts"]["shirt"] = manager.node_config["parts"].pop("coat")
            self.assertTrue(manager.rename_part_nodes("coat", "shirt"))
            self.assertIsNone(geo.node("blast_coat"))
            self.assertIsNotNone(geo.node("blast_shirt"))
            self.assertIsNotNone(geo.node("retime_shirt"))
            self.assertIsNone(manager._find_network_box(geo, "box_coat"))
            self.assertIsNotNone(manager._find_network_box(geo, "box_shirt"))
            self.assertEqual(
                hou.node(manager.node_config["parts"]["shirt"]["primitive_group"]).parm("groupname").eval(),
                "yifu_shirt"
            )

            self.assertTrue(manager.delete_part_nodes("shirt"))
            self.assertIsNone(geo.node("blast_shirt"))
            self.assertIsNone(geo.node("retime_shirt"))
            self.assertIsNone(manager._find_network_box(geo, "box_shirt"))
        finally:
            geo.destroy()

    def test_part_flow_enabled_state_bypasses_node(self):
        obj = hou.node("/obj")
        geo = obj.createNode("geo", "cloth_tool_flow_enabled_test_geo")
        try:
            root = geo.createNode("null", "out_cloth")
            manager = NodeManager({
                "cloth_parts_root": root.path(),
                "parts": {
                    "coat": {
                        "blast": "",
                        "display_null": "",
                        "blast_group_parm": "group"
                    }
                }
            })

            manager.ensure_part_flow_nodes("coat")
            manager.set_part_flow_node_enabled("coat", "vellumconstraint_attach", False)
            attach = hou.node(manager.node_config["parts"]["coat"]["vellumconstraint_attach"])
            vellumcloth = hou.node(manager.node_config["parts"]["coat"]["vellumcloth"])
            self.assertTrue(attach.isBypassed())
            self.assertEqual(vellumcloth.parm("pingroup").eval(), "pin_coat")
            manager.set_part_flow_node_enabled("coat", "vellumconstraint_attach", True)
            self.assertFalse(attach.isBypassed())
            self.assertEqual(vellumcloth.parm("pingroup").eval(), "")
        finally:
            geo.destroy()

    def test_pointdeform_is_created_for_matching_output_part(self):
        obj = hou.node("/obj")
        geo = obj.createNode("geo", "cloth_tool_pointdeform_test_geo")
        try:
            cloth_root = geo.createNode("null", "out_cloth")
            output_root = geo.createNode("null", "out_output")
            vellum_out = geo.createNode("null", "vellum_out")
            manager = NodeManager({
                "cloth_parts_root": cloth_root.path(),
                "warp_output_source": output_root.path(),
                "warp_dynamic_source": vellum_out.path(),
                "abc_groups": {
                    "output": {"display": output_root.path()}
                },
                "parts": {
                    "coat": {
                        "blast": "",
                        "display_null": "",
                        "blast_group_parm": "group"
                    }
                }
            })

            result = manager.ensure_part_pointdeform(
                "coat",
                ["/char/coat"],
                ["/render/output_coat"]
            )
            self.assertTrue(result["created"])
            self.assertEqual(result["matched_output"], "/render/output_coat")
            output_blast = hou.node(manager.node_config["parts"]["coat"]["output_blast"])
            vlp_warp = hou.node(manager.node_config["parts"]["coat"]["vlp_warp"])
            dynamic_blast = hou.node(result["pairs"][0]["dynamic_blast"])
            self.assertIsNotNone(output_blast)
            self.assertIsNotNone(vlp_warp)
            self.assertIsNotNone(dynamic_blast)
            self.assertEqual(output_blast.name(), "b_out_coat_coat")
            self.assertEqual(dynamic_blast.name(), "b_dyn_coat_coat")
            self.assertEqual(vlp_warp.name(), "warp_coat_coat")
            self.assertEqual(output_blast.input(0), output_root)
            self.assertEqual(dynamic_blast.input(0), vellum_out)
            self.assertEqual(output_blast.parm("group").eval(), "output_coat")
            self.assertEqual(dynamic_blast.parm("group").eval(), "coat")
            self.assertEqual(output_blast.parm("negate").eval(), 1)
            self.assertEqual(dynamic_blast.parm("negate").eval(), 1)
            self.assertEqual(vlp_warp.input(0), output_blast)
            self.assertEqual(vlp_warp.input(1), dynamic_blast)
        finally:
            geo.destroy()

    def test_output_matching_uses_selected_match_mode(self):
        manager = NodeManager({})
        matches = manager.match_output_objects_for_part(
            "coat",
            ["/cloth/shangyi_01_low", "/cloth/shangyi_02_low"],
            ["/out/shangyi_02", "/out/kuzi_01", "/out/shangyi_01"]
        )
        self.assertEqual(matches[:2], ["/out/shangyi_01", "/out/shangyi_02"])

        best = manager.match_output_object_for_part(
            "coat",
            ["/cloth/coat_low"],
            ["/out/render_coat", "/out/render_scarf"]
        )
        self.assertEqual(best, "/out/render_coat")

        variant_matches = manager.match_output_objects_for_part(
            "coat",
            ["/cloth/cloth_01_aim_low"],
            ["/out/cloth_02_aim_sdm", "/out/cloth_01_aim_sdm"]
        )
        self.assertEqual(variant_matches, ["/out/cloth_01_aim_sdm"])

        exact_matches = manager.match_output_objects_for_part(
            "coat",
            ["/cloth/cloth_01_aim_low"],
            ["/out/cloth_01_aim_sdm", "/out/cloth_01_aim_low"],
            match_mode="exact"
        )
        self.assertEqual(exact_matches, ["/out/cloth_01_aim_low"])

        exact_miss = manager.match_output_objects_for_part(
            "coat",
            ["/cloth/cloth_01_aim_low"],
            ["/out/cloth_01_aim_sdm"],
            match_mode="exact"
        )
        self.assertEqual(exact_miss, [])

        relaxed_matches = manager.match_output_objects_for_part(
            "coat",
            ["/cloth/coat_body"],
            ["/out/render_coat_body_hi"],
            match_mode="relaxed"
        )
        self.assertEqual(relaxed_matches, ["/out/render_coat_body_hi"])

        relaxed_false_match = manager.match_output_objects_for_part(
            "coat",
            ["/cloth/xiayi_low_geo"],
            ["/out/shangyi_01_geo", "/out/bingdiao_01_geo"],
            match_mode="relaxed"
        )
        self.assertEqual(relaxed_false_match, [])

        relaxed_number_false_match = manager.match_output_objects_for_part(
            "coat",
            ["/cloth/wanshi_01_low_geo"],
            ["/out/bingdiao_01_geo"],
            match_mode="relaxed"
        )
        self.assertEqual(relaxed_number_false_match, [])

        relaxed_xiayi_false_match = manager.match_output_objects_for_part(
            "coat",
            ["/cloth/xiayi_low_geo"],
            ["/out/bingdiao_03_geo"],
            match_mode="relaxed"
        )
        self.assertEqual(relaxed_xiayi_false_match, [])

        stacked_suffix_match = manager.match_output_objects_for_part(
            "coat",
            ["/cloth/wanshi_01_low_geo"],
            ["/out/wanshi_01_geo"],
            match_mode="relaxed"
        )
        self.assertEqual(stacked_suffix_match, ["/out/wanshi_01_geo"])

        one_to_many_auto_matches = manager.match_output_objects_for_part(
            "coat",
            ["/cloth/wanshi_01_low_geo"],
            ["/out/wanshi_01_a_geo", "/out/wanshi_01_b_geo"],
            match_mode="relaxed",
            cardinality="one_to_many"
        )
        self.assertEqual(
            one_to_many_auto_matches,
            ["/out/wanshi_01_a_geo"]
        )

        manager.set_output_match_rules({
            "regex_rules": [
                {
                    "name": "project_strip_version_suffix",
                    "pattern": r"^(.*?)(?:_(?:low_geo|geo|sdm))$",
                    "extract": True,
                    "group": 1,
                    "score": 2600,
                }
            ]
        })
        regex_matches = manager.match_output_objects_for_part(
            "coat",
            ["/cloth/projectA_piece_low_geo"],
            ["/out/projectA_piece_sdm"],
            match_mode="exact_suffix"
        )
        self.assertEqual(regex_matches, ["/out/projectA_piece_sdm"])

        manager.set_output_match_manual(
            exclusions=[{
                "part": "/cloth/projectA_piece_low_geo",
                "output": "/out/projectA_piece_sdm",
            }]
        )
        excluded_matches = manager.match_output_objects_for_part(
            "coat",
            ["/cloth/projectA_piece_low_geo"],
            ["/out/projectA_piece_sdm", "/out/projectA_piece_geo"],
            match_mode="exact_suffix"
        )
        self.assertEqual(excluded_matches, [])

        manager.set_output_match_manual(
            disabled_parts=["projectA_piece_low_geo"]
        )
        disabled_matches = manager.match_output_objects_for_part(
            "coat",
            ["/cloth/projectA_piece_low_geo"],
            ["/out/projectA_piece_sdm", "/out/projectA_piece_geo"],
            match_mode="exact_suffix"
        )
        self.assertEqual(disabled_matches, [])

        manager.set_output_match_manual(
            overrides={
                "/cloth/projectA_piece_low_geo": [
                    "/out/manual_target_geo",
                    "/out/manual_extra_geo",
                ]
            },
            exclusions=[{
                "part": "/cloth/projectA_piece_low_geo",
                "output": "/out/projectA_piece_sdm",
            }]
        )
        manual_matches = manager.match_output_objects_for_part(
            "coat",
            ["/cloth/projectA_piece_low_geo"],
            ["/out/projectA_piece_sdm", "/out/manual_target_geo", "/out/manual_extra_geo"],
            match_mode="exact_suffix"
        )
        self.assertEqual(manual_matches, ["/out/manual_target_geo", "/out/manual_extra_geo"])

        manager.set_output_match_manual(
            overrides={
                "/cloth/projectA_piece_low_geo": "/out/manual_extra_geo"
            },
            exclusions=[{
                "part": "/cloth/projectA_piece_low_geo",
                "output": "/out/manual_target_geo",
            }]
        )
        manual_after_exclude = manager.match_output_objects_for_part(
            "coat",
            ["/cloth/projectA_piece_low_geo"],
            ["/out/manual_target_geo", "/out/manual_extra_geo"],
            match_mode="exact_suffix"
        )
        self.assertEqual(manual_after_exclude, ["/out/manual_extra_geo"])

        status = manager.match_output_status_for_part(
            "coat",
            ["/cloth/cloth_01_aim_low", "/cloth/cloth_03_aim_low"],
            ["/out/cloth_01_aim_sdm"],
        )
        self.assertEqual(status[0]["output"], "/out/cloth_01_aim_sdm")
        self.assertTrue(status[0]["matched"])
        self.assertEqual(status[1]["output"], "")
        self.assertFalse(status[1]["matched"])

        leaf_matches = manager.match_output_objects_for_part(
            "coat",
            ["/cloth/shangyi_low"],
            ["/out/shangyi", "/out/shangyi/body"]
        )
        self.assertEqual(leaf_matches, [])

    def test_auto_created_part_nodes_are_spaced_horizontally(self):
        obj = hou.node("/obj")
        geo = obj.createNode("geo", "cloth_tool_layout_test_geo")
        try:
            root = geo.createNode("null", "out_cloth")
            manager = NodeManager({
                "cloth_parts_root": root.path(),
                "parts": {
                    "coat": {"blast": "", "display_null": "", "blast_group_parm": "group"},
                    "pants": {"blast": "", "display_null": "", "blast_group_parm": "group"}
                }
            })

            manager.sync_part_nodes("coat", ["/coat"])
            manager.sync_part_nodes("pants", ["/pants"])
            coat_blast = hou.node(manager.node_config["parts"]["coat"]["blast"])
            pants_blast = hou.node(manager.node_config["parts"]["pants"]["blast"])
            self.assertNotEqual(coat_blast.position().x(), pants_blast.position().x())
        finally:
            geo.destroy()

    def test_configures_filecache_with_exported_version_attribute(self):
        obj = hou.node("/obj")
        geo = obj.createNode("geo", "cloth_tool_test_geo")
        topnet = obj.createNode("topnet", "cloth_tool_test_topnet")
        try:
            solver = geo.createNode("null", "vellum_solver")
            vellum = geo.createNode("xform", "vellum_cloth")
            versions = WedgeManager().generate_versions(
                {"bend": 10.0, "stretch": 20.0},
                {"bend": [1.0, 2.0], "stretch": [0.5, 1.0]}
            )
            manager = NodeManager({
                "top_network": topnet.path(),
                "solver_node": solver.path(),
                "parts": {
                    "coat": {
                        "vellumcloth": vellum.path()
                    }
                }
            })

            nodes = manager.configure_version_top_nodes(
                "coat",
                {"bend": 10.0, "stretch": 20.0},
                {"bend": [1.0, 2.0], "stretch": [0.5, 1.0]},
                {"bend": "tx", "stretch": "ty"},
                versions,
                {
                    "enabled": True,
                    "resolution": (640, 360),
                    "frame_start": 10,
                    "frame_end": 20,
                    "frame_step": 2
                }
            )

            wedge = hou.node(nodes["wedge"])
            file_cache = hou.node(nodes["file_cache"])
            fetch = hou.node(nodes["fetch"])
            preview_fetch = hou.node(nodes["preview_fetch"])
            preview_rop = hou.node(nodes["preview_rop"])

            self.assertEqual(wedge.parm("wedgecount").eval(), 4)
            self.assertEqual(wedge.parm("exportenvironment").eval(), 0)
            self.assertEqual(wedge.parm("previewselection").eval(), 0)
            self.assertEqual(wedge.parm("wedgeattributes").eval(), 3)
            self.assertEqual(wedge.parm("exportchannel1").eval(), 0)
            self.assertEqual(wedge.parm("channel1").eval(), "")
            self.assertEqual(wedge.parm("exportchannel2").eval(), 0)
            self.assertEqual(wedge.parm("channel2").eval(), "")
            self.assertEqual(wedge.parm("name3").eval(), "cloth_version")
            self.assertEqual(wedge.parm("exportchannel3").eval(), 0)
            self.assertEqual(wedge.parm("type3").eval(), 2)
            self.assertEqual(wedge.parm("wedgetype3").eval(), 2)
            self.assertEqual(wedge.parm("intvalue3_1").eval(), 1)
            self.assertEqual(wedge.parm("intvalue3_4").eval(), 4)
            self.assertEqual(
                vellum.parm("tx").expression(),
                'if(haspdgattrib("bend"), pdgattrib("bend", 0), 10.0)'
            )
            self.assertEqual(
                vellum.parm("tx").expressionLanguage(),
                hou.exprLanguage.Hscript
            )
            self.assertEqual(
                vellum.parm("ty").expression(),
                'if(haspdgattrib("stretch"), pdgattrib("stretch", 0), 20.0)'
            )
            self.assertAlmostEqual(vellum.parm("ty").eval(), 20.0)
            self.assertTrue(manager.set_node_parm(vellum.path(), "tx", 33.0))
            self.assertEqual(len(vellum.parm("tx").keyframes()), 0)
            self.assertAlmostEqual(vellum.parm("tx").eval(), 33.0)
            self.assertEqual(file_cache.parent(), geo)
            self.assertEqual(
                file_cache.parm("file").unexpandedString(),
                "$HIP/cloth_versions/coat_`if(haspdgattrib(\"cloth_version\"), pdgattrib(\"cloth_version\", 0), 1)`.$F4.bgeo.sc"
            )
            self.assertEqual(file_cache.parm("f1").rawValue(), "$FSTART")
            self.assertEqual(file_cache.parm("f2").rawValue(), "$FEND")
            self.assertEqual(file_cache.parm("f3").rawValue(), "1")
            self.assertEqual(file_cache.parm("loadfromdisk").eval(), 1)
            self.assertTrue(manager.set_version_cache_load_from_disk(False, "coat"))
            self.assertEqual(file_cache.parm("loadfromdisk").eval(), 0)
            self.assertTrue(manager.set_version_cache_load_from_disk(True, "coat"))
            self.assertEqual(file_cache.parm("loadfromdisk").eval(), 1)
            self.assertEqual(fetch.parm("roppath").eval(), nodes["render_rop"])
            self.assertEqual(fetch.parm("pdg_cooktype").eval(), 1)
            self.assertEqual(fetch.parm("range1").rawValue(), "$FSTART")
            self.assertEqual(fetch.parm("range2").rawValue(), "$FEND")
            self.assertEqual(fetch.parm("range3").rawValue(), "1")
            self.assertEqual(preview_fetch.input(0), fetch)
            self.assertEqual(preview_fetch.parm("roppath").eval(), nodes["preview_rop"])
            self.assertEqual(preview_fetch.parm("pdg_cooktype").eval(), 1)
            self.assertEqual(preview_fetch.parm("range1").rawValue(), "$FSTART")
            self.assertEqual(preview_fetch.parm("range2").rawValue(), "$FEND")
            self.assertEqual(preview_fetch.parm("range3").rawValue(), "1")
            self.assertEqual(
                preview_rop.parm("picture").unexpandedString(),
                "$HIP/cloth_previews/coat_`if(haspdgattrib(\"cloth_version\"), pdgattrib(\"cloth_version\", 0), 1)`.$F4.jpg"
            )
            self.assertEqual(preview_rop.parm("f1").rawValue(), "$FSTART")
            self.assertEqual(preview_rop.parm("f2").rawValue(), "$FEND")
            self.assertEqual(preview_rop.parm("f3").rawValue(), "1")
            self.assertEqual(preview_rop.parm("res1").eval(), 640)
            self.assertEqual(preview_rop.parm("res2").eval(), 360)
            self.assertEqual(
                hou.node(preview_rop.parm("camera").eval()).type().name(),
                "cam"
            )
        finally:
            topnet.destroy()
            geo.destroy()
            for path in ("/out/cloth_tool_preview_coat", "/obj/cloth_tool_preview_cam"):
                node = hou.node(path)
                if node is not None:
                    node.destroy()

    def test_can_disable_preview_render_stage(self):
        obj = hou.node("/obj")
        geo = obj.createNode("geo", "cloth_tool_test_geo_disabled")
        topnet = obj.createNode("topnet", "cloth_tool_test_topnet_disabled")
        try:
            solver = geo.createNode("null", "vellum_solver")
            vellum = geo.createNode("xform", "vellum_cloth")
            versions = WedgeManager().generate_versions(
                {"bend": 10.0},
                {"bend": [1.0, 2.0]}
            )
            manager = NodeManager({
                "top_network": topnet.path(),
                "solver_node": solver.path(),
                "parts": {
                    "coat": {
                        "vellumcloth": vellum.path()
                    }
                }
            })

            nodes = manager.configure_version_top_nodes(
                "coat",
                {"bend": 10.0},
                {"bend": [1.0, 2.0]},
                {"bend": "tx"},
                versions,
                {"enabled": False}
            )

            preview_fetch = hou.node(nodes["preview_fetch"])
            self.assertIsNone(preview_fetch.input(0))
        finally:
            topnet.destroy()
            geo.destroy()
            for path in ("/out/cloth_tool_preview_coat", "/obj/cloth_tool_preview_cam"):
                node = hou.node(path)
                if node is not None:
                    node.destroy()


if __name__ == "__main__":
    unittest.main()
