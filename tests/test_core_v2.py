# -*- coding: utf-8 -*-
import os
import tempfile
import unittest

from core_v2.finalmesh_diff import finalmesh_minus_output, safe_node_name
from core_v2.path_resolver import resolve_houdini_path
from core_v2.abc_source import read_alembic_source
from core_v2.assignment_model import AssignmentService, AssignmentState, classify_objects
from core_v2.finalmesh_builder import ensure_finalmesh_diff_nodes
from core_v2.assignment_writer import (
    set_blast_group_paths,
    set_group_object_paths,
    sync_finalmesh_diff_groups,
)
from core_v2.preview_profile import (
    PreviewProfile,
    default_maya_match_profile,
    profile_warnings,
)
from core_v2.warp_plan import matched_part_names, plan_warp_for_all_parts

try:
    import hou
except Exception:
    hou = None


class PathResolverTests(unittest.TestCase):

    def test_resolves_hip_without_losing_raw_expression(self):
        resolved = resolve_houdini_path(
            "$HIP/cache/cloth.abc",
            hip_path="Z:/show/shot/test_scene.hip",
            env={},
        )
        self.assertEqual(resolved.raw_path, "$HIP/cache/cloth.abc")
        self.assertEqual(
            os.path.normpath(resolved.resolved_path),
            os.path.normpath("Z:/show/shot/cache/cloth.abc"),
        )

    def test_resolves_braced_houdini_variable(self):
        resolved = resolve_houdini_path(
            "${HIP}/cache/cloth.abc",
            hip_path="Z:/show/shot",
            env={},
        )
        self.assertEqual(
            os.path.normpath(resolved.resolved_path),
            os.path.normpath("Z:/show/shot/cache/cloth.abc"),
        )

    def test_exists_uses_resolved_path(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            target = os.path.join(temp_dir, "asset.abc")
            open(target, "w").close()
            resolved = resolve_houdini_path("$HIP/asset.abc", hip_path=temp_dir)
            self.assertTrue(resolved.exists())


class AlembicSourceTests(unittest.TestCase):

    def test_missing_abc_reports_resolved_path_without_writing_scene(self):
        snapshot = read_alembic_source(
            "$HIP/missing.abc",
            hip_path="Z:/show/shot/test_scene.hip",
            env={},
        )
        self.assertFalse(snapshot.ok)
        self.assertEqual(snapshot.raw_path, "$HIP/missing.abc")
        self.assertIn("missing.abc", snapshot.resolved_path)
        self.assertIn("does not exist", snapshot.error)


class FinalMeshDiffTests(unittest.TestCase):

    def test_finalmesh_minus_output_uses_original_paths(self):
        result = finalmesh_minus_output(
            ["/char/body", "/char/coat", "/char/shoe"],
            ["/render/coat"],
        )
        self.assertEqual(result, ["/char/body", "/char/shoe"])

    def test_finalmesh_minus_output_can_strip_project_suffixes(self):
        result = finalmesh_minus_output(
            ["/final/cloth_01_aim_low", "/final/cloth_02_aim_low"],
            ["/out/cloth_01_aim_sdm"],
            strip_suffixes=["_low", "_sdm"],
        )
        self.assertEqual(result, ["/final/cloth_02_aim_low"])

    def test_safe_node_name_is_houdini_friendly(self):
        self.assertEqual(safe_node_name("/a/b/cloth-01.low"), "cloth_01_low")
        self.assertEqual(safe_node_name("/a/b/01_piece"), "_01_piece")


class AssignmentModelTests(unittest.TestCase):

    def test_primary_groups_are_exclusive_but_finalmesh_is_overlay(self):
        state = AssignmentState()
        service = AssignmentService(state)
        service.add_to_group("cloth", ["/abc/coat"])
        service.add_to_group("output", ["/abc/coat"])
        service.add_to_group("finalmesh", ["/abc/coat", "/abc/body"])

        self.assertEqual(state.cloth_objects, [])
        self.assertEqual(state.output_objects, ["/abc/coat"])
        self.assertEqual(state.finalmesh_objects, ["/abc/coat", "/abc/body"])
        self.assertEqual(service.finalmesh_only(), ["/abc/body"])

    def test_part_assignment_moves_between_parts(self):
        state = AssignmentState()
        service = AssignmentService(state)
        service.add_to_part("coat", ["/abc/piece_a", "/abc/piece_b"])
        service.add_to_part("skirt", ["/abc/piece_b"])

        self.assertEqual(state.cloth_parts["coat"], ["/abc/piece_a"])
        self.assertEqual(state.cloth_parts["skirt"], ["/abc/piece_b"])

    def test_classify_objects_supports_finalmesh_rules(self):
        state = classify_objects(
            ["/char/coat_low", "/char/render_geo", "/char/final_body"],
            {
                "output": ["render"],
                "finalmesh": ["final"],
                "cloth_parts": {"coat": ["coat"]},
            },
        )

        self.assertEqual(state.output_objects, ["/char/render_geo"])
        self.assertEqual(state.finalmesh_objects, ["/char/final_body"])
        self.assertEqual(state.cloth_parts["coat"], ["/char/coat_low"])


class WarpPlanTests(unittest.TestCase):

    def test_plans_all_parts_not_only_active_part(self):
        plans = plan_warp_for_all_parts(
            {
                "coat": ["/cloth/coat_low"],
                "pants": ["/cloth/pants_low"],
            },
            ["/out/coat_geo", "/out/pants_geo"],
            match_mode="exact_suffix",
        )

        self.assertEqual([item.part_name for item in plans], ["coat", "pants"])
        self.assertEqual(matched_part_names(plans), ["coat", "pants"])

    def test_plan_marks_empty_part_without_matching(self):
        plans = plan_warp_for_all_parts(
            {"coat": []},
            ["/out/coat_geo"],
        )

        self.assertEqual(plans[0].status, "empty_part")
        self.assertFalse(plans[0].has_matches)


class PreviewProfileTests(unittest.TestCase):

    def test_default_maya_match_profile_is_serializable(self):
        profile = default_maya_match_profile()
        restored = PreviewProfile.from_dict(profile.to_dict())

        self.assertEqual(restored.name, "Maya Viewport 2.0 Match")
        self.assertEqual(restored.camera["resolution_x"], 1920)
        self.assertEqual(restored.capture["file_pattern"], "$HIP/preview/$OS.$F4.jpg")

    def test_profile_warnings_identify_missing_match_critical_fields(self):
        warnings = profile_warnings(default_maya_match_profile())

        self.assertIn("Camera path is empty.", warnings)
        self.assertIn("Frame range is incomplete.", warnings)


@unittest.skipIf(hou is None, "Houdini is unavailable")
class FinalMeshBuilderTests(unittest.TestCase):

    def test_builds_finalmesh_diff_nodes_without_forcing_manual_rewire(self):
        obj = hou.node("/obj")
        geo = obj.createNode("geo", "v2_finalmesh_builder_test")
        try:
            source = geo.createNode("null", "SOURCE")
            result = ensure_finalmesh_diff_nodes(
                geo.path(),
                source.path(),
                ["/char/body_geo"],
            )

            self.assertFalse(result["error"])
            self.assertEqual(len(result["items"]), 1)
            item = result["items"][0]
            blast = hou.node(item["blast"])
            null_node = hou.node(item["null"])
            self.assertIsNotNone(blast)
            self.assertIsNotNone(null_node)
            self.assertEqual(blast.parm("group").evalAsString(), "body_geo")
            self.assertEqual(blast.parm("negate").eval(), 1)
            self.assertEqual(null_node.input(0), blast)

            manual = geo.createNode("null", "MANUAL_INSERT")
            null_node.setInput(0, manual)
            second = ensure_finalmesh_diff_nodes(
                geo.path(),
                source.path(),
                ["/char/body_geo"],
            )
            self.assertTrue(second["items"][0]["preserved"])
            self.assertEqual(null_node.input(0), manual)
        finally:
            geo.destroy()


@unittest.skipIf(hou is None, "Houdini is unavailable")
class AssignmentWriterTests(unittest.TestCase):

    def test_updates_existing_marker_nodes_without_creating_nodes(self):
        obj = hou.node("/obj")
        geo = obj.createNode("geo", "v2_assignment_writer_test")
        try:
            marker = geo.createNode("null", "FINALMESH_MARKER")
            template = hou.StringParmTemplate("objectPath", "Object Path", 1)
            marker.addSpareParmTuple(template)
            cfg = {
                "abc_groups": {
                    "finalmesh": {
                        "alembic": marker.path(),
                        "object_path_parm": "objectPath",
                    }
                }
            }

            result = set_group_object_paths(
                cfg,
                "finalmesh",
                ["/char/body_geo", "/char/cloth_geo"],
            )

            self.assertTrue(result["ok"])
            self.assertEqual(marker.parm("objectPath").evalAsString(), "/char/body_geo /char/cloth_geo")
            self.assertIsNone(geo.node("finalmesh"))
        finally:
            geo.destroy()

    def test_syncs_finalmesh_and_finalmesh_only_marker_nodes(self):
        obj = hou.node("/obj")
        geo = obj.createNode("geo", "v2_finalmesh_diff_writer_test")
        try:
            finalmesh = geo.createNode("null", "FINALMESH")
            finalmesh_only = geo.createNode("null", "FINALMESH_ONLY")
            template = hou.StringParmTemplate("objectPath", "Object Path", 1)
            finalmesh.addSpareParmTuple(template)
            finalmesh_only.addSpareParmTuple(template)
            cfg = {
                "abc_groups": {
                    "finalmesh": {
                        "alembic": finalmesh.path(),
                        "object_path_parm": "objectPath",
                    },
                    "finalmesh_only": {
                        "alembic": finalmesh_only.path(),
                        "object_path_parm": "objectPath",
                    },
                }
            }
            state = AssignmentState()
            state.finalmesh_objects = ["/char/body_geo", "/char/coat_geo"]

            result = sync_finalmesh_diff_groups(
                cfg,
                state,
                ["/char/body_geo"],
            )

            self.assertTrue(result["finalmesh"]["ok"])
            self.assertTrue(result["finalmesh_only"]["ok"])
            self.assertEqual(finalmesh.parm("objectPath").evalAsString(), "/char/body_geo /char/coat_geo")
            self.assertEqual(finalmesh_only.parm("objectPath").evalAsString(), "/char/body_geo")
        finally:
            geo.destroy()

    def test_writes_finalmesh_only_result_to_existing_blast_group(self):
        obj = hou.node("/obj")
        geo = obj.createNode("geo", "v2_finalmesh_only_blast_test")
        try:
            blast = geo.createNode("blast", "blast_finalmesh_only")

            result = set_blast_group_paths(
                blast.path(),
                ["/char/body_geo", "/char/prop/extra_geo"],
            )

            self.assertTrue(result["ok"])
            self.assertEqual(blast.parm("group").evalAsString(), "body_geo extra_geo")
        finally:
            geo.destroy()


if __name__ == "__main__":
    unittest.main()
