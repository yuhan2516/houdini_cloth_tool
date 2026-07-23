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
    def _destroy_role_roots(self, *role_names):
        obj = hou.node("/obj")
        for role_name in role_names:
            for suffix in ("", "_cloth", "_hair"):
                node = obj.node(role_name + suffix)
                if node is not None:
                    node.destroy()
        role_info = obj.node("null1")
        if role_info is not None:
            role_info.destroy()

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

    def test_role_inference_prefers_paths_over_stale_config_name(self):
        manager = NodeManager({
            "scene_role_name": "stale_role",
            "alembic_node": "/obj/current_role/full_abc",
            "cloth_parts_root": "/obj/current_role_cloth/cloth_out",
            "hair_root": "/obj/current_role_hair/hair_out",
        })

        self.assertEqual(manager.infer_scene_role_name(), "current_role")

    def test_role_inference_ignores_global_role_info_null(self):
        manager = NodeManager({
            "role_info_node": "/obj/null1",
        })

        self.assertEqual(manager.infer_scene_role_name(), "xuezu")

    def test_current_scene_role_prefers_role_info_parameter(self):
        obj = hou.node("/obj")
        existing = obj.node("null1")
        if existing is not None:
            existing.destroy()
        try:
            role_info = obj.createNode("null", "null1")
            manager = NodeManager({
                "scene_role_name": "stale_role",
                "role_info_node": role_info.path(),
                "alembic_node": "/obj/path_role/full_abc",
            })
            manager.sync_scene_role_info_node("parm_role")

            self.assertEqual(manager.current_scene_role_name(), "parm_role")
        finally:
            role_info = obj.node("null1")
            if role_info is not None:
                role_info.destroy()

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

    def test_role_template_renames_roots_and_rewrites_managed_paths(self):
        obj = hou.node("/obj")
        old_role = "cloth_tool_role_template_old"
        new_role = "cloth_tool_role_template_new"
        self._destroy_role_roots(old_role, new_role)
        main = obj.createNode("geo", old_role)
        cloth = obj.createNode("geo", old_role + "_cloth")
        hair = obj.createNode("geo", old_role + "_hair")
        try:
            main.createNode("null", "full_abc")
            cloth.createNode("null", "cloth_out")
            cloth.createNode("blast", "blast_coat")
            hair.createNode("null", "hair_out")
            manager = NodeManager({
                "alembic_node": "/obj/{}/full_abc".format(old_role),
                "alembic_display": "/obj/{}/full_abc".format(old_role),
                "cloth_parts_root": "/obj/{}_cloth/cloth_out".format(old_role),
                "hair_root": "/obj/{}_hair/hair_out".format(old_role),
                "parts": {
                    "coat": {
                        "blast": "/obj/{}_cloth/blast_coat".format(old_role),
                    }
                }
            })

            result = manager.apply_scene_role_template(
                new_role,
                rename_scene_nodes=True,
                create_missing=False,
                bind_roles=False
            )

            self.assertIsNone(hou.node("/obj/{}".format(old_role)))
            self.assertIsNotNone(hou.node("/obj/{}/full_abc".format(new_role)))
            self.assertIsNotNone(hou.node("/obj/{}_cloth/cloth_out".format(new_role)))
            self.assertEqual(manager.node_config["scene_role_name"], new_role)
            self.assertEqual(
                manager.node_config["alembic_node"],
                "/obj/{}/full_abc".format(new_role)
            )
            self.assertEqual(
                manager.node_config["parts"]["coat"]["blast"],
                "/obj/{}_cloth/blast_coat".format(new_role)
            )
            self.assertIn(old_role, result["renamed"])
            self.assertIn(old_role + "_cloth", result["renamed"])
            self.assertIn(old_role + "_hair", result["renamed"])
        finally:
            self._destroy_role_roots(old_role, new_role)

    def test_role_template_can_create_missing_fixed_nodes_and_bind_roles(self):
        role = "cloth_tool_role_template_created"
        self._destroy_role_roots(role)
        try:
            manager = NodeManager({})

            result = manager.apply_scene_role_template(
                role,
                rename_scene_nodes=True,
                create_missing=True,
                bind_roles=True
            )

            full_abc = hou.node("/obj/{}/full_abc".format(role))
            cloth_root = hou.node("/obj/{}_cloth/cloth_out".format(role))
            hair_root = hou.node("/obj/{}_hair/hair_out".format(role))
            collision_vlp = hou.node("/obj/{}_cloth/vlp_trans4".format(role))
            collision_cache = hou.node("/obj/{}_cloth/filecache_outcol".format(role))
            collision_out = hou.node("/obj/{}_cloth/col_out".format(role))
            centriod = hou.node("/obj/{}_cloth/centriod_out".format(role))
            self.assertIsNotNone(full_abc)
            self.assertIsNotNone(cloth_root)
            self.assertIsNotNone(hair_root)
            self.assertIsNotNone(collision_vlp)
            self.assertIsNotNone(collision_cache)
            self.assertIsNotNone(collision_out)
            self.assertIsNotNone(centriod)
            role_info = hou.node("/obj/null1")
            self.assertIsNotNone(role_info)
            self.assertEqual(role_info.parm("role_name").eval(), role)
            role_expr = '`chs("{}/role_name")`_'.format(role_info.path())
            self.assertIn("full_abc", manager._node_roles(full_abc))
            self.assertIn("full_abc_display", manager._node_roles(full_abc))
            self.assertIn("role_info", manager._node_roles(role_info))
            self.assertIn("cloth_parts_root", manager._node_roles(cloth_root))
            self.assertIn("collision_vlp_trans", manager._node_roles(collision_vlp))
            self.assertIn("collision_filecache", manager._node_roles(collision_cache))
            self.assertIn("collision_out", manager._node_roles(collision_out))
            self.assertEqual(collision_cache.input(0), collision_vlp)
            self.assertEqual(collision_out.input(0), collision_cache)
            if collision_vlp.type().name().split("::", 1)[0] == "vlp_trans":
                self.assertEqual(collision_vlp.input(1), centriod)
                manager.set_global_vlp_trans_mult(4.25)
                self.assertAlmostEqual(collision_vlp.parm("mult").eval(), 4.25)
            self.assertEqual(
                collision_cache.parm("file").unexpandedString(),
                "$HIP/cloth_cache/{}outcol.$F4.bgeo.sc".format(role_expr)
            )
            self.assertEqual(
                manager.node_config["abc_groups"]["cloth"]["display"],
                "/obj/{}/yifu".format(role)
            )
            self.assertEqual(
                manager.node_config["collision_vlp_trans"],
                collision_vlp.path()
            )
            self.assertEqual(
                manager.node_config["collision_filecache"],
                collision_cache.path()
            )
            self.assertEqual(
                manager.node_config["collision_out"],
                collision_out.path()
            )
            self.assertTrue(manager.has_scene_role_bindings())
            self.assertIn("full_abc", result["bound"])
            self.assertIn("cloth_parts_root", result["bound"])
            self.assertIn("collision_filecache", result["bound"])
        finally:
            self._destroy_role_roots(role)

    def test_solver_input_merge_can_target_active_selected_or_all_parts(self):
        obj = hou.node("/obj")
        geo = obj.createNode("geo", "cloth_tool_solver_input_test_geo")
        try:
            solver = geo.createNode("null", "vellumsolver_sim")
            coat_pack = geo.createNode("null", "vellumpack_coat")
            pants_pack = geo.createNode("null", "vellumpack_pants")
            skirt_pack = geo.createNode("null", "vellumpack_skirt")
            manager = NodeManager({
                "solver_node": solver.path(),
                "parts": {
                    "coat": {"vellumpack": coat_pack.path()},
                    "pants": {"vellumpack": pants_pack.path()},
                    "skirt": {"vellumpack": skirt_pack.path()},
                },
                "solver_input": {"mode": "active_part"},
            })

            active_result = manager.ensure_solver_input_nodes("coat")
            merge = hou.node(active_result["merge"])
            null_node = hou.node(active_result["null"])
            input_cache = hou.node(active_result["input_cache"])
            self.assertEqual(active_result["parts"], ["coat"])
            self.assertEqual(merge.input(0), coat_pack)
            self.assertIsNone(merge.input(1))
            self.assertEqual(null_node.input(0), merge)
            self.assertIsNotNone(input_cache)
            self.assertEqual(input_cache.name(), "filecache_vellumin")
            self.assertEqual(input_cache.input(0), null_node)
            self.assertEqual(
                input_cache.parm("file").unexpandedString(),
                "$HIP/cloth_cache/vellumin_coat.$F4.bgeo.sc"
            )
            self.assertIsNone(solver.input(0))

            manager.set_solver_input_mode("selected_parts")
            manager.set_solver_input_selected_parts(["pants", "coat", "missing"])
            selected_result = manager.ensure_solver_input_nodes("coat")
            merge = hou.node(selected_result["merge"])
            input_cache = hou.node(selected_result["input_cache"])
            self.assertEqual(selected_result["selected_parts"], ["pants", "coat", "missing"])
            self.assertEqual(selected_result["parts"], ["pants", "coat"])
            self.assertEqual(merge.input(0), pants_pack)
            self.assertEqual(merge.input(1), coat_pack)
            self.assertIsNone(merge.input(2))
            self.assertEqual(input_cache.input(0), hou.node(selected_result["null"]))
            self.assertEqual(
                input_cache.parm("file").unexpandedString(),
                "$HIP/cloth_cache/vellumin_solverinput_selected.$F4.bgeo.sc"
            )
            self.assertIsNone(solver.input(0))

            manager.set_solver_input_selected_parts([])
            cleared_result = manager.ensure_solver_input_nodes("coat")
            merge = hou.node(cleared_result["merge"])
            self.assertTrue(cleared_result["created"])
            self.assertEqual(cleared_result["parts"], [])
            self.assertIsNone(merge.input(0))
            self.assertIsNone(merge.input(1))
            self.assertIsNone(solver.input(0))

            manager.set_solver_input_mode("all_parts")
            all_result = manager.ensure_solver_input_nodes("coat")
            merge = hou.node(all_result["merge"])
            input_cache = hou.node(all_result["input_cache"])
            self.assertEqual(all_result["parts"], ["coat", "pants", "skirt"])
            self.assertEqual(merge.input(0), coat_pack)
            self.assertEqual(merge.input(1), pants_pack)
            self.assertEqual(merge.input(2), skirt_pack)
            self.assertEqual(
                input_cache.parm("file").unexpandedString(),
                "$HIP/cloth_cache/vellumin_solverinput_all.$F4.bgeo.sc"
            )
            self.assertIsNone(solver.input(0))
        finally:
            geo.destroy()

    def test_solver_input_update_preserves_existing_node_positions(self):
        obj = hou.node("/obj")
        geo = obj.createNode("geo", "cloth_tool_solver_input_position_test_geo")
        try:
            solver = geo.createNode("null", "vellumsolver_sim")
            pack = geo.createNode("null", "vellumpack_coat")
            merge = geo.createNode("merge", "merge_solver_input")
            null_node = geo.createNode("null", "null_solver_input")
            merge_position = hou.Vector2(12, 3)
            null_position = hou.Vector2(13, 2)
            merge.setPosition(merge_position)
            null_node.setPosition(null_position)
            manager = NodeManager({
                "solver_node": solver.path(),
                "parts": {
                    "coat": {"vellumpack": pack.path()},
                },
            })

            manager.ensure_solver_input_nodes("coat")

            self.assertEqual(merge.position(), merge_position)
            self.assertEqual(null_node.position(), null_position)
            self.assertEqual(null_node.input(0), merge)
            self.assertIsNone(solver.input(0))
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
            limited = NodeManager({
                "cloth_parts_root": missing_root_path,
                "parts": {"belts": {}, "huyao": {}}
            })
            self.assertEqual(
                sorted(limited.sync_existing_part_nodes_from_scene(
                    allowed_parts=["huyao"],
                    import_unknown=False
                )),
                ["huyao"]
            )
            self.assertEqual(sorted(limited.node_config["parts"]), ["huyao"])
            self.assertIsNone(hou.node(missing_root_path))
        finally:
            geo.destroy()

    def test_scene_sync_can_be_limited_to_saved_scene_parts(self):
        obj = hou.node("/obj")
        geo = obj.createNode("geo", "cloth_tool_limited_part_sync_test_geo")
        try:
            root = geo.createNode("null", "cloth_out")
            geo.createNode("blast", "blast_belts")
            geo.createNode("blast", "blast_huyao")
            manager = NodeManager({
                "cloth_parts_root": root.path(),
                "parts": {
                    "belts": {"blast_group_parm": "group"},
                    "huyao": {"blast_group_parm": "group"},
                }
            })

            parts = manager.sync_existing_part_nodes_from_scene(
                allowed_parts=["huyao"],
                import_unknown=False
            )

            self.assertEqual(sorted(parts), ["huyao"])
            self.assertEqual(sorted(manager.node_config["parts"]), ["huyao"])
            self.assertEqual(
                manager.node_config["parts"]["huyao"]["blast"],
                geo.node("blast_huyao").path()
            )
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
            centriod = geo.createNode("null", "centriod_out")
            manager = NodeManager({
                "cloth_parts_root": root.path(),
                "centriod_out": centriod.path(),
                "flow": {
                    "vlp_trans": {"mult": 2.25}
                },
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
            self.assertIn(
                'i@disableexternal = discol_external;',
                attribute_wrangle.parm("snippet").eval()
            )
            self.assertIn(
                'i@disableself = discol_self;',
                attribute_wrangle.parm("snippet").eval()
            )
            self.assertIsNotNone(attribute_wrangle.parm("discol_external"))
            self.assertIsNotNone(attribute_wrangle.parm("discol_self"))
            self.assertEqual(attribute_wrangle.parm("discol_external").eval(), 0)
            self.assertEqual(attribute_wrangle.parm("discol_self").eval(), 0)
            self.assertEqual(attribute_paint.parm("attribname1").eval(), "gluecoat")
            flow = manager.ensure_part_flow_nodes("coat")
            vlp_trans = flow["vlp_trans"]
            cloth_cache = flow["cloth_cache"]
            time_blend = flow["time_blend"]
            point_velocity = flow["point_velocity"]
            vellumcloth = flow["vellumcloth"]
            attach = flow["vellumconstraint_attach"]
            pin = flow["vellumconstraint_pin"]
            vellumpack = flow["vellumpack"]
            self.assertIsNotNone(vlp_trans)
            self.assertIsNotNone(cloth_cache)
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
            self.assertEqual(vlp_trans.input(1), centriod)
            self.assertEqual(cloth_cache.name(), "coat_clothout")
            self.assertEqual(cloth_cache.input(0), vlp_trans)
            self.assertEqual(cloth_cache.parm("file").unexpandedString(), "$HIP/cloth_cache/coat_clothout.$F4.bgeo.sc")
            self.assertEqual(cloth_cache.parm("f1").rawValue(), "$FSTART")
            self.assertEqual(cloth_cache.parm("f2").rawValue(), "$FEND")
            self.assertEqual(cloth_cache.parm("f3").rawValue(), "1")
            self.assertEqual(cloth_cache.parm("loadfromdisk").eval(), 1)
            self.assertEqual(time_blend.input(0), cloth_cache)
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
            self.assertEqual(vlp_trans.parm("mult").eval(), 2.25)
            manager.set_part_flow_vlp_mult("coat", 3.5)
            self.assertEqual(vlp_trans.parm("mult").eval(), 3.5)
            self.assertEqual(vellumcloth.parm("constrainttype").evalAsString(), "cloth")
            self.assertEqual(attach.parm("constrainttype").evalAsString(), "attach")
            self.assertEqual(pin.parm("constrainttype").evalAsString(), "pin")
            self.assertEqual(vellumcloth.parm("group").eval(), "yifu_coat")
            self.assertEqual(vellumcloth.parm("grouptype").evalAsString(), "prims")
            self.assertEqual(vellumcloth.parm("pingroup").eval(), "pin_coat")
            self.assertEqual(attach.parm("group").eval(), "pin_coat")
            self.assertEqual(attach.parm("grouptype").evalAsString(), "points")
            self.assertEqual(pin.parm("group").eval(), "yifu_coat")
            self.assertEqual(pin.parm("grouptype").evalAsString(), "prims")
            self.assertEqual(pin.parm("matchanimation").eval(), 1)
            if pin.parm("pintype") is not None:
                self.assertEqual(pin.parm("pintype").evalAsString(), "soft")
            if pin.parm("pinrotation") is not None:
                self.assertEqual(pin.parm("pinrotation").evalAsString(), "none")
            self.assertEqual(pin.parm("stretchstiffnessscalemode").evalAsString(), "attrib")
            self.assertEqual(pin.parm("stretchstiffnessattrib").eval(), "gluecoat")
            if vellumpack.parm("doname") is not None:
                self.assertEqual(vellumpack.parm("doname").eval(), 1)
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
            attach = hou.node(manager.node_config["parts"]["coat"]["vellumconstraint_attach"])
            vellumcloth = hou.node(manager.node_config["parts"]["coat"]["vellumcloth"])
            pin = hou.node(manager.node_config["parts"]["coat"]["vellumconstraint_pin"])
            self.assertTrue(attach.isBypassed())
            self.assertEqual(vellumcloth.parm("pingroup").eval(), "pin_coat")
            self.assertEqual(pin.parm("matchanimation").eval(), 1)
            manager.set_part_flow_node_enabled("coat", "vellumconstraint_attach", True)
            self.assertFalse(attach.isBypassed())
            self.assertEqual(vellumcloth.parm("pingroup").eval(), "")
            self.assertEqual(pin.parm("matchanimation").eval(), 0)
        finally:
            geo.destroy()

    def test_all_part_flow_controls_update_attach_state_and_vlp_mult(self):
        obj = hou.node("/obj")
        geo = obj.createNode("geo", "cloth_tool_flow_all_controls_test_geo")
        try:
            root = geo.createNode("null", "out_cloth")
            manager = NodeManager({
                "cloth_parts_root": root.path(),
                "parts": {
                    "coat": {"blast": "", "display_null": "", "blast_group_parm": "group"},
                    "pants": {"blast": "", "display_null": "", "blast_group_parm": "group"},
                }
            })
            self.assertAlmostEqual(manager.get_global_vlp_trans_mult(), 0.1)
            manager.ensure_part_flow_nodes("coat")
            manager.ensure_part_flow_nodes("pants")
            manager.set_global_vlp_trans_mult(0.45)
            result = manager.set_all_part_flow_node_enabled(
                "vellumconstraint_attach",
                True
            )
            manager.set_all_part_flow_node_enabled("cloth_cache", False)
            manager.set_all_part_wrangle_collision_disable("discol_external", True)
            manager.set_all_part_wrangle_collision_disable("discol_self", True)
            manager.set_all_part_flow_node_enabled("vellumconstraint_pin", False)
            self.assertEqual(sorted(result), ["coat", "pants"])
            for part_name in ("coat", "pants"):
                part_data = manager.node_config["parts"][part_name]
                attach = hou.node(part_data["vellumconstraint_attach"])
                vellumcloth = hou.node(part_data["vellumcloth"])
                vlp = hou.node(part_data["vlp_trans"])
                cloth_cache = hou.node(part_data["cloth_cache"])
                wrangle = hou.node(part_data["attribute_wrangle"])
                self.assertFalse(attach.isBypassed())
                self.assertTrue(cloth_cache.isBypassed())
                self.assertEqual(vellumcloth.parm("pingroup").eval(), "")
                self.assertAlmostEqual(vlp.parm("mult").eval(), 0.45)
                self.assertEqual(wrangle.parm("discol_external").eval(), 1)
                self.assertEqual(wrangle.parm("discol_self").eval(), 1)
                pin = hou.node(part_data["vellumconstraint_pin"])
                self.assertTrue(pin.isBypassed())
                self.assertEqual(pin.parm("matchanimation").eval(), 0)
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
            part_cloth_cache = geo.createNode("filecache", "coat_clothout")
            versions = WedgeManager().generate_versions(
                {"bend": 10.0, "stretch": 20.0},
                {"bend": [1.0, 2.0], "stretch": [0.5, 1.0]}
            )
            manager = NodeManager({
                "top_network": topnet.path(),
                "solver_node": solver.path(),
                "parts": {
                    "coat": {
                        "vellumcloth": vellum.path(),
                        "cloth_cache": part_cloth_cache.path()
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
            part_cache_fetch = hou.node(nodes["part_cache_fetch"])
            part_cloth_cache_rop = hou.node(nodes["part_cloth_cache_rop"])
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
            self.assertEqual(nodes["part_cloth_cache"], part_cloth_cache.path())
            self.assertIsNotNone(part_cache_fetch)
            self.assertIsNotNone(part_cloth_cache_rop)
            self.assertEqual(part_cache_fetch.input(0), wedge)
            self.assertEqual(fetch.input(0), part_cache_fetch)
            self.assertEqual(part_cache_fetch.parm("roppath").eval(), nodes["part_cloth_cache_rop"])
            self.assertEqual(part_cache_fetch.parm("pdg_cooktype").eval(), 1)
            self.assertEqual(part_cache_fetch.parm("range1").rawValue(), "$FSTART")
            self.assertEqual(part_cache_fetch.parm("range2").rawValue(), "$FEND")
            self.assertEqual(part_cache_fetch.parm("range3").rawValue(), "1")
            self.assertEqual(
                part_cloth_cache.parm("file").unexpandedString(),
                "$HIP/cloth_cache/coat_clothout.$F4.bgeo.sc"
            )
            self.assertEqual(part_cloth_cache.parm("loadfromdisk").eval(), 1)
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

    def test_part_filecache_top_fetches_are_generated_for_all_parts_and_follow_solver_input(self):
        obj = hou.node("/obj")
        geo = obj.createNode("geo", "cloth_tool_part_cache_top_test_geo")
        topnet = obj.createNode("topnet", "cloth_tool_part_cache_top_test_topnet")
        try:
            solver = geo.createNode("null", "vellum_solver")
            coat_vellum = geo.createNode("xform", "coat_vellum_cloth")
            pants_vellum = geo.createNode("xform", "pants_vellum_cloth")
            scarf_vellum = geo.createNode("xform", "scarf_vellum_cloth")
            coat_cache = geo.createNode("filecache", "coat_clothout")
            pants_cache = geo.createNode("filecache", "pants_clothout")
            scarf_cache = geo.createNode("filecache", "scarf_clothout")
            collision_cache = geo.createNode("filecache", "filecache_outcol")
            solver_input_null = geo.createNode("null", "null_solver_input")
            solver_input_cache = geo.createNode("filecache", "filecache_vellumin")
            versions = WedgeManager().generate_versions(
                {"bend": 10.0},
                {"bend": [1.0, 2.0]}
            )
            manager = NodeManager({
                "top_network": topnet.path(),
                "solver_node": solver.path(),
                "collision_filecache": collision_cache.path(),
                "solver_input": {
                    "mode": "selected_parts",
                    "selected_parts": ["pants", "coat"],
                    "null": solver_input_null.path(),
                    "input_cache": solver_input_cache.path()
                },
                "parts": {
                    "coat": {
                        "vellumcloth": coat_vellum.path(),
                        "cloth_cache": coat_cache.path()
                    },
                    "pants": {
                        "vellumcloth": pants_vellum.path(),
                        "cloth_cache": pants_cache.path()
                    },
                    "scarf": {
                        "vellumcloth": scarf_vellum.path(),
                        "cloth_cache": scarf_cache.path()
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

            wedge = hou.node(nodes["wedge"])
            fetch = hou.node(nodes["fetch"])
            collision_fetch = hou.node(nodes["collision_cache_fetch"])
            solver_input_fetch = hou.node(nodes["solver_input_cache_fetch"])
            file_cache = hou.node(nodes["file_cache"])
            coat_fetch = hou.node(nodes["part_cache_fetches"]["coat"])
            pants_fetch = hou.node(nodes["part_cache_fetches"]["pants"])
            scarf_fetch = hou.node(nodes["part_cache_fetches"]["scarf"])

            self.assertEqual(
                set(nodes["part_cache_fetches"]),
                set(("coat", "pants", "scarf"))
            )
            self.assertEqual(nodes["enabled_parts"], ["pants", "coat"])
            self.assertEqual(nodes["disabled_parts"], ["scarf"])
            self.assertIsNotNone(collision_fetch)
            self.assertEqual(collision_fetch.input(0), wedge)
            self.assertEqual(pants_fetch.input(0), collision_fetch)
            self.assertEqual(coat_fetch.input(0), pants_fetch)
            self.assertEqual(scarf_fetch.input(0), coat_fetch)
            self.assertEqual(solver_input_fetch.input(0), scarf_fetch)
            self.assertEqual(fetch.input(0), solver_input_fetch)
            self.assertEqual(file_cache.name(), "cloth_tool_filecache_solverinput_selected")
            self.assertEqual(nodes["solver_cache_key"], "solverinput_selected")
            self.assertEqual(
                file_cache.parm("file").unexpandedString(),
                "$HIP/cloth_versions/solverinput_selected_`if(haspdgattrib(\"cloth_version\"), pdgattrib(\"cloth_version\", 0), 1)`.$F4.bgeo.sc"
            )
            self.assertEqual(
                collision_fetch.parm("roppath").eval(),
                collision_cache.node("render").path()
            )
            self.assertEqual(
                solver_input_fetch.parm("roppath").eval(),
                solver_input_cache.node("render").path()
            )
            self.assertEqual(
                solver_input_cache.parm("file").unexpandedString(),
                "$HIP/cloth_cache/vellumin_solverinput_selected.$F4.bgeo.sc"
            )
            self.assertEqual(
                pants_fetch.parm("roppath").eval(),
                pants_cache.node("render").path()
            )
            self.assertEqual(
                scarf_fetch.parm("roppath").eval(),
                scarf_cache.node("render").path()
            )
        finally:
            topnet.destroy()
            geo.destroy()
            for path in ("/out/cloth_tool_preview_coat", "/obj/cloth_tool_preview_cam"):
                node = hou.node(path)
                if node is not None:
                    node.destroy()

    def test_existing_top_fetch_connections_are_preserved(self):
        obj = hou.node("/obj")
        geo = obj.createNode("geo", "cloth_tool_existing_top_links_test_geo")
        topnet = obj.createNode("topnet", "cloth_tool_existing_top_links_test_topnet")
        try:
            solver = geo.createNode("null", "vellum_solver")
            vellum = geo.createNode("xform", "vellum_cloth")
            part_cloth_cache = geo.createNode("filecache", "coat_clothout")
            wedge = topnet.createNode("wedge", "cloth_tool_wedge")
            manual_fetch = topnet.createNode("ropfetch", "manual_existing_fetch")
            part_fetch = topnet.createNode("ropfetch", "cloth_tool_clothoutfetch_coat")
            fetch = topnet.createNode("ropfetch", "cloth_tool_ropfetch")
            preview_fetch = topnet.createNode("ropfetch", "cloth_tool_previewfetch")
            part_fetch.setInput(0, manual_fetch)
            fetch.setInput(0, manual_fetch)
            preview_fetch.setInput(0, manual_fetch)
            wedge_position = hou.Vector2(7, 4)
            fetch_position = hou.Vector2(8, 3)
            preview_position = hou.Vector2(9, 2)
            wedge.setPosition(wedge_position)
            fetch.setPosition(fetch_position)
            preview_fetch.setPosition(preview_position)
            versions = WedgeManager().generate_versions(
                {"bend": 10.0},
                {"bend": [1.0, 2.0]}
            )
            manager = NodeManager({
                "top_network": topnet.path(),
                "solver_node": solver.path(),
                "parts": {
                    "coat": {
                        "vellumcloth": vellum.path(),
                        "cloth_cache": part_cloth_cache.path()
                    }
                }
            })

            nodes = manager.configure_version_top_nodes(
                "coat",
                {"bend": 10.0},
                {"bend": [1.0, 2.0]},
                {"bend": "tx"},
                versions,
                {"enabled": True}
            )

            self.assertEqual(part_fetch.input(0), manual_fetch)
            self.assertEqual(fetch.input(0), manual_fetch)
            self.assertEqual(preview_fetch.input(0), manual_fetch)
            self.assertEqual(wedge.position(), wedge_position)
            self.assertEqual(fetch.position(), fetch_position)
            self.assertEqual(preview_fetch.position(), preview_position)
            self.assertEqual(part_fetch.parm("roppath").eval(), nodes["part_cloth_cache_rop"])
            self.assertEqual(fetch.parm("roppath").eval(), nodes["render_rop"])
            self.assertEqual(preview_fetch.parm("roppath").eval(), nodes["preview_rop"])
        finally:
            topnet.destroy()
            geo.destroy()
            for path in ("/out/cloth_tool_preview_coat", "/obj/cloth_tool_preview_cam"):
                node = hou.node(path)
                if node is not None:
                    node.destroy()

    def test_all_solver_input_uses_all_version_cache_name(self):
        obj = hou.node("/obj")
        geo = obj.createNode("geo", "cloth_tool_all_version_cache_test_geo")
        topnet = obj.createNode("topnet", "cloth_tool_all_version_cache_test_topnet")
        try:
            solver = geo.createNode("null", "vellum_solver")
            vellum = geo.createNode("xform", "vellum_cloth")
            pack = geo.createNode("null", "vellumpack_coat")
            versions = WedgeManager().generate_versions(
                {"bend": 10.0},
                {"bend": [1.0, 2.0]}
            )
            manager = NodeManager({
                "top_network": topnet.path(),
                "solver_node": solver.path(),
                "solver_input": {"mode": "all_parts"},
                "parts": {
                    "coat": {
                        "vellumcloth": vellum.path(),
                        "vellumpack": pack.path()
                    }
                }
            })
            manager.ensure_solver_input_nodes("coat")

            nodes = manager.configure_version_top_nodes(
                "coat",
                {"bend": 10.0},
                {"bend": [1.0, 2.0]},
                {"bend": "tx"},
                versions,
                {"enabled": False}
            )

            file_cache = hou.node(nodes["file_cache"])
            self.assertEqual(file_cache.name(), "cloth_tool_filecache_solverinput_all")
            self.assertEqual(nodes["solver_cache_key"], "solverinput_all")
            self.assertEqual(
                file_cache.parm("file").unexpandedString(),
                "$HIP/cloth_versions/solverinput_all_`if(haspdgattrib(\"cloth_version\"), pdgattrib(\"cloth_version\", 0), 1)`.$F4.bgeo.sc"
            )
        finally:
            topnet.destroy()
            geo.destroy()
            for path in ("/out/cloth_tool_preview_all", "/obj/cloth_tool_preview_cam"):
                node = hou.node(path)
                if node is not None:
                    node.destroy()

    def test_filecache_path_can_use_scene_role_name_parameter(self):
        obj = hou.node("/obj")
        geo = obj.createNode("geo", "cloth_tool_role_cache_test_geo")
        topnet = obj.createNode("topnet", "cloth_tool_role_cache_topnet")
        existing_role_info = obj.node("null1")
        if existing_role_info is not None:
            existing_role_info.destroy()
        try:
            solver = geo.createNode("null", "vellum_solver")
            vellum = geo.createNode("xform", "vellum_cloth")
            role_info = obj.createNode("null", "null1")
            versions = WedgeManager().generate_versions(
                {"bend": 10.0},
                {"bend": [1.0, 2.0]}
            )
            manager = NodeManager({
                "scene_role_name": "hero_role",
                "role_info_node": role_info.path(),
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
                {"enabled": True}
            )

            file_cache = hou.node(nodes["file_cache"])
            preview_rop = hou.node(nodes["preview_rop"])
            role_expr = '`chs("{}/role_name")`_'.format(role_info.path())
            self.assertEqual(role_info.parm("role_name").eval(), "hero_role")
            self.assertEqual(
                file_cache.parm("file").unexpandedString(),
                "$HIP/cloth_versions/{}coat_`if(haspdgattrib(\"cloth_version\"), pdgattrib(\"cloth_version\", 0), 1)`.$F4.bgeo.sc".format(role_expr)
            )
            self.assertEqual(
                preview_rop.parm("picture").unexpandedString(),
                "$HIP/cloth_previews/{}coat_`if(haspdgattrib(\"cloth_version\"), pdgattrib(\"cloth_version\", 0), 1)`.$F4.jpg".format(role_expr)
            )
            self.assertEqual(
                file_cache.name(),
                "cloth_tool_filecache_coat"
            )
            self.assertEqual(
                preview_rop.name(),
                "cloth_tool_preview_coat"
            )
        finally:
            topnet.destroy()
            geo.destroy()
            role_info = obj.node("null1")
            if role_info is not None:
                role_info.destroy()
            for path in (
                    "/out/cloth_tool_preview_coat",
                    "/obj/cloth_tool_preview_cam"):
                node = hou.node(path)
                if node is not None:
                    node.destroy()


if __name__ == "__main__":
    unittest.main()
