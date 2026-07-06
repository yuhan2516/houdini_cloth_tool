# -*- coding: utf-8 -*-

import fnmatch

try:
    import hou
except Exception:
    hou = None

try:
    import soputils
    import toolutils
except Exception:
    soputils = None
    toolutils = None

from . import abc_parser


class NodeManager(object):
    def __init__(self, node_config=None):
        self.node_config = node_config or {}

    def get_node(self, node_path):
        if hou is None or not node_path:
            return None
        return hou.node(node_path)

    def validate_required_nodes(self):
        missing = []

        for group_name, data in self.node_config.get("abc_groups", {}).items():
            path = data.get("alembic", "")
            if path and self.get_node(path) is None:
                missing.append(("abc_groups.{}.alembic".format(group_name), path))

        for key in ("alembic_node", "solver_node", "top_network"):
            path = self.node_config.get(key, "")
            if path and self.get_node(path) is None:
                missing.append((key, path))

        for part_name, data in self.node_config.get("parts", {}).items():
            for key in ("blast", "primitive_group", "constraint_group", "vellumcloth"):
                path = data.get(key, "")
                if path and self.get_node(path) is None:
                    missing.append(("{}.{}".format(part_name, key), path))

        return missing

    def set_node_parm(self, node_path, parm_name, value):
        node = self.get_node(node_path)
        if node is None:
            return False
        parm = node.parm(parm_name)
        if parm is None:
            return False
        parm.set(value)
        return True

    def get_node_parm(self, node_path, parm_name, default=None):
        node = self.get_node(node_path)
        if node is None:
            return default
        parm = node.parm(parm_name)
        if parm is None:
            return default
        try:
            return parm.eval()
        except Exception:
            return default

    def set_abc_file_for_all_groups(self, abc_path):
        result = {}
        for group_name in ("collision", "cloth", "output"):
            result[group_name] = self.set_abc_group_file(group_name, abc_path)
        return result

    def set_abc_group_file(self, group_name, abc_path):
        data = self.node_config.get("abc_groups", {}).get(group_name, {})
        node_path = data.get("alembic", "") or self.node_config.get("alembic_node", "")
        parm_name = data.get("file_parm", "fileName")
        return self.set_node_parm(node_path, parm_name, abc_path)

    def get_abc_group_node_path(self, group_name):
        data = self.node_config.get("abc_groups", {}).get(group_name, {})
        return data.get("alembic", "") or self.node_config.get("alembic_node", "")

    def pick_geometry_paths(self, node_path, prompt="Select Alembic geometry"):
        """Pick primitives in Houdini's viewport and return their path values."""
        if hou is None or soputils is None or toolutils is None:
            return None
        node = self.get_node(node_path)
        if node is None or node.geometry() is None:
            return None
        geometry = node.geometry()
        path_attrib = geometry.findPrimAttrib("path")
        if path_attrib is None:
            return None
        pane = toolutils.sceneViewer()
        if pane is None:
            return None

        state = {}
        soputils.stashViewportState(pane, node, state)
        old_group_mask = pane.groupListMask()
        old_group_picking = pane.isGroupPicking()
        try:
            pane.setPickGeometryType(hou.geometryType.Primitives)
            pane.setGroupPicking(True)
            pane.setGroupListMask("@path *")
            pane.setPickingCurrentNode(False)
            pane.setPwd(node.parent())
            node.setDisplayFlag(True)
            hou.ui.waitUntil(lambda: True)
            geometry_selection = pane.selectGeometry(
                prompt=prompt + ". Press Enter when done.",
                use_existing_selection=False,
                geometry_types=[hou.geometryType.Primitives],
                allow_obj_sel=False,
                allow_other_sops=False
            )
            if geometry_selection is None:
                return None
            selections = geometry_selection.selections()
            if not selections:
                return []
            paths = []
            for prim in selections[0].prims(geometry):
                value = prim.stringAttribValue(path_attrib)
                if value and value not in paths:
                    paths.append(value)
            return paths
        except Exception:
            return None
        finally:
            pane.setGroupListMask(old_group_mask)
            pane.setGroupPicking(old_group_picking)
            soputils.restoreViewportState(pane, node, state)

    def set_abc_group_object_paths(self, group_name, object_paths):
        data = self.node_config.get("abc_groups", {}).get(group_name, {})
        node_path = data.get("alembic", "") or self.node_config.get("alembic_node", "")
        parm_name = data.get("object_path_parm", "objectPath")
        expression = abc_parser.object_paths_to_object_path_expression(object_paths)
        return self.set_node_parm(node_path, parm_name, expression)

    def get_abc_group_object_paths(self, group_name, all_objects):
        data = self.node_config.get("abc_groups", {}).get(group_name, {})
        node_path = data.get("alembic", "") or self.node_config.get("alembic_node", "")
        parm_name = data.get("object_path_parm", "objectPath")
        node = self.get_node(node_path)
        if node is None or node.parm(parm_name) is None:
            return None
        expression = self.get_node_parm(node_path, parm_name, "")
        return self._resolve_path_expression(expression, all_objects, False)

    def read_classification_nodes(self, all_objects):
        result = {"parts": {}}
        for group_name in ("collision", "output"):
            paths = self.get_abc_group_object_paths(group_name, all_objects)
            if paths is not None:
                result[group_name] = paths
        for part_name, part_data in self.node_config.get("parts", {}).items():
            node = self.get_node(part_data.get("blast", ""))
            parm_name = part_data.get("blast_group_parm", "group")
            if node is None or node.parm(parm_name) is None:
                continue
            expression = self.get_node_parm(
                part_data.get("blast", ""),
                parm_name,
                ""
            )
            result["parts"][part_name] = self._resolve_path_expression(
                expression, all_objects, True
            )
        return result

    def sync_classification_nodes(self, asset_data):
        result = {
            "collision": self.set_abc_group_object_paths("collision", asset_data.collision_objects),
            "cloth": self.set_abc_group_object_paths("cloth", self._all_cloth_objects(asset_data)),
            "output": self.set_abc_group_object_paths("output", asset_data.output_objects),
            "parts": {}
        }
        for part_name, object_paths in asset_data.cloth_parts.items():
            result["parts"][part_name] = self.sync_part_nodes(part_name, object_paths)
        return result

    def sync_part_nodes(self, part_name, object_paths):
        part_data = self.node_config.get("parts", {}).get(part_name, {})
        group_expression = abc_parser.object_paths_to_group_expression(object_paths)
        result = {}

        result["blast"] = self.set_node_parm(
            part_data.get("blast", ""),
            part_data.get("blast_group_parm", "group"),
            group_expression
        )
        result["primitive_group"] = self.set_node_parm(
            part_data.get("primitive_group", ""),
            part_data.get("primitive_group_parm", "groupname"),
            group_expression
        )
        result["constraint_group"] = self.set_node_parm(
            part_data.get("constraint_group", ""),
            part_data.get("constraint_group_parm", "groupname"),
            group_expression
        )
        return result

    def set_blast_group(self, part_name, group_names):
        return self.sync_part_nodes(part_name, group_names).get("blast", False)

    def get_vellum_node_path(self, part_name):
        return (
            self.node_config
            .get("parts", {})
            .get(part_name, {})
            .get("vellumcloth", "")
        )

    def pick_node_path(self, start_node_path="/obj"):
        if hou is None:
            return ""
        try:
            picked = hou.ui.selectNode(initial_node=start_node_path)
            return picked or ""
        except Exception:
            return ""

    def jump_to_node(self, node_path):
        if hou is None:
            return False
        node = self.get_node(node_path)
        if node is None:
            return False
        node.setSelected(True, clear_all_selected=True)
        try:
            pane = hou.ui.paneTabOfType(hou.paneTabType.NetworkEditor)
            if pane is not None:
                pane.setCurrentNode(node)
                pane.homeToSelection()
        except Exception:
            pass
        return True

    def _all_cloth_objects(self, asset_data):
        seen = set()
        result = []
        for object_paths in asset_data.cloth_parts.values():
            for object_path in object_paths:
                if object_path not in seen:
                    seen.add(object_path)
                    result.append(object_path)
        if result:
            return result
        return [
            object_path for object_path in asset_data.all_objects
            if object_path not in asset_data.collision_objects
            and object_path not in asset_data.output_objects
        ]

    def _resolve_path_expression(self, expression, all_objects, match_basename):
        if not expression:
            return []
        included = []
        excluded = []
        for raw_token in str(expression).split():
            is_exclude = raw_token.startswith("^")
            token = raw_token[1:] if is_exclude else raw_token
            matches = []
            for object_path in all_objects:
                candidate = abc_parser.object_basename(object_path) if match_basename else object_path
                if candidate == token or fnmatch.fnmatchcase(candidate, token):
                    matches.append(object_path)
            if not matches and not match_basename and not any(char in token for char in "*?["):
                parent_path = token.rstrip("/")
                while "/" in parent_path.strip("/"):
                    parent_path = parent_path.rsplit("/", 1)[0]
                    if parent_path in all_objects:
                        matches.append(parent_path)
                        break
            target = excluded if is_exclude else included
            for object_path in matches:
                if object_path not in target:
                    target.append(object_path)
        return [path for path in included if path not in excluded]
