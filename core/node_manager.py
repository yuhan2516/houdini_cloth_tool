# -*- coding: utf-8 -*-

import fnmatch
import json
import re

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
from .output_matcher import OutputMatcher


class NodeManager(object):
    STATE_USER_DATA_KEY = "houdini_cloth_tool_state"
    ROLE_USER_DATA_KEY = "houdini_cloth_tool_roles"
    # These are the only externally authored entry nodes that need a stable
    # identity across a HIP rename or network move.  Generated part nodes are
    # recovered from cloth_parts_root by their managed naming convention.
    SCENE_ROLE_BINDINGS = (
        ("full_abc", ("alembic_node",)),
        ("full_abc_display", ("alembic_display",)),
        ("collision_abc", ("abc_groups", "collision", "alembic")),
        ("collision_display", ("abc_groups", "collision", "display")),
        ("cloth_abc", ("abc_groups", "cloth", "alembic")),
        ("cloth_display", ("abc_groups", "cloth", "display")),
        ("output_abc", ("abc_groups", "output", "alembic")),
        ("output_display", ("abc_groups", "output", "display")),
        ("cloth_parts_root", ("cloth_parts_root",)),
        ("solver", ("solver_node",)),
        ("top_network", ("top_network",)),
        ("warp_dynamic_source", ("warp_dynamic_source",)),
        ("warp_output_source", ("warp_output_source",)),
        ("hair_abc", ("hair_abc_node",)),
        ("hair_display", ("hair_display_node",)),
        ("hair_root", ("hair_root",)),
    )

    def __init__(self, node_config=None):
        self.node_config = node_config or {}
        self.last_version_outputs = {}
        self.output_matcher = OutputMatcher()
        self.output_match_overrides = {}
        self.output_match_exclusions = []
        self.output_match_auto_disabled_parts = []
        self.output_match_cardinality = "one_to_one"

    def set_output_match_rules(self, rules):
        self.output_matcher.set_rules(rules or {})

    def set_output_match_manual(
            self, overrides=None, exclusions=None, cardinality=None, disabled_parts=None):
        self.output_match_overrides = dict(overrides or {})
        self.output_match_exclusions = list(exclusions or [])
        self.output_match_auto_disabled_parts = list(disabled_parts or [])
        if cardinality:
            self.output_match_cardinality = cardinality

    def get_node(self, node_path):
        if hou is None or not node_path:
            return None
        try:
            node = hou.node(node_path)
            if node is not None:
                node.path()
            return node
        except Exception:
            return None

    def bind_scene_node_roles(self):
        """Persist configured entry-node roles on nodes in the current HIP.

        Rebinding a role removes that role from any old node first, so copied
        or reconfigured networks do not leave ambiguous role markers behind.
        This intentionally updates node user data only; node_paths.json remains
        a reusable template rather than scene-specific deployment state.
        """
        result = {"bound": {}, "missing": [], "cleared": []}
        if hou is None:
            return result
        existing = self._scene_role_nodes()
        for role, key_path in self.SCENE_ROLE_BINDINGS:
            configured_path = self._get_config_path(key_path)
            node = self.get_node(configured_path)
            if node is None:
                result["missing"].append(role)
                continue
            for old_node in existing.get(role, []):
                if old_node.path() == node.path():
                    continue
                roles = self._node_roles(old_node)
                if role in roles:
                    roles.remove(role)
                    self._set_node_roles(old_node, roles)
                    result["cleared"].append(role)
            roles = self._node_roles(node)
            if role not in roles:
                roles.append(role)
                self._set_node_roles(node, roles)
            result["bound"][role] = node.path()
        return result

    def auto_locate_scene_nodes(self):
        """Restore configured entry paths from role tags stored in the HIP.

        A role is adopted only when it has a single candidate, or when the
        configured path is one of the candidates.  Ambiguous copied tags are
        reported without guessing, leaving the artist in control.
        """
        result = {"updated": {}, "unchanged": {}, "ambiguous": {}, "missing": []}
        if hou is None:
            return result
        tagged_nodes = self._scene_role_nodes()
        for role, key_path in self.SCENE_ROLE_BINDINGS:
            candidates = tagged_nodes.get(role, [])
            configured_path = self._get_config_path(key_path)
            configured_node = self.get_node(configured_path)
            selected = None
            if configured_node is not None:
                for candidate in candidates:
                    if candidate.path() == configured_node.path():
                        selected = configured_node
                        break
            if selected is None and len(candidates) == 1:
                selected = candidates[0]
            if selected is None:
                if len(candidates) > 1:
                    result["ambiguous"][role] = sorted(node.path() for node in candidates)
                elif not candidates:
                    result["missing"].append(role)
                continue
            selected_path = selected.path()
            if selected_path == configured_path:
                result["unchanged"][role] = selected_path
            else:
                self._set_config_path(key_path, selected_path)
                result["updated"][role] = selected_path
        return result

    def has_scene_role_bindings(self):
        """Whether this HIP owns role-tagged entry nodes for scene-local paths."""
        # This is called by ordinary save/build actions, so avoid a full scene
        # traversal here.  Auto Locate performs that traversal once when the
        # panel opens or the artist requests it.
        for role, key_path in self.SCENE_ROLE_BINDINGS:
            node = self.get_node(self._get_config_path(key_path))
            if node is not None and role in self._node_roles(node):
                return True
        return False

    def _get_config_path(self, key_path):
        value = self.node_config
        for key in key_path:
            if not isinstance(value, dict):
                return ""
            value = value.get(key, "")
        return value if isinstance(value, str) else ""

    def _set_config_path(self, key_path, node_path):
        target = self.node_config
        for key in key_path[:-1]:
            target = target.setdefault(key, {})
        target[key_path[-1]] = node_path

    def _scene_role_nodes(self):
        result = {}
        if hou is None:
            return result
        root = self.get_node("/")
        if root is None:
            return result
        nodes = [root]
        try:
            nodes.extend(root.allSubChildren())
        except Exception:
            pass
        for node in nodes:
            for role in self._node_roles(node):
                result.setdefault(role, []).append(node)
        return result

    def _node_roles(self, node):
        if node is None:
            return []
        try:
            payload = node.userData(self.ROLE_USER_DATA_KEY)
        except Exception:
            payload = ""
        if not payload:
            return []
        try:
            roles = json.loads(payload)
        except Exception:
            roles = [payload]
        if not isinstance(roles, (list, tuple)):
            roles = [roles]
        return sorted(set(str(role) for role in roles if role))

    def _set_node_roles(self, node, roles):
        if node is None:
            return False
        normalized = sorted(set(str(role) for role in roles if role))
        try:
            if normalized:
                node.setUserData(self.ROLE_USER_DATA_KEY, json.dumps(normalized))
            else:
                node.destroyUserData(self.ROLE_USER_DATA_KEY)
            return True
        except Exception:
            return False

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
            for key in (
                "blast",
                "display_null",
                "attribute_wrangle",
                "attribute_paint",
                "vlp_trans",
                "time_blend",
                "point_velocity",
                "primitive_group",
                "constraint_group",
                "vellumconstraint_attach",
                "vellumconstraint_pin",
                "vellumpack",
                "output_blast",
                "vlp_warp",
                "pointdeform",
                "vellumcloth",
            ):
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
        try:
            parm.deleteAllKeyframes()
        except Exception:
            pass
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

    def get_abc_file_path(self):
        candidates = [self.node_config.get("alembic_node", "")]
        for group_name in ("cloth", "collision", "output"):
            data = self.node_config.get("abc_groups", {}).get(group_name, {})
            candidates.append(data.get("alembic", ""))
            candidates.append(data.get("display", ""))
        for node_path in candidates:
            node = self.get_node(node_path)
            if node is None:
                continue
            for parm_name in ("fileName", "filename", "file", "abcfile"):
                value = self.get_node_parm(node.path(), parm_name, "")
                if value:
                    return value
        return ""

    def get_abc_group_node_path(self, group_name):
        data = self.node_config.get("abc_groups", {}).get(group_name, {})
        return data.get("alembic", "") or self.node_config.get("alembic_node", "")

    def get_abc_group_display_node_path(self, group_name):
        data = self.node_config.get("abc_groups", {}).get(group_name, {})
        return (
            data.get("display", "")
            or data.get("alembic", "")
            or self.node_config.get("alembic_node", "")
        )

    def get_full_abc_node_path(self):
        return self.node_config.get("alembic_node", "")

    def get_full_abc_display_node_path(self):
        return self.node_config.get("alembic_display", "") or self.get_full_abc_node_path()

    def get_cloth_parts_root_path(self):
        return self.node_config.get("cloth_parts_root", "/obj/xuezu_cloth/cloth_out")

    def get_hair_abc_node_path(self):
        return self.node_config.get("hair_abc_node", "/obj/xuezu/alembic27")

    def get_hair_display_node_path(self):
        return self.node_config.get("hair_display_node", "/obj/xuezu/hair")

    def get_hair_root_path(self):
        return self.node_config.get("hair_root", "/obj/xuezu_hair/hair_out")

    def get_hair_abc_file_path(self):
        configured_path = self.node_config.get("hair_abc_path", "")
        if configured_path:
            return configured_path
        node = self.get_node(self.get_hair_abc_node_path())
        if node is None:
            return ""
        for parm_name in ("fileName", "filename", "file", "abcfile"):
            value = self.get_node_parm(node.path(), parm_name, "")
            if value:
                return value
        return ""

    def set_hair_abc_file_path(self, abc_path):
        self.node_config["hair_abc_path"] = abc_path or ""
        node = self.get_node(self.get_hair_abc_node_path())
        if node is None:
            return False
        for parm_name in ("fileName", "filename", "file", "abcfile"):
            if node.parm(parm_name) is not None:
                return self.set_node_parm(node.path(), parm_name, abc_path or "")
        return False

    def get_part_display_node_path(self, part_name):
        configured = (
            self.node_config
            .get("parts", {})
            .get(part_name, {})
            .get("display_null", "")
        )
        configured_node = self.get_node(configured)
        if configured_node is not None and configured_node.type().name() == "null":
            return configured
        null_node = self.ensure_part_display_null(part_name)
        if null_node is not None:
            return null_node.path()
        return (
            self.node_config
            .get("parts", {})
            .get(part_name, {})
            .get("blast", "")
        )

    def get_part_blast_node_path(self, part_name):
        blast = self.ensure_part_blast_node(part_name)
        if blast is not None:
            return blast.path()
        return (
            self.node_config
            .get("parts", {})
            .get(part_name, {})
            .get("blast", "")
        )

    def ensure_part_blast_node(self, part_name):
        """Ensure a Blast node exists downstream of the configured cloth parts root."""
        if hou is None or not part_name:
            return None
        part_data = self.node_config.setdefault("parts", {}).setdefault(part_name, {})
        configured = part_data.get("blast", "")
        configured_node = self.get_node(configured)
        if configured_node is not None:
            self._configure_blast_keep_selected(configured_node)
            return configured_node
        root = self.ensure_cloth_parts_root_node()
        if root is None:
            return None
        parent = root.parent()
        if parent is None:
            return None
        node_name = self._part_node_name("blast", part_name)
        blast = parent.node(node_name)
        if blast is not None and blast.type().name() != "blast":
            return None
        created = False
        if blast is None:
            try:
                blast = parent.createNode("blast", node_name)
                created = True
            except Exception:
                return None
        try:
            blast.setInput(0, root)
        except Exception:
            pass
        if created:
            try:
                blast.setPosition(self._part_layout_position(part_name, root, 1))
            except Exception:
                pass
        part_data["blast"] = blast.path()
        part_data.setdefault("blast_group_parm", "group")
        self._configure_blast_keep_selected(blast)
        return blast

    def ensure_cloth_parts_root_node(self):
        root_path = self.get_cloth_parts_root_path()
        root = self.get_node(root_path)
        if root is not None or hou is None or not root_path:
            return root
        parent_path, node_name = root_path.rsplit("/", 1) if "/" in root_path else ("", root_path)
        parent = self.get_node(parent_path)
        if parent is None:
            return None
        try:
            root = parent.createNode("null", self._safe_node_name(node_name))
            root.setDisplayFlag(False)
            return root
        except Exception:
            return None

    def ensure_hair_root_node(self):
        root_path = self.get_hair_root_path()
        root = self.get_node(root_path)
        if root is not None or hou is None or not root_path:
            return root
        parent_path, node_name = root_path.rsplit("/", 1) if "/" in root_path else ("", root_path)
        parent = self.get_node(parent_path)
        if parent is None:
            obj = self.get_node("/obj")
            if obj is None:
                return None
            try:
                parent = obj.createNode("geo", self._safe_node_name(parent_path.rsplit("/", 1)[-1]))
            except Exception:
                return None
        try:
            root = parent.createNode("null", self._safe_node_name(node_name))
            root.setDisplayFlag(False)
            return root
        except Exception:
            return None

    def ensure_part_display_null(self, part_name):
        """Ensure a same-named Null exists downstream of the part's Blast node."""
        if hou is None or not part_name:
            return None
        part_data = self.node_config.setdefault("parts", {}).setdefault(part_name, {})
        blast = self.ensure_part_blast_node(part_name)
        if blast is None:
            return None
        parent = blast.parent()
        node_name = self._part_node_name("null", part_name)
        display_null = parent.node(node_name) if parent is not None else None
        if display_null is not None and display_null.type().name() != "null":
            return None
        created = False
        if display_null is None:
            try:
                display_null = parent.createNode("null", node_name)
                created = True
            except Exception:
                return None
        try:
            display_null.setInput(0, blast)
        except Exception:
            pass
        if created:
            try:
                display_null.setPosition(blast.position() + hou.Vector2(0, -1.4))
            except Exception:
                pass
        self.node_config.setdefault("parts", {}).setdefault(part_name, {})[
            "display_null"
        ] = display_null.path()
        return display_null

    def ensure_part_preparation_nodes(self, part_name):
        """Ensure wrangle and paint prep nodes exist after the part group nodes."""
        if hou is None or not part_name:
            return None, None
        part_data = self.node_config.setdefault("parts", {}).setdefault(part_name, {})
        primitive_group, constraint_group = self.ensure_part_group_nodes(part_name)
        prep_input = constraint_group or primitive_group or self.ensure_part_display_null(part_name)
        if prep_input is None:
            return None, None

        wrangle = self._ensure_sop_node(
            part_name,
            "attribute_wrangle",
            "attribwrangle",
            self._part_node_name("attribwrangle", part_name),
            prep_input,
        )
        wrangle_input = wrangle if wrangle is not None else prep_input
        paint = self._ensure_sop_node(
            part_name,
            "attribute_paint",
            "attribpaint",
            self._part_node_name("attribpaint", part_name),
            wrangle_input,
        )

        if wrangle is not None:
            part_data["attribute_wrangle"] = wrangle.path()
            part_data.setdefault("attribute_wrangle_group_parm", "group")
        if paint is not None:
            part_data["attribute_paint"] = paint.path()
            part_data.setdefault("attribute_paint_name_parm", "attribname1")
        return wrangle, paint

    def part_flow_specs(self):
        return [
            {
                "key": "display_null",
                "label": "Null",
                "type": "null",
                "configurable": False,
                "ui_visible": False,
            },
            {
                "key": "primitive_group",
                "label": "Primitive Group",
                "type": "groupcreate",
                "configurable": True,
                "ui_visible": False,
            },
            {
                "key": "constraint_group",
                "label": "Point Constraint Group",
                "type": "groupcreate",
                "configurable": True,
                "ui_visible": False,
            },
            {
                "key": "attribute_wrangle",
                "label": "Attribute Wrangle",
                "type": "attribwrangle",
                "configurable": True,
                "ui_visible": False,
            },
            {
                "key": "attribute_paint",
                "label": "Attribute Paint",
                "type": "attribpaint",
                "configurable": True,
                "ui_visible": True,
            },
            {
                "key": "vlp_trans",
                "label": "VLP Trans",
                "type": "vlp_trans",
                "configurable": True,
                "ui_visible": True,
            },
            {
                "key": "time_blend",
                "label": "Retime",
                "type": "retime",
                "node_name_type": "retime",
                "configurable": True,
                "ui_visible": False,
            },
            {
                "key": "point_velocity",
                "label": "Point Velocity",
                "type": "pointvelocity",
                "configurable": True,
                "ui_visible": False,
            },
            {
                "key": "vellumcloth",
                "label": "Vellum Cloth",
                "type": "vellumconstraints",
                "node_name_type": "vellumcloth",
                "constrainttype": "cloth",
                "configurable": True,
                "ui_visible": False,
            },
            {
                "key": "vellumconstraint_attach",
                "label": "Attach to Geometry",
                "type": "vellumconstraints",
                "node_name_type": "vellumconstraint_attachtogeometry",
                "constrainttype": "attach",
                "configurable": True,
                "ui_visible": True,
            },
            {
                "key": "vellumconstraint_pin",
                "label": "Pin to Target",
                "type": "vellumconstraints",
                "node_name_type": "vellumconstraint_pintotarget",
                "constrainttype": "pin",
                "configurable": True,
                "ui_visible": False,
            },
            {
                "key": "vellumpack",
                "label": "Vellum Pack",
                "type": "vellumpack",
                "configurable": True,
                "ui_visible": False,
            },
        ]

    def ensure_part_flow_nodes(self, part_name):
        """Ensure the single-part pre-solver node chain exists after null_<part>."""
        if hou is None or not part_name:
            return {}
        self.ensure_part_group_nodes(part_name)
        self.ensure_part_preparation_nodes(part_name)
        part_data = self.node_config.setdefault("parts", {}).setdefault(part_name, {})
        previous = self.get_node(part_data.get("attribute_paint", ""))
        result = {}
        for spec in self.part_flow_specs():
            key = spec.get("key")
            if key in (
                "display_null",
                "primitive_group",
                "constraint_group",
                "attribute_wrangle",
                "attribute_paint",
            ):
                node = self.get_node(part_data.get(key, ""))
                result[key] = node
                continue
            if previous is None:
                result[key] = None
                continue
            node_type = spec.get("type")
            node_name_type = spec.get("node_name_type") or node_type
            node = self._ensure_sop_node(
                part_name,
                key,
                node_type,
                self._part_node_name(node_name_type, part_name),
                previous,
            )
            if node is not None:
                part_data[key] = node.path()
                self._apply_flow_node_enabled(part_name, key, node)
                previous = node
            result[key] = node
        self._configure_part_flow_parameters(part_name)
        self._connect_part_vellum_second_inputs(part_name)
        self.ensure_part_network_box(part_name)
        return result

    def parse_hair_curve_groups(self, paths=None, group_level=None):
        if paths:
            return self.group_hair_curve_paths(paths, group_level=group_level)
        abc_path = self.get_hair_abc_file_path()
        if not abc_path:
            return {}
        paths = abc_parser.parse_abc_file(abc_path)
        return self.group_hair_curve_paths(paths, group_level=group_level)

    def group_hair_curve_paths(self, paths, group_level=None):
        leaves = self._leaf_only_object_paths(paths)
        group_level = group_level or self.node_config.get("hair_group_level", "parent")
        groups = {}
        for path in leaves:
            group_name = self._hair_group_name_from_path(path, group_level)
            groups.setdefault(group_name, [])
            if path not in groups[group_name]:
                groups[group_name].append(path)
        return {
            group_name: sorted(group_paths)
            for group_name, group_paths in sorted(groups.items())
        }

    def build_hair_groups(self, paths=None, group_level=None):
        if hou is None:
            return {"created": False, "groups": {}}
        groups = self.parse_hair_curve_groups(paths=paths, group_level=group_level)
        if not groups:
            return {"created": False, "groups": {}}
        root = self.ensure_hair_root_node()
        if root is None:
            return {"created": False, "groups": groups}
        hair_data = self.node_config.setdefault("hair", {})
        hair_data["abc_node"] = self.get_hair_abc_node_path()
        hair_data["display_node"] = self.get_hair_display_node_path()
        hair_data["root"] = self.get_hair_root_path()
        hair_data["abc_path"] = self.get_hair_abc_file_path()
        hair_data["group_level"] = group_level or self.node_config.get("hair_group_level", "parent")
        hair_data["selected_paths"] = list(paths or self.node_config.get("hair_selected_paths", []) or [])
        hair_groups = hair_data.setdefault("groups", {})
        result = {}
        for index, group_name in enumerate(sorted(groups)):
            result[group_name] = self._ensure_hair_group_nodes(
                root,
                group_name,
                groups[group_name],
                index,
                len(groups)
            )
            hair_groups[group_name] = result[group_name]
        merge_node = self._ensure_hair_merge_node(root, result)
        hair_data["merge"] = merge_node.path() if merge_node is not None else ""
        return {
            "created": True,
            "groups": result,
            "merge": merge_node.path() if merge_node is not None else "",
        }

    def _ensure_hair_group_nodes(self, root, group_name, object_paths, index, total_count):
        parent = root.parent()
        if parent is None:
            return {}
        safe_group = self._safe_node_name(group_name)
        blast = self._ensure_child_sop_node(
            parent,
            "blast",
            "blast_{}".format(safe_group),
            root,
            self._hair_layout_position(root, index, total_count, 1)
        )
        if blast is not None:
            group_pattern = self._hair_group_pattern(group_name, object_paths)
            self._set_node_parm_if_exists(
                blast,
                "group",
                group_pattern
            )
            self._configure_blast_keep_selected(blast)
        else:
            group_pattern = self._hair_group_pattern(group_name, object_paths)
        group_input = blast if blast is not None else root
        self._rename_existing_child_node(
            parent,
            "group_{}".format(safe_group),
            "grp_{}".format(safe_group),
            ("groupcreate", "group")
        )
        group_node = self._ensure_child_group_node(
            parent,
            "grp_{}".format(safe_group),
            group_input,
            self._hair_layout_position(root, index, total_count, 2)
        )
        group_value = self._hair_group_token(group_name)
        if group_node is not None:
            self._set_node_parm_if_exists(group_node, "groupname", group_value)
            self._set_menu_parm_if_valid(group_node, "grouptype", "primitive")
            self._set_node_parm_if_exists(group_node, "basegroup", "")
        null_input = group_node if group_node is not None else group_input
        null_node = self._ensure_child_sop_node(
            parent,
            "null",
            "null_{}".format(safe_group),
            null_input,
            self._hair_layout_position(root, index, total_count, 3)
        )
        return {
            "name": group_name,
            "object_paths": list(object_paths),
            "blast": blast.path() if blast is not None else "",
            "group": group_node.path() if group_node is not None else "",
            "null": null_node.path() if null_node is not None else "",
            "group_name": group_value,
            "group_pattern": group_pattern,
        }

    def _ensure_hair_merge_node(self, root, group_results):
        parent = root.parent() if root is not None else None
        if parent is None:
            return None
        merge = parent.node("merge_hair")
        created = False
        if merge is not None and not self._node_type_matches(merge, "merge"):
            return None
        if merge is None:
            try:
                merge = parent.createNode("merge", "merge_hair")
                created = True
            except Exception:
                return None
        null_nodes = []
        for group_name in sorted(group_results or {}):
            null_node = self.get_node(group_results[group_name].get("null", ""))
            if null_node is not None:
                null_nodes.append(null_node)
        try:
            for input_index, _input in enumerate(merge.inputs()):
                merge.setInput(input_index, None)
            for input_index, null_node in enumerate(null_nodes):
                merge.setInput(input_index, null_node)
        except Exception:
            pass
        if created:
            try:
                merge.setPosition(self._hair_layout_position(root, 0, 1, 4))
            except Exception:
                pass
        return merge

    def _rename_existing_child_node(self, parent, old_name, new_name, type_names=()):
        if parent is None or old_name == new_name:
            return False
        new_node = parent.node(new_name)
        old_node = parent.node(old_name)
        if new_node is not None or old_node is None:
            return False
        if type_names and old_node.type().name() not in type_names:
            return False
        try:
            old_node.setName(new_name, unique_name=False)
            return True
        except Exception:
            return False

    def _ensure_child_sop_node(self, parent, type_name, node_name, input_node, position):
        node = parent.node(node_name)
        created = False
        if node is not None and not self._node_type_matches(node, type_name):
            return None
        if node is None:
            try:
                node = parent.createNode(type_name, node_name)
                created = True
            except Exception:
                return None
        try:
            node.setInput(0, input_node)
        except Exception:
            pass
        if created:
            try:
                node.setPosition(position)
            except Exception:
                pass
        return node

    def _ensure_child_group_node(self, parent, node_name, input_node, position):
        node = parent.node(node_name)
        created = False
        if node is not None and node.type().name() not in ("groupcreate", "group"):
            return None
        if node is None:
            node = self._create_first_available(parent, ("groupcreate", "group"), node_name)
            created = node is not None
        if node is None:
            return None
        try:
            node.setInput(0, input_node)
        except Exception:
            pass
        if created:
            try:
                node.setPosition(position)
            except Exception:
                pass
        return node

    def _hair_layout_position(self, root, index, total_count, row):
        try:
            center = (total_count - 1) / 2.0 if total_count else 0.0
            return root.position() + hou.Vector2((index - center) * 3.0, -1.4 * row)
        except Exception:
            return hou.Vector2(index * 3.0, -1.4 * row)

    def _hair_group_name_from_path(self, path, group_level="parent"):
        normalized = str(path or "").replace("\\", "/").strip("/")
        parts = [part for part in normalized.split("/") if part]
        if group_level == "grandparent" and len(parts) >= 3:
            return parts[-3]
        if len(parts) >= 2:
            return parts[-2]
        if parts:
            return parts[-1]
        return "hair"

    def _hair_group_pattern(self, group_name, object_paths=None):
        prefixes = []
        target = str(group_name or "").replace("\\", "/").strip().strip("/")
        for object_path in object_paths or []:
            normalized = str(object_path or "").replace("\\", "/").strip("/")
            parts = [part for part in normalized.split("/") if part]
            if not parts:
                continue
            try:
                index = parts.index(target)
            except ValueError:
                continue
            prefix = "/" + "/".join(parts[:index + 1])
            if prefix not in prefixes:
                prefixes.append(prefix)
        if not prefixes:
            prefixes = ["/" + self._hair_group_token(group_name)]
        return " ".join("@path={}*".format(prefix) for prefix in prefixes)

    def _hair_group_token(self, group_name):
        token = str(group_name or "").replace("\\", "/").strip().strip("/")
        if not token:
            token = "hair"
        return self._safe_node_name(token.rsplit("/", 1)[-1])

    def _leaf_only_object_paths(self, paths):
        normalized_paths = []
        for path in paths or []:
            normalized = str(path).replace("\\", "/").rstrip("/")
            if normalized and normalized not in normalized_paths:
                normalized_paths.append(normalized)
        path_set = set(normalized_paths)
        return [
            path for path in normalized_paths
            if not any(other != path and other.startswith(path + "/") for other in path_set)
        ]

    def _configure_flow_node(self, part_name, node, spec):
        constraint_type = spec.get("constrainttype")
        if constraint_type:
            self._set_menu_parm_if_valid(node, "constrainttype", constraint_type)

    def _configure_part_flow_parameters(self, part_name):
        part_data = self.node_config.setdefault("parts", {}).setdefault(part_name, {})
        primitive_group_name = self._part_group_name("yifu", part_name)
        constraint_group_name = self._part_group_name("pin", part_name)
        glue_attribute_name = self._part_compact_name("glue", part_name)
        attach_enabled = self.part_flow_node_enabled(part_name, "vellumconstraint_attach")

        primitive_group = self.get_node(part_data.get("primitive_group", ""))
        constraint_group = self.get_node(part_data.get("constraint_group", ""))
        wrangle = self.get_node(part_data.get("attribute_wrangle", ""))
        paint = self.get_node(part_data.get("attribute_paint", ""))
        time_blend = self.get_node(part_data.get("time_blend", ""))
        vellumcloth = self.get_node(part_data.get("vellumcloth", ""))
        attach = self.get_node(part_data.get("vellumconstraint_attach", ""))
        pin = self.get_node(part_data.get("vellumconstraint_pin", ""))

        self._set_node_parm_if_exists(primitive_group, "groupname", primitive_group_name)
        self._set_node_parm_if_exists(primitive_group, "basegroup", "")
        self._set_menu_parm_if_valid(primitive_group, "grouptype", "primitive")
        self._set_node_parm_if_exists(constraint_group, "groupname", constraint_group_name)
        self._set_menu_parm_if_valid(constraint_group, "grouptype", "point")
        self._set_node_parm_if_exists(wrangle, "group", constraint_group_name)
        self._set_node_parm_if_exists(paint, "attribname1", glue_attribute_name)

        self._set_menu_parm_if_valid(time_blend, "evalmode", "shift")
        self._set_menu_parm_if_valid(time_blend, "mode", "shiftrange")
        self._set_node_parm_expression_if_exists(time_blend, "inputrangex", "$FSTART")
        self._set_node_parm_expression_if_exists(time_blend, "inputrangey", "$FEND")
        self._set_node_parm_expression_if_exists(time_blend, "firstframe", "$FSTART")
        self._set_node_parm_expression_if_exists(time_blend, "lastframe", "$FEND")

        self._set_menu_parm_if_valid(vellumcloth, "constrainttype", "cloth")
        self._set_node_parm_if_exists(vellumcloth, "group", primitive_group_name)
        self._set_menu_parm_if_valid(vellumcloth, "grouptype", "prims")
        self._set_node_parm_if_exists(
            vellumcloth,
            "pingroup",
            "" if attach_enabled else constraint_group_name
        )

        self._set_menu_parm_if_valid(attach, "constrainttype", "attach")
        self._set_node_parm_if_exists(attach, "group", constraint_group_name)
        self._set_menu_parm_if_valid(attach, "grouptype", "points")
        self._apply_flow_node_enabled(part_name, "vellumconstraint_attach", attach)

        self._set_menu_parm_if_valid(pin, "constrainttype", "pin")
        self._set_node_parm_if_exists(pin, "group", primitive_group_name)
        self._set_menu_parm_if_valid(pin, "grouptype", "prims")
        self._set_node_parm_if_exists(pin, "matchanimation", 1)
        self._set_menu_parm_if_valid(pin, "stretchstiffnessscalemode", "attrib")
        self._set_node_parm_if_exists(pin, "stretchstiffnessattrib", glue_attribute_name)

    def _connect_part_vellum_second_inputs(self, part_name):
        part_data = self.node_config.setdefault("parts", {}).setdefault(part_name, {})
        vellumcloth = self.get_node(part_data.get("vellumcloth", ""))
        attach = self.get_node(part_data.get("vellumconstraint_attach", ""))
        pin = self.get_node(part_data.get("vellumconstraint_pin", ""))
        vellumpack = self.get_node(part_data.get("vellumpack", ""))
        self._connect_second_input_from_output(attach, vellumcloth, 1)
        self._connect_second_input_from_output(pin, attach, 1)
        self._connect_second_input_from_output(vellumpack, pin, 1)

    def _connect_second_input_from_output(self, node, input_node, output_index=1):
        if node is None or input_node is None:
            return False
        try:
            node.setInput(1, input_node, output_index)
            return True
        except Exception:
            return False

    def _set_node_parm_if_exists(self, node, parm_name, value):
        parm = node.parm(parm_name) if node is not None else None
        if parm is None:
            return False
        try:
            parm.deleteAllKeyframes()
        except Exception:
            pass
        try:
            parm.set(value)
            return True
        except Exception:
            return False

    def _set_node_parm_expression_if_exists(self, node, parm_name, expression):
        parm = node.parm(parm_name) if node is not None else None
        if parm is None:
            return False
        try:
            parm.deleteAllKeyframes()
        except Exception:
            pass
        try:
            parm.setExpression(expression, hou.exprLanguage.Hscript)
            return True
        except Exception:
            try:
                parm.set(expression)
                return True
            except Exception:
                return False

    def _set_menu_parm_if_valid(self, node, parm_name, value):
        parm = node.parm(parm_name) if node is not None else None
        if parm is None:
            return False
        try:
            if value in parm.menuItems():
                parm.set(value)
                return True
        except Exception:
            pass
        try:
            parm.set(value)
            return True
        except Exception:
            return False

    def _apply_flow_node_enabled(self, part_name, key, node):
        enabled = self.part_flow_node_enabled(part_name, key)
        try:
            node.bypass(not enabled)
            return True
        except Exception:
            return False

    def part_flow_node_enabled(self, part_name, key):
        part_data = self.node_config.setdefault("parts", {}).setdefault(part_name, {})
        flow = part_data.setdefault("flow", {})
        node_flow = flow.setdefault(key, {})
        if "enabled" not in node_flow:
            node_flow["enabled"] = True
        return bool(node_flow.get("enabled", True))

    def set_part_flow_node_enabled(self, part_name, key, enabled):
        part_data = self.node_config.setdefault("parts", {}).setdefault(part_name, {})
        flow = part_data.setdefault("flow", {})
        flow.setdefault(key, {})["enabled"] = bool(enabled)
        node = self.get_node(part_data.get(key, ""))
        if node is not None:
            self._apply_flow_node_enabled(part_name, key, node)
        self._configure_part_flow_parameters(part_name)
        return node is not None

    def get_part_flow_vlp_mult(self, part_name):
        part_data = self.node_config.setdefault("parts", {}).setdefault(part_name, {})
        node = self.get_node(part_data.get("vlp_trans", ""))
        value = self.get_node_parm(node.path(), "mult", None) if node is not None else None
        if value is None:
            value = part_data.setdefault("flow", {}).setdefault("vlp_trans", {}).get("mult", 1.0)
        try:
            return float(value)
        except Exception:
            return 1.0

    def set_part_flow_vlp_mult(self, part_name, value):
        part_data = self.node_config.setdefault("parts", {}).setdefault(part_name, {})
        part_data.setdefault("flow", {}).setdefault("vlp_trans", {})["mult"] = float(value)
        node = self.get_node(part_data.get("vlp_trans", ""))
        if node is not None:
            return self._set_node_parm_if_exists(node, "mult", float(value))
        return False

    def ensure_part_group_nodes(self, part_name):
        """Ensure primitive and point-constraint group nodes exist after the display Null."""
        if hou is None or not part_name:
            return None, None
        part_data = self.node_config.setdefault("parts", {}).setdefault(part_name, {})
        display_null = self.ensure_part_display_null(part_name)
        if display_null is None:
            return None, None
        primitive_group = self._ensure_group_node(
            part_name,
            "primitive_group",
            self._part_node_name("primitive", part_name),
            display_null,
        )
        constraint_input = primitive_group if primitive_group is not None else display_null
        constraint_group = self._ensure_group_node(
            part_name,
            "constraint_group",
            self._part_node_name("point_constraint", part_name),
            constraint_input,
        )
        if primitive_group is not None:
            self._rename_node_to_expected(
                primitive_group,
                self._part_node_name("primitive", part_name)
            )
            part_data["primitive_group"] = primitive_group.path()
            part_data.setdefault("primitive_group_parm", "groupname")
            part_data.setdefault("primitive_group_base_parm", "basegroup")
            part_data.setdefault("primitive_group_type_parm", "grouptype")
        if constraint_group is not None:
            self._rename_node_to_expected(
                constraint_group,
                self._part_node_name("point_constraint", part_name)
            )
            part_data["constraint_group"] = constraint_group.path()
            part_data.setdefault("constraint_group_parm", "groupname")
            part_data.setdefault("constraint_group_base_parm", "basegroup")
            part_data.setdefault("constraint_group_type_parm", "grouptype")
        return primitive_group, constraint_group

    def _ensure_sop_node(self, part_name, config_key, type_name, node_name, input_node):
        part_data = self.node_config.setdefault("parts", {}).setdefault(part_name, {})
        configured_node = self.get_node(part_data.get(config_key, ""))
        if configured_node is not None:
            if self._node_type_matches(configured_node, type_name):
                node = configured_node
            else:
                try:
                    configured_node.destroy()
                except Exception:
                    return None
                part_data[config_key] = ""
                configured_node = None
                parent = input_node.parent()
                if parent is None:
                    return None
                node = parent.node(node_name)
                if node is not None and not self._node_type_matches(node, type_name):
                    return None
            created = False
            if node is None:
                try:
                    node = parent.createNode(type_name, node_name)
                    created = True
                except Exception:
                    return None
        else:
            parent = input_node.parent()
            if parent is None:
                return None
            node = parent.node(node_name)
            if node is not None and not self._node_type_matches(node, type_name):
                return None
            created = False
            if node is None:
                try:
                    node = parent.createNode(type_name, node_name)
                    created = True
                except Exception:
                    return None
            if node is None:
                return None
        try:
            node.setInput(0, input_node)
        except Exception:
            pass
        if created:
            try:
                node.setPosition(input_node.position() + hou.Vector2(0, -1.4))
            except Exception:
                pass
        if type_name == "blast":
            self._configure_blast_keep_selected(node)
        return node

    def _node_type_matches(self, node, type_name):
        if node is None:
            return False
        try:
            node_type_name = node.type().name()
        except Exception:
            return False
        return node_type_name == type_name or node_type_name.split("::", 1)[0] == type_name

    def _rename_node_to_expected(self, node, expected_name):
        if node is None or not expected_name:
            return False
        try:
            if node.name() == expected_name:
                return True
            node.setName(expected_name, unique_name=False)
            return True
        except Exception:
            try:
                node.setName(expected_name, unique_name=True)
                return True
            except Exception:
                return False

    def _configure_blast_keep_selected(self, node):
        """Configure Blast SOP to keep the specified group and delete everything else."""
        if node is None:
            return False
        return self._set_node_parm_if_exists(node, "negate", 1)

    def _ensure_group_node(self, part_name, config_key, node_name, input_node):
        part_data = self.node_config.setdefault("parts", {}).setdefault(part_name, {})
        configured_node = self.get_node(part_data.get(config_key, ""))
        created = False
        if configured_node is not None:
            node = configured_node
        else:
            parent = input_node.parent()
            if parent is None:
                return None
            node = parent.node(node_name)
            if node is not None and node.type().name() not in ("groupcreate", "group"):
                return None
            if node is None:
                node = self._create_first_available(parent, ("groupcreate", "group"), node_name)
                created = node is not None
            if node is None:
                return None
        try:
            node.setInput(0, input_node)
        except Exception:
            pass
        if created:
            try:
                node.setPosition(input_node.position() + hou.Vector2(0, -1.4))
            except Exception:
                pass
        return node

    def rename_part_display_null(self, old_part_name, new_part_name):
        return self.rename_part_nodes(old_part_name, new_part_name)

    def rename_part_nodes(self, old_part_name, new_part_name):
        if hou is None or not old_part_name or not new_part_name:
            return False
        part_data = self.node_config.setdefault("parts", {}).setdefault(new_part_name, {})
        renamed = False
        for key, node_type_name in self._part_node_rename_specs():
            node = self.get_node(part_data.get(key, ""))
            if node is None:
                node = self._find_part_node_by_old_name(part_data, key, node_type_name, old_part_name)
            if node is None:
                continue
            new_node_name = self._part_node_name(node_type_name, new_part_name)
            try:
                if node.name() != new_node_name:
                    node.setName(new_node_name, unique_name=False)
                part_data[key] = node.path()
                renamed = True
            except Exception:
                try:
                    node.setName(new_node_name, unique_name=True)
                    part_data[key] = node.path()
                    renamed = True
                except Exception:
                    pass
        self._rename_part_network_box(old_part_name, new_part_name)
        self._configure_part_flow_parameters(new_part_name)
        self._connect_part_vellum_second_inputs(new_part_name)
        self.ensure_part_network_box(new_part_name)
        return renamed

    def delete_part_nodes(self, part_name):
        if hou is None or not part_name:
            return False
        part_data = self.node_config.get("parts", {}).get(part_name, {})
        deleted = False
        self._delete_part_network_box(part_name)
        for key in reversed(self._part_network_box_keys()):
            node = self.get_node(part_data.get(key, ""))
            if node is None:
                continue
            try:
                node.destroy()
                deleted = True
            except Exception:
                pass
            part_data[key] = ""
        return deleted

    def _part_node_rename_specs(self):
        return [
            ("blast", "blast"),
            ("display_null", "null"),
            ("primitive_group", "primitive"),
            ("constraint_group", "point_constraint"),
            ("attribute_wrangle", "attribwrangle"),
            ("attribute_paint", "attribpaint"),
            ("vlp_trans", "vlp_trans"),
            ("time_blend", "retime"),
            ("point_velocity", "pointvelocity"),
            ("vellumcloth", "vellumcloth"),
            ("vellumconstraint_attach", "vellumconstraint_attachtogeometry"),
            ("vellumconstraint_pin", "vellumconstraint_pintotarget"),
            ("vellumpack", "vellumpack"),
        ]

    def _find_part_node_by_old_name(self, part_data, key, node_type_name, old_part_name):
        configured = part_data.get(key, "")
        parent = None
        if configured:
            parent_path = configured.rsplit("/", 1)[0] if "/" in configured else ""
            parent = self.get_node(parent_path)
        if parent is None:
            root = self.ensure_cloth_parts_root_node()
            parent = root.parent() if root is not None else None
        if parent is None:
            return None
        return parent.node(self._part_node_name(node_type_name, old_part_name))

    def _rename_part_network_box(self, old_part_name, new_part_name):
        parent = self._part_network_parent()
        if parent is None:
            return None
        old_name = self._part_node_name("box", old_part_name)
        new_name = self._part_node_name("box", new_part_name)
        box = self._find_network_box(parent, old_name)
        if box is None:
            box = self._find_network_box(parent, new_name)
        if box is None:
            return None
        try:
            box.setName(new_name)
        except Exception:
            pass
        try:
            box.setComment("Cloth Part: {}".format(new_part_name))
        except Exception:
            pass
        self.node_config.setdefault("parts", {}).setdefault(new_part_name, {})[
            "network_box"
        ] = new_name
        return box

    def _delete_part_network_box(self, part_name):
        parent = self._part_network_parent()
        if parent is None:
            return False
        box = self._find_network_box(parent, self._part_node_name("box", part_name))
        if box is None:
            return False
        try:
            box.destroy()
            return True
        except Exception:
            return False

    def _safe_node_name(self, name):
        safe = re.sub(r"[^0-9A-Za-z_]+", "_", str(name).strip())
        safe = safe.strip("_")
        if not safe:
            safe = "cloth_part"
        if safe[0].isdigit():
            safe = "_" + safe
        return safe

    def _part_node_name(self, node_type, part_name):
        return "{}_{}".format(node_type, self._safe_node_name(part_name))

    def _part_group_name(self, prefix, part_name):
        return "{}_{}".format(prefix, self._safe_node_name(part_name))

    def _part_compact_name(self, prefix, part_name):
        return "{}{}".format(prefix, self._safe_node_name(part_name))

    def _create_first_available(self, parent, type_names, node_name):
        for type_name in type_names:
            try:
                return parent.createNode(type_name, node_name)
            except Exception:
                continue
        return None

    def _part_layout_position(self, part_name, reference_node, row):
        try:
            names = sorted(self.node_config.get("parts", {}) or {})
            index = names.index(part_name) if part_name in names else len(names)
            center = (len(names) - 1) / 2.0 if names else 0.0
            x_spacing = 3.0
            y_spacing = 1.4
            offset_x = (index - center) * x_spacing
            return reference_node.position() + hou.Vector2(offset_x, -y_spacing * row)
        except Exception:
            return reference_node.position() + hou.Vector2(0, -1.4 * row)

    def ensure_part_network_box(self, part_name):
        if hou is None or not part_name:
            return None
        part_data = self.node_config.setdefault("parts", {}).setdefault(part_name, {})
        nodes = []
        for key in self._part_network_box_keys():
            node = self.get_node(part_data.get(key, ""))
            if node is not None and node not in nodes:
                nodes.append(node)
        if not nodes:
            return None
        parent = nodes[0].parent()
        if parent is None:
            return None
        box_name = self._part_node_name("box", part_name)
        box = self._find_network_box(parent, box_name)
        if box is None:
            try:
                box = parent.createNetworkBox(box_name)
            except TypeError:
                try:
                    box = parent.createNetworkBox()
                    box.setName(box_name)
                except Exception:
                    return None
            except Exception:
                return None
        try:
            box.setComment("Cloth Part: {}".format(part_name))
        except Exception:
            pass
        try:
            box.setColor(hou.Color((0.18, 0.28, 0.38)))
        except Exception:
            pass
        try:
            for item in list(box.items()):
                box.removeItem(item)
        except Exception:
            pass
        for node in nodes:
            try:
                box.addNode(node)
            except Exception:
                try:
                    box.addItem(node)
                except Exception:
                    pass
        try:
            box.fitAroundContents()
        except Exception:
            pass
        part_data["network_box"] = box_name
        return box

    def _part_network_box_keys(self):
        return [
            "blast",
            "display_null",
            "primitive_group",
            "constraint_group",
            "attribute_wrangle",
            "attribute_paint",
            "vlp_trans",
            "time_blend",
            "point_velocity",
            "vellumcloth",
            "vellumconstraint_attach",
            "vellumconstraint_pin",
            "vellumpack",
        ]

    def _find_network_box(self, parent, box_name):
        try:
            boxes = parent.networkBoxes()
        except Exception:
            return None
        for box in boxes:
            try:
                if box.name() == box_name:
                    return box
            except Exception:
                continue
        return None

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

    def set_abc_group_object_paths(self, group_name, object_paths, all_objects=None):
        data = self.node_config.get("abc_groups", {}).get(group_name, {})
        node_path = data.get("alembic", "") or self.node_config.get("alembic_node", "")
        parm_name = data.get("object_path_parm", "objectPath")
        expression = self._object_paths_to_optimized_object_path_expression(
            object_paths,
            all_objects
        )
        return self.set_node_parm(node_path, parm_name, expression)

    def get_abc_group_object_paths(self, group_name, all_objects):
        data = self.node_config.get("abc_groups", {}).get(group_name, {})
        node_path = data.get("alembic", "") or self.node_config.get("alembic_node", "")
        parm_name = data.get("object_path_parm", "objectPath")
        node = self.get_node(node_path)
        if node is not None and node.parm(parm_name) is not None:
            expression = self.get_node_parm(node_path, parm_name, "")
            paths = self._resolve_path_expression(expression, all_objects, False)
            if paths or expression:
                return paths
        return None

    def read_classification_nodes(self, all_objects):
        result = {"parts": {}}
        for group_name in ("collision", "cloth", "output"):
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

    def sync_existing_part_nodes_from_scene(self):
        """Populate node_config part paths from existing standard-named Houdini nodes."""
        if hou is None:
            return {}
        # Scene restore must never create a configured root just because a
        # template path does not exist in this HIP.  Creation remains owned by
        # explicit Build actions.
        root = self.get_node(self.get_cloth_parts_root_path())
        parent = root.parent() if root is not None else self._part_network_parent()
        if parent is None:
            return {}
        parts = self.node_config.setdefault("parts", {})
        discovered = set(parts.keys())
        try:
            for node in parent.children():
                name = node.name()
                if name.startswith("blast_") and len(name) > len("blast_"):
                    discovered.add(name[len("blast_"):])
        except Exception:
            pass
        for part_name in sorted(discovered):
            part_data = parts.setdefault(part_name, {})
            for key, node_type_name in self._part_node_rename_specs():
                node = self._find_existing_part_node(parent, node_type_name, part_name)
                if node is not None:
                    part_data[key] = node.path()
            box = self._find_network_box(parent, self._part_node_name("box", part_name))
            if box is not None:
                part_data["network_box"] = self._part_node_name("box", part_name)
            part_data.setdefault("blast_group_parm", "group")
            part_data.setdefault("primitive_group_parm", "groupname")
            part_data.setdefault("primitive_group_base_parm", "basegroup")
            part_data.setdefault("primitive_group_type_parm", "grouptype")
            part_data.setdefault("constraint_group_parm", "groupname")
            part_data.setdefault("constraint_group_base_parm", "basegroup")
            part_data.setdefault("constraint_group_type_parm", "grouptype")
            part_data.setdefault("attribute_wrangle_group_parm", "group")
            part_data.setdefault("attribute_paint_name_parm", "attribname1")
            part_data.setdefault("flow", {})
        return parts

    def save_tool_state_to_scene(self, state):
        # Persist only on an existing scene node.  Saving interaction state is
        # not allowed to create geometry/network nodes as a side effect.
        node = self.get_node(self.get_cloth_parts_root_path()) or self._part_network_parent()
        if node is None:
            return False
        try:
            node.setUserData(
                self.STATE_USER_DATA_KEY,
                json.dumps(state or {}, ensure_ascii=False, sort_keys=True)
            )
            return True
        except Exception:
            return False

    def load_tool_state_from_scene(self):
        candidates = [
            self.get_node(self.get_cloth_parts_root_path()),
            self._part_network_parent(),
        ]
        for node in candidates:
            if node is None:
                continue
            try:
                payload = node.userData(self.STATE_USER_DATA_KEY)
            except Exception:
                payload = ""
            if not payload:
                continue
            try:
                return json.loads(payload)
            except Exception:
                return {}
        return {}

    def _find_existing_part_node(self, parent, node_type_name, part_name):
        names = [self._part_node_name(node_type_name, part_name)]
        legacy_names = {
            "primitive": "primitive_group",
            "point_constraint": "point_constraint_group",
            "retime": "timeblend",
        }
        legacy_prefix = legacy_names.get(node_type_name)
        if legacy_prefix:
            names.append(self._part_node_name(legacy_prefix, part_name))
        for name in names:
            try:
                node = parent.node(name)
            except Exception:
                node = None
            if node is not None:
                return node
        return None

    def sync_classification_nodes(self, asset_data):
        self.set_output_match_manual(
            getattr(asset_data, "output_match_overrides", {}),
            getattr(asset_data, "output_match_exclusions", []),
            getattr(asset_data, "output_match_cardinality", "one_to_one"),
            getattr(asset_data, "output_match_auto_disabled_parts", [])
        )
        all_objects = getattr(asset_data, "all_objects", [])
        result = {
            "collision": self.set_abc_group_object_paths(
                "collision",
                asset_data.collision_objects,
                all_objects=all_objects
            ),
            "cloth": self.set_abc_group_object_paths(
                "cloth",
                asset_data.cloth_objects,
                all_objects=all_objects
            ),
            "output": self.set_abc_group_object_paths(
                "output",
                asset_data.output_objects,
                all_objects=all_objects
            ),
            "parts": {}
        }
        for part_name, object_paths in asset_data.cloth_parts.items():
            result["parts"][part_name] = self.sync_part_nodes(part_name, object_paths)
        return result

    def sync_pointdeform_nodes(self, asset_data):
        result = {}
        output_paths = getattr(asset_data, "output_objects", []) or []
        match_mode = getattr(asset_data, "output_match_mode", "exact_suffix")
        cardinality = getattr(asset_data, "output_match_cardinality", "one_to_one")
        for part_name, part_paths in getattr(asset_data, "cloth_parts", {}).items():
            result[part_name] = self.ensure_part_pointdeform(
                part_name,
                part_paths,
                output_paths,
                match_mode=match_mode,
                cardinality=cardinality
            )
        return result

    def sync_part_nodes(self, part_name, object_paths):
        blast_node = self.ensure_part_blast_node(part_name)
        display_null = self.ensure_part_display_null(part_name)
        primitive_group, constraint_group = self.ensure_part_group_nodes(part_name)
        attribute_wrangle, attribute_paint = self.ensure_part_preparation_nodes(part_name)
        part_data = self.node_config.get("parts", {}).get(part_name, {})
        group_expression = (
            abc_parser.object_paths_to_group_expression(object_paths)
            if object_paths else "*"
        )
        pin_group_name = self._part_group_name("pin", part_name)
        glue_attribute_name = self._part_compact_name("glue", part_name)
        primitive_group_name = self._part_group_name("yifu", part_name)
        result = {}

        result["blast"] = self.set_node_parm(
            blast_node.path() if blast_node is not None else part_data.get("blast", ""),
            part_data.get("blast_group_parm", "group"),
            group_expression
        )
        result["attribute_wrangle"] = self.set_node_parm(
            attribute_wrangle.path() if attribute_wrangle is not None else part_data.get("attribute_wrangle", ""),
            part_data.get("attribute_wrangle_group_parm", "group"),
            pin_group_name
        )
        result["attribute_paint"] = self.set_node_parm(
            attribute_paint.path() if attribute_paint is not None else part_data.get("attribute_paint", ""),
            part_data.get("attribute_paint_name_parm", "attribname1"),
            glue_attribute_name
        )
        result["primitive_group"] = self.set_node_parm(
            primitive_group.path() if primitive_group is not None else part_data.get("primitive_group", ""),
            part_data.get("primitive_group_parm", "groupname"),
            primitive_group_name
        )
        result["primitive_group_base"] = self.set_node_parm(
            primitive_group.path() if primitive_group is not None else part_data.get("primitive_group", ""),
            part_data.get("primitive_group_base_parm", "basegroup"),
            ""
        )
        result["primitive_group_type"] = self.set_node_parm(
            primitive_group.path() if primitive_group is not None else part_data.get("primitive_group", ""),
            part_data.get("primitive_group_type_parm", "grouptype"),
            "primitive"
        )
        result["constraint_group"] = self.set_node_parm(
            constraint_group.path() if constraint_group is not None else part_data.get("constraint_group", ""),
            part_data.get("constraint_group_parm", "groupname"),
            pin_group_name
        )
        result["constraint_group_type"] = self.set_node_parm(
            constraint_group.path() if constraint_group is not None else part_data.get("constraint_group", ""),
            part_data.get("constraint_group_type_parm", "grouptype"),
            "point"
        )
        result["display_null"] = display_null is not None
        flow_nodes = self.ensure_part_flow_nodes(part_name)
        result["flow"] = {
            key: node is not None
            for key, node in flow_nodes.items()
        }
        return result

    def ensure_part_pointdeform(self, part_name, part_object_paths, output_object_paths,
                                match_mode="exact_suffix", cardinality="one_to_one"):
        if hou is None or not part_name:
            return {"created": False, "matched_output": ""}
        matched_pairs = self.match_output_pairs_for_part(
            part_name,
            part_object_paths,
            output_object_paths,
            match_mode=match_mode,
            cardinality=cardinality
        )
        matched_outputs = [pair["output"] for pair in matched_pairs]
        matched_output = matched_outputs[0] if matched_outputs else ""
        if not matched_output:
            return {"created": False, "matched_output": ""}

        part_data = self.node_config.setdefault("parts", {}).setdefault(part_name, {})
        self.ensure_part_flow_nodes(part_name)
        dynamic_node = self.get_warp_dynamic_source_node()
        output_root = self.get_warp_output_source_node()
        parent = self._part_network_parent()
        if parent is None or dynamic_node is None or output_root is None:
            return {"created": False, "matched_output": matched_output}

        output_input = self._node_as_local_input(
            parent,
            output_root,
            "output_source",
            part_name
        )
        dynamic_input = self._node_as_local_input(parent, dynamic_node, "warp_dynamic", part_name)

        pair_results = []
        for index, pair in enumerate(matched_pairs):
            pair_result = self._ensure_warp_pair_nodes(
                part_name,
                pair,
                index,
                output_input,
                dynamic_input,
            )
            if pair_result.get("created"):
                pair_results.append(pair_result)
        if not pair_results:
            return {"created": False, "matched_output": matched_output}
        first = pair_results[0]
        part_data["output_blast"] = first.get("output_blast", "")
        part_data["vlp_warp"] = first.get("vlp_warp", "")
        part_data["pointdeform"] = first.get("vlp_warp", "")
        part_data["pointdeform_output"] = matched_output
        part_data["pointdeform_pairs"] = pair_results
        return {
            "created": True,
            "matched_output": matched_output,
            "matched_outputs": matched_outputs,
            "output_blast": first.get("output_blast", ""),
            "vlp_warp": first.get("vlp_warp", ""),
            "pointdeform": first.get("vlp_warp", ""),
            "pairs": pair_results,
        }

    def get_warp_dynamic_source_node(self):
        return self.get_node(
            self.node_config.get("warp_dynamic_source", "/obj/xuezu_cloth/vellum_out")
        )

    def get_warp_output_source_node(self):
        configured = self.get_node(
            self.node_config.get("warp_output_source", "/obj/xuezu_cloth/warp_out")
        )
        if configured is not None:
            return configured
        return (
            self.get_node(self.get_abc_group_display_node_path("output"))
            or self.get_node(self.get_abc_group_node_path("output"))
        )

    def _ensure_warp_pair_nodes(
            self, part_name, pair, index, output_input, dynamic_input):
        part_suffix = self._safe_node_name(
            abc_parser.object_basename(pair.get("part", "")) or str(index + 1)
        )
        if index > 0:
            part_suffix = "{}_{}".format(part_suffix, index + 1)
        pair_name = "{}_{}".format(self._safe_node_name(part_name), part_suffix)
        output_key = "output_blast_{}".format(part_suffix)
        dynamic_key = "dynamic_blast_{}".format(part_suffix)
        warp_key = "vlp_warp_{}".format(part_suffix)

        target_blast = self._ensure_sop_node(
            part_name,
            output_key,
            "blast",
            "b_out_{}".format(pair_name),
            output_input,
        )
        if target_blast is None or dynamic_input is None:
            return {"created": False}
        self._set_node_parm_if_exists(
            target_blast,
            "group",
            abc_parser.object_paths_to_group_expression([pair.get("output", "")])
        )
        dynamic_blast = self._ensure_sop_node(
            part_name,
            dynamic_key,
            "blast",
            "b_dyn_{}".format(pair_name),
            dynamic_input,
        )
        if dynamic_blast is None:
            return {"created": False}
        self._set_node_parm_if_exists(
            dynamic_blast,
            "group",
            abc_parser.object_paths_to_group_expression([pair.get("part", "")])
        )
        warp = self._ensure_vlp_warp_node(
            part_name,
            target_blast,
            dynamic_blast,
            warp_key,
            "warp_{}".format(pair_name),
        )
        if warp is None:
            return {"created": False}
        return {
            "created": True,
            "part": pair.get("part", ""),
            "output": pair.get("output", ""),
            "score": pair.get("score", 0),
            "output_blast": target_blast.path(),
            "dynamic_blast": dynamic_blast.path(),
            "dynamic_source": dynamic_input.path(),
            "vlp_warp": warp.path(),
            "pointdeform": warp.path(),
        }

    def _part_network_parent(self):
        root = self.get_node(self.get_cloth_parts_root_path())
        if root is not None:
            return root.parent()
        for part_data in self.node_config.get("parts", {}).values():
            for key in ("display_null", "blast", "vellumpack", "vellumcloth"):
                node = self.get_node(part_data.get(key, ""))
                if node is not None:
                    return node.parent()
        return None

    def _node_as_local_input(self, parent, node, role, part_name):
        if node is None or parent is None:
            return None
        if node.parent() == parent:
            return node
        node_name = self._part_node_name("objectmerge_{}".format(role), part_name)
        merge = parent.node(node_name)
        if merge is not None and merge.type().name() != "object_merge":
            return None
        if merge is None:
            try:
                merge = parent.createNode("object_merge", node_name)
            except Exception:
                return None
        self._set_node_parm_if_exists(merge, "objpath1", node.path())
        self._set_node_parm_if_exists(merge, "xformtype", 1)
        return merge

    def _ensure_pointdeform_node(
            self, part_name, target_node, rest_node, deformed_node,
            config_key="pointdeform", node_name=None):
        part_data = self.node_config.setdefault("parts", {}).setdefault(part_name, {})
        configured = self.get_node(part_data.get(config_key, ""))
        if configured is not None:
            node = configured
        else:
            parent = target_node.parent()
            node_name = node_name or self._part_node_name("pointdeform", part_name)
            node = parent.node(node_name)
            if node is not None and node.type().name() != "pointdeform":
                return None
            if node is None:
                try:
                    node = parent.createNode("pointdeform", node_name)
                except Exception:
                    return None
        for index, input_node in enumerate((target_node, rest_node, deformed_node)):
            if input_node is None:
                continue
            try:
                node.setInput(index, input_node)
            except Exception:
                pass
        part_data[config_key] = node.path()
        return node

    def _ensure_vlp_warp_node(
            self, part_name, target_node, dynamic_node,
            config_key="vlp_warp", node_name=None):
        part_data = self.node_config.setdefault("parts", {}).setdefault(part_name, {})
        configured = self.get_node(part_data.get(config_key, ""))
        if configured is not None:
            node = configured
        else:
            parent = target_node.parent()
            node_name = node_name or self._part_node_name("vlp_warp", part_name)
            node = parent.node(node_name)
            if node is not None and node.type().name() not in ("vlp_warp", "subnet"):
                return None
            if node is None:
                try:
                    node = parent.createNode("vlp_warp", node_name)
                except Exception:
                    try:
                        node = parent.createNode("subnet", node_name)
                    except Exception:
                        return None
        for index, input_node in enumerate((target_node, dynamic_node)):
            if input_node is None:
                continue
            try:
                node.setInput(index, input_node)
            except Exception:
                pass
        part_data[config_key] = node.path()
        return node

    def match_output_object_for_part(self, part_name, part_object_paths,
                                     output_object_paths, match_mode="exact_suffix",
                                     cardinality=None):
        return self.output_matcher.match_object(
            part_name,
            part_object_paths,
            output_object_paths,
            match_mode=match_mode,
            overrides=self.output_match_overrides,
            exclusions=self.output_match_exclusions,
            disabled_parts=self.output_match_auto_disabled_parts,
            cardinality=cardinality or self.output_match_cardinality
        )

    def match_output_objects_for_part(self, part_name, part_object_paths,
                                      output_object_paths, match_mode="exact_suffix",
                                      cardinality=None):
        return self.output_matcher.match_objects(
            part_name,
            part_object_paths,
            output_object_paths,
            match_mode=match_mode,
            overrides=self.output_match_overrides,
            exclusions=self.output_match_exclusions,
            disabled_parts=self.output_match_auto_disabled_parts,
            cardinality=cardinality or self.output_match_cardinality
        )

    def match_output_status_for_part(self, part_name, part_object_paths,
                                     output_object_paths, match_mode="exact_suffix",
                                     cardinality=None):
        return self.output_matcher.match_status(
            part_name,
            part_object_paths,
            output_object_paths,
            match_mode=match_mode,
            overrides=self.output_match_overrides,
            exclusions=self.output_match_exclusions,
            disabled_parts=self.output_match_auto_disabled_parts,
            cardinality=cardinality or self.output_match_cardinality
        )

    def match_output_pairs_for_part(self, part_name, part_object_paths,
                                    output_object_paths, match_mode="exact_suffix",
                                    cardinality=None):
        return self.output_matcher.match_pairs(
            part_name,
            part_object_paths,
            output_object_paths,
            match_mode=match_mode,
            overrides=self.output_match_overrides,
            exclusions=self.output_match_exclusions,
            disabled_parts=self.output_match_auto_disabled_parts,
            cardinality=cardinality or self.output_match_cardinality
        )

    def score_output_matches_for_part(self, part_name, part_object_paths,
                                      output_object_paths, match_mode="exact_suffix",
                                      cardinality=None):
        return self.output_matcher.score_matches(
            part_name,
            part_object_paths,
            output_object_paths,
            match_mode=match_mode,
            overrides=self.output_match_overrides,
            exclusions=self.output_match_exclusions,
            disabled_parts=self.output_match_auto_disabled_parts,
            cardinality=cardinality or self.output_match_cardinality
        )

    def _leaf_only_paths(self, paths):
        normalized_paths = []
        for path in paths or []:
            normalized = str(path).replace("\\", "/").rstrip("/")
            if normalized and normalized not in normalized_paths:
                normalized_paths.append(normalized)
        path_set = set(normalized_paths)
        return [
            path for path in normalized_paths
            if not any(
                other != path and other.startswith(path + "/")
                for other in path_set
            )
        ]

    def _object_paths_to_optimized_object_path_expression(self, object_paths, all_objects=None):
        if not all_objects:
            return abc_parser.object_paths_to_object_path_expression(object_paths)
        selected_leaves = self._selected_leaf_paths(object_paths, all_objects)
        if not selected_leaves:
            return ""
        compressed_paths = self._compress_paths_to_complete_branches(
            selected_leaves,
            all_objects
        )
        return " ".join(compressed_paths)

    def _selected_leaf_paths(self, object_paths, all_objects):
        all_leaves = self._leaf_only_paths(all_objects)
        selected = []
        for raw_path in object_paths or []:
            path = str(raw_path).replace("\\", "/").rstrip("/")
            if not path:
                continue
            matches = [
                leaf for leaf in all_leaves
                if leaf == path or leaf.startswith(path + "/")
            ]
            if not matches and path in all_leaves:
                matches = [path]
            for match in matches:
                if match not in selected:
                    selected.append(match)
        return selected

    def _compress_paths_to_complete_branches(self, selected_paths, all_objects):
        all_leaves = self._leaf_only_paths(all_objects)
        selected_set = set(selected_paths or [])
        leaf_order = {path: index for index, path in enumerate(all_leaves)}
        roots = sorted(
            set(self._path_parts(path)[0] for path in all_leaves if self._path_parts(path)),
            key=lambda part: min(
                leaf_order[path]
                for path in all_leaves
                if self._path_parts(path) and self._path_parts(path)[0] == part
            )
        )
        result = []
        for root in roots:
            result.extend(self._compress_path_branch(
                "/" + root,
                all_leaves,
                selected_set,
                leaf_order
            ))
        return result

    def _compress_path_branch(self, prefix, all_leaves, selected_set, leaf_order):
        branch_leaves = [
            leaf for leaf in all_leaves
            if leaf == prefix or leaf.startswith(prefix + "/")
        ]
        if not branch_leaves:
            return []
        selected_branch_leaves = [
            leaf for leaf in branch_leaves
            if leaf in selected_set
        ]
        if not selected_branch_leaves:
            return []
        if len(selected_branch_leaves) == len(branch_leaves):
            return [prefix]
        child_names = []
        prefix_depth = len(self._path_parts(prefix))
        for leaf in branch_leaves:
            parts = self._path_parts(leaf)
            if len(parts) <= prefix_depth:
                continue
            child = parts[prefix_depth]
            if child not in child_names:
                child_names.append(child)
        if not child_names:
            return sorted(selected_branch_leaves, key=lambda path: leaf_order.get(path, 0))
        result = []
        for child in child_names:
            result.extend(self._compress_path_branch(
                prefix.rstrip("/") + "/" + child,
                all_leaves,
                selected_set,
                leaf_order
            ))
        return result

    def _path_parts(self, path):
        return [
            part for part in str(path or "").replace("\\", "/").strip("/").split("/")
            if part
        ]

    def _name_match_score(self, left, right):
        left_parts = self._match_parts(left)
        right_parts = self._match_parts(right)
        if not left_parts or not right_parts:
            return 0
        if not self._has_strong_name_overlap(left_parts, right_parts):
            return 0
        left_token = "".join(left_parts)
        right_token = "".join(right_parts)
        if left_token == right_token:
            return 1000 + len(left_token)
        if (
                min(len(left_token), len(right_token)) >= 5
                and (left_token in right_token or right_token in left_token)):
            return 700 + min(len(left_token), len(right_token))
        shared = {
            part for part in set(left_parts) & set(right_parts)
            if len(part) >= 3
        }
        if shared:
            return 500 + sum(len(item) for item in shared)
        return 0

    def _has_strong_name_overlap(self, left_parts, right_parts):
        for left_part in left_parts:
            for right_part in right_parts:
                if left_part == right_part and len(left_part) >= 3:
                    return True
                if min(len(left_part), len(right_part)) >= 5 and (
                        left_part in right_part or right_part in left_part):
                    return True
        return False

    def _basename_pair_score(self, left, right, match_mode="exact_suffix"):
        match_mode = self._normalized_output_match_mode(match_mode)
        left_exact = self._basename_exact_key(left)
        right_exact = self._basename_exact_key(right)
        if not left_exact or not right_exact:
            return 0
        if left_exact == right_exact:
            return 3000 + len(left_exact)
        if match_mode == "exact":
            return 0

        left_key = self._basename_suffix_key(left)
        right_key = self._basename_suffix_key(right)
        if left_key and right_key and left_key == right_key:
            return 2000 + len(left_key)
        if match_mode == "relaxed":
            relaxed_score = self._name_match_score(left, right)
            if relaxed_score > 0:
                return 1000 + relaxed_score
        return 0

    def _basename_exact_key(self, value):
        return "_".join([
            part for part in re.split(r"[^0-9a-zA-Z]+", str(value or "").lower())
            if part
        ])

    def _basename_suffix_key(self, value):
        parts = [
            part for part in re.split(r"[^0-9a-zA-Z]+", str(value or "").lower())
            if part
        ]
        ignored_prefixes = set(("output", "out", "render", "final", "target", "deform"))
        while parts and parts[0] in ignored_prefixes:
            parts = parts[1:]
        variant_suffixes = set(("low", "high", "sdm", "sim", "cache", "geo", "mesh", "model"))
        while len(parts) > 1 and parts[-1] in variant_suffixes:
            parts = parts[:-1]
        return "_".join(parts)

    def _basename_match_key(self, value):
        return self._basename_suffix_key(value)

    def _normalized_output_match_mode(self, mode):
        mode = str(mode or "exact_suffix").strip().lower()
        aliases = {
            "strict": "exact",
            "exact_only": "exact",
            "suffix": "exact_suffix",
            "strip_suffix": "exact_suffix",
            "basename_suffix": "exact_suffix",
            "exact_then_suffix": "exact_suffix",
            "fuzzy": "relaxed",
            "loose": "relaxed",
            "best": "relaxed",
        }
        mode = aliases.get(mode, mode)
        if mode not in ("exact", "exact_suffix", "relaxed"):
            return "exact_suffix"
        return mode

    def _match_parts(self, value):
        raw_parts = re.split(r"[^0-9a-zA-Z]+", str(value or "").lower())
        ignored = set((
            "output", "out", "render", "final", "deform", "target",
            "low", "high", "sim", "cache", "geo", "mesh", "model"
        ))
        return [
            part for part in raw_parts
            if part and part not in ignored and not part.isdigit()
        ]

    def _longest_common_substring_length(self, left, right):
        if not left or not right:
            return 0
        previous = [0] * (len(right) + 1)
        best = 0
        for i in range(1, len(left) + 1):
            current = [0] * (len(right) + 1)
            for j in range(1, len(right) + 1):
                if left[i - 1] == right[j - 1]:
                    current[j] = previous[j - 1] + 1
                    best = max(best, current[j])
            previous = current
        return best

    def _match_token(self, value):
        parts = self._match_parts(value)
        token = "".join(parts)
        for prefix in ("output", "out", "render", "final", "deform", "target"):
            if token.startswith(prefix) and len(token) > len(prefix):
                token = token[len(prefix):]
        for suffix in ("low", "high", "sim", "cache", "geo", "mesh", "model"):
            if token.endswith(suffix) and len(token) > len(suffix):
                token = token[:-len(suffix)]
        return token


    def set_blast_group(self, part_name, group_names):
        return self.sync_part_nodes(part_name, group_names).get("blast", False)

    def update_existing_part_blast_group(self, part_name, group_names):
        """Update a part Blast group only when its node already exists.

        Assignment-list operations should not create SOP branches implicitly;
        explicit Build buttons own node creation.
        """
        if hou is None or not part_name:
            return False
        part_data = self.node_config.get("parts", {}).get(part_name, {})
        blast = self.get_node(part_data.get("blast", ""))
        if blast is None:
            node_name = self._part_node_name("blast", part_name)
            root = self.get_node(self.get_cloth_parts_root_path())
            parent = root.parent() if root is not None else None
            blast = parent.node(node_name) if parent is not None else None
        if blast is None or blast.type().name() != "blast":
            return False
        group_expression = (
            abc_parser.object_paths_to_group_expression(group_names)
            if group_names else "*"
        )
        self._configure_blast_keep_selected(blast)
        part_data = self.node_config.setdefault("parts", {}).setdefault(part_name, {})
        part_data["blast"] = blast.path()
        part_data.setdefault("blast_group_parm", "group")
        return self.set_node_parm(
            blast.path(),
            part_data.get("blast_group_parm", "group"),
            group_expression
        )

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
        return self.current_selected_node_path()

    def select_group_parm_from_viewport(self, node_path, parm_name="basegroup"):
        """Run Houdini's native Select Geometry from Viewport action for a group parm."""
        if hou is None or soputils is None:
            return False
        node = self.get_node(node_path)
        if node is None:
            return False
        parm_tuple = node.parmTuple(parm_name)
        if parm_tuple is None:
            parm = node.parm(parm_name)
            parm_tuple = parm.tuple() if parm is not None else None
        if parm_tuple is None:
            return False
        geometry_type = self._group_parm_geometry_type(node)
        try:
            node.setCurrent(True, clear_all_selected=True)
        except Exception:
            pass
        try:
            node.setDisplayFlag(True)
        except Exception:
            pass
        kwargs = {
            "node": node,
            "parmtuple": parm_tuple,
            "geometrytype": geometry_type,
            "inputindex": 0,
        }
        ordered = node.parm("ordered")
        if ordered is not None:
            try:
                kwargs["ordered"] = ordered.eval()
            except Exception:
                pass
        try:
            soputils.selectGroupParm(kwargs)
            return True
        except Exception:
            return False

    def _group_parm_geometry_type(self, node):
        """Translate a Group Create menu token into soputils' geometry enum."""
        default = hou.geometryType.Primitives
        if node is None:
            return default
        try:
            parm = node.parm("grouptype")
            token = parm.evalAsString().strip().lower() if parm is not None else ""
        except Exception:
            token = ""
        mapping = {
            "point": hou.geometryType.Points,
            "points": hou.geometryType.Points,
            "primitive": hou.geometryType.Primitives,
            "primitives": hou.geometryType.Primitives,
            "prim": hou.geometryType.Primitives,
            "prims": hou.geometryType.Primitives,
            "edge": hou.geometryType.Edges,
            "edges": hou.geometryType.Edges,
            "vertex": hou.geometryType.Vertices,
            "vertices": hou.geometryType.Vertices,
        }
        return mapping.get(token, default)

    def current_selected_node_path(self):
        if hou is None:
            return ""
        try:
            pane = hou.ui.paneTabOfType(hou.paneTabType.NetworkEditor)
            if pane is not None and pane.currentNode() is not None:
                return pane.currentNode().path()
        except Exception:
            pass
        try:
            selected = hou.selectedNodes()
            if selected:
                return selected[0].path()
        except Exception:
            pass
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

    def display_node(self, node_path):
        node = self.get_node(node_path)
        if node is None:
            return False
        try:
            node.setDisplayFlag(True)
        except Exception:
            pass
        try:
            node.setRenderFlag(True)
        except Exception:
            pass
        return self.jump_to_node(node_path)

    def display_isolate_preview(self, source_node_path, object_paths, label="preview"):
        source = self.get_node(source_node_path)
        if source is None or hou is None:
            return ""
        parent = source.parent()
        if parent is None:
            return ""
        safe_label = self._safe_node_name(label or "preview")
        blast_name = "blast_iso_{}".format(safe_label)
        null_name = "null_iso_{}".format(safe_label)
        blast = self._ensure_child_sop_node(
            parent,
            "blast",
            blast_name,
            source,
            self._safe_position_offset(source, hou.Vector2(2.0, -1.0))
        )
        if blast is None:
            return ""
        group_expression = abc_parser.object_paths_to_group_expression(object_paths)
        self._set_node_parm_if_exists(blast, "group", group_expression or "*")
        self._configure_blast_keep_selected(blast)
        null_node = self._ensure_child_sop_node(
            parent,
            "null",
            null_name,
            blast,
            self._safe_position_offset(blast, hou.Vector2(0.0, -1.0))
        )
        if null_node is None:
            return ""
        if self.display_node(null_node.path()):
            return null_node.path()
        return ""

    def _safe_position_offset(self, node, offset):
        try:
            return node.position() + offset
        except Exception:
            return offset

    def ensure_version_top_nodes(self, part_name):
        """Create a managed File Cache and Wedge -> ROP Fetch TOP chain."""
        top_path = self.node_config.get("top_network", "")
        top_network = self.get_node(top_path)
        if top_network is None:
            raise RuntimeError("Configured TOP Network does not exist: {}".format(top_path))

        wedge = top_network.node("cloth_tool_wedge")
        if wedge is None:
            wedge = top_network.createNode("wedge", "cloth_tool_wedge")
        elif wedge.type().name() != "wedge":
            raise RuntimeError("cloth_tool_wedge exists but is not a Wedge TOP")

        fetch = top_network.node("cloth_tool_ropfetch")
        if fetch is None:
            fetch = top_network.createNode("ropfetch", "cloth_tool_ropfetch")
        elif fetch.type().name() != "ropfetch":
            raise RuntimeError("cloth_tool_ropfetch exists but is not a ROP Fetch TOP")

        preview_fetch = top_network.node("cloth_tool_previewfetch")
        if preview_fetch is None:
            preview_fetch = top_network.createNode("ropfetch", "cloth_tool_previewfetch")
        elif preview_fetch.type().name() != "ropfetch":
            raise RuntimeError("cloth_tool_previewfetch exists but is not a ROP Fetch TOP")

        solver_path = self.node_config.get("solver_node", "")
        solver_node = self.get_node(solver_path)
        if solver_node is None:
            raise RuntimeError("Configured Solver node does not exist: {}".format(solver_path))
        sop_network = solver_node.parent()
        cache_name = "cloth_tool_filecache_{}".format(
            self._safe_pdg_attribute_name(part_name)
        )
        file_cache = sop_network.node(cache_name)
        if file_cache is None:
            file_cache = sop_network.createNode("filecache", cache_name)
        elif not file_cache.type().name().startswith("filecache"):
            raise RuntimeError("{} exists but is not a File Cache SOP".format(file_cache.path()))
        file_cache.setInput(0, solver_node)
        file_cache.setPosition(solver_node.position() + hou.Vector2(0, -1.5))

        render_rop = file_cache.node("render")
        if render_rop is None or render_rop.type().name() != "rop_geometry":
            raise RuntimeError(
                "File Cache internal render ROP is unavailable: {}".format(
                    file_cache.path()
                )
            )

        preview_rop = self._ensure_preview_rop(part_name)

        fetch.setInput(0, wedge)
        preview_fetch.setInput(0, fetch)
        wedge.setPosition(hou.Vector2(0, 0))
        fetch.setPosition(hou.Vector2(0, -1.5))
        preview_fetch.setPosition(hou.Vector2(0, -3.0))
        return wedge, fetch, preview_fetch, file_cache, render_rop, preview_rop

    def configure_version_top_nodes(
        self, part_name, base_params, multipliers, parm_map, versions=None,
        preview_options=None
    ):
        preview_options = preview_options or {}
        wedge, fetch, preview_fetch, file_cache, render_rop, preview_rop = (
            self.ensure_version_top_nodes(part_name)
        )
        vellum_path = self.get_vellum_node_path(part_name)
        if self.get_node(vellum_path) is None:
            raise RuntimeError("Vellum node does not exist for {}: {}".format(part_name, vellum_path))

        keys = sorted(key for key, values in multipliers.items() if values)
        version_attr_name = "cloth_version"
        versions = versions or []
        if not versions:
            raise RuntimeError("No generated versions were provided to the Wedge TOP")
        wedge.parm("exportenvironment").set(0)
        preview_parm = wedge.parm("previewselection")
        if preview_parm is not None:
            preview_parm.set(0)
        wedge.parm("wedgecount").set(len(versions))
        wedge.parm("wedgeattributes").set(len(keys) + 1)
        for index, key in enumerate(keys, 1):
            parm_name = parm_map.get(key, key)
            target_parm = "{}/{}".format(vellum_path.rstrip("/"), parm_name)
            target_node = self.get_node(vellum_path)
            target = target_node.parm(parm_name) if target_node is not None else None
            if target is None:
                raise RuntimeError(
                    "Vellum parameter does not exist for {}: {}".format(
                        part_name, target_parm
                    )
                )
            values = [version["params"][key] for version in versions]
            attribute_name = self._safe_pdg_attribute_name(key)
            settings = {
                "exportchannel{}".format(index): 0,
                "channel{}".format(index): "",
                "name{}".format(index): attribute_name,
                "type{}".format(index): 0,
                "valuetype{}".format(index): 1,
                "wedgetype{}".format(index): 2,
                "values{}".format(index): len(values)
            }
            for parm_name_to_set, value in settings.items():
                parm = wedge.parm(parm_name_to_set)
                if parm is None:
                    raise RuntimeError("Missing Wedge parameter: {}".format(parm_name_to_set))
                parm.set(value)
            for value_index, value in enumerate(values, 1):
                wedge.parm("floatvalue{}_{}".format(index, value_index)).set(value)
            self._set_pdg_hscript_expression(
                target,
                attribute_name,
                base_params.get(key)
            )

        version_index = len(keys) + 1
        version_settings = {
            "exportchannel{}".format(version_index): 0,
            "channel{}".format(version_index): "",
            "name{}".format(version_index): version_attr_name,
            "type{}".format(version_index): 2,
            "wedgetype{}".format(version_index): 2,
            "values{}".format(version_index): len(versions)
        }
        for parm_name_to_set, value in version_settings.items():
            parm = wedge.parm(parm_name_to_set)
            if parm is None:
                raise RuntimeError("Missing Wedge parameter: {}".format(parm_name_to_set))
            parm.set(value)
        for value_index, version in enumerate(versions, 1):
            wedge.parm("intvalue{}_{}".format(version_index, value_index)).set(
                int(version.get("index", value_index))
            )

        file_cache.parm("filemethod").set("explicit")
        file_cache.parm("trange").set("normal")
        self._set_scene_frame_range(file_cache, ("f1", "f2", "f3"))
        self._set_scene_frame_range(render_rop, ("f1", "f2", "f3"))
        file_cache.parm("loadfromdisk").set(1)
        self._set_pdg_hscript_file_path(
            file_cache.parm("file"),
            self._safe_pdg_attribute_name(part_name),
            version_attr_name
        )
        file_cache.parm("basename").set(
            "{}_{}.$F4".format(
                self._safe_pdg_attribute_name(part_name),
                version_attr_name
            )
        )
        fetch.parm("roppath").set(render_rop.path())
        fetch.parm("framegeneration").set(3)
        self._set_scene_frame_range(fetch, ("range1", "range2", "range3"))
        cook_type_parm = fetch.parm("pdg_cooktype")
        if cook_type_parm is not None:
            cook_type_parm.set(1)
        preview_enabled = bool(preview_options.get("enabled", True))
        if preview_enabled:
            preview_fetch.setInput(0, fetch)
            self._set_preview_rop_options(
                preview_rop,
                self._safe_pdg_attribute_name(part_name),
                version_attr_name,
                preview_options
            )
            preview_fetch.parm("roppath").set(preview_rop.path())
            preview_fetch.parm("framegeneration").set(3)
            self._set_scene_frame_range(preview_fetch, ("range1", "range2", "range3"))
            preview_cook_type_parm = preview_fetch.parm("pdg_cooktype")
            if preview_cook_type_parm is not None:
                preview_cook_type_parm.set(1)
        else:
            preview_fetch.setInput(0, None)
        return {
            "wedge": wedge.path(),
            "fetch": fetch.path(),
            "preview_fetch": preview_fetch.path(),
            "file_cache": file_cache.path(),
            "render_rop": render_rop.path(),
            "preview_rop": preview_rop.path()
        }

    def cook_version_top_nodes(self):
        top_network = self.get_node(self.node_config.get("top_network", ""))
        fetch = None
        if top_network is not None:
            preview_fetch = top_network.node("cloth_tool_previewfetch")
            if preview_fetch is not None and preview_fetch.input(0) is not None:
                fetch = preview_fetch
        if fetch is None and top_network is not None:
            fetch = top_network.node("cloth_tool_ropfetch")
        if fetch is None:
            raise RuntimeError("Generate versions before cooking the TOP network.")
        self.set_version_cache_load_from_disk(False)
        fetch.dirtyAllWorkItems(False)
        fetch.executeGraph(block=False)
        return fetch.path()

    def set_version_cache_load_from_disk(self, enabled, part_name=None):
        file_cache = self.get_version_file_cache(part_name)
        if file_cache is None:
            return False
        parm = file_cache.parm("loadfromdisk")
        if parm is None:
            return False
        parm.set(1 if enabled else 0)
        return True

    def get_version_file_cache(self, part_name=None):
        solver_node = self.get_node(self.node_config.get("solver_node", ""))
        if solver_node is None:
            return None
        if not part_name:
            part_name = self._active_generated_part_name()
        if not part_name:
            return None
        cache_name = "cloth_tool_filecache_{}".format(
            self._safe_pdg_attribute_name(part_name)
        )
        return solver_node.parent().node(cache_name)

    def is_top_node_cooking(self, node_path):
        node = self.get_node(node_path)
        if node is None:
            return False
        try:
            state_name = node.getCookState(False).name()
        except Exception:
            return False
        lowered = state_name.lower()
        if "cook" in lowered and lowered not in ("cooked", "uncooked"):
            return True
        return "generat" in lowered or "dirty" in lowered

    def _active_generated_part_name(self):
        solver_node = self.get_node(self.node_config.get("solver_node", ""))
        if solver_node is None:
            return ""
        prefix = "cloth_tool_filecache_"
        for node in solver_node.parent().children():
            if node.name().startswith(prefix):
                return node.name()[len(prefix):]
        return ""

    def _safe_pdg_attribute_name(self, value):
        result = re.sub(r"[^A-Za-z0-9_]", "_", str(value)).strip("_")
        return result or "cloth_version"

    def _set_pdg_hscript_expression(self, parm, attribute_name, fallback_value):
        if hou is None or parm is None:
            return
        try:
            fallback = float(fallback_value)
        except (TypeError, ValueError):
            fallback = 0.0
        parm.setExpression(
            'if(haspdgattrib("{0}"), pdgattrib("{0}", 0), {1!r})'.format(
                attribute_name,
                fallback
            ),
            hou.exprLanguage.Hscript
        )

    def _set_pdg_hscript_file_path(self, parm, part_name, version_attr_name):
        if hou is None or parm is None:
            return
        parm.deleteAllKeyframes()
        parm.set(
            "$HIP/cloth_versions/{}_`if(haspdgattrib(\"{}\"), pdgattrib(\"{}\", 0), 1)`.$F4.bgeo.sc".format(
                part_name,
                version_attr_name,
                version_attr_name
            )
        )

    def _ensure_preview_rop(self, part_name):
        out_network = self.get_node("/out")
        if out_network is None:
            raise RuntimeError("Houdini /out network is unavailable.")
        rop_name = "cloth_tool_preview_{}".format(
            self._safe_pdg_attribute_name(part_name)
        )
        preview_rop = out_network.node(rop_name)
        if preview_rop is None:
            preview_rop = out_network.createNode("opengl", rop_name)
        elif preview_rop.type().name() != "opengl":
            raise RuntimeError("{} exists but is not an OpenGL ROP".format(preview_rop.path()))
        self._ensure_preview_camera(preview_rop)
        return preview_rop

    def _ensure_preview_camera(self, preview_rop):
        camera_parm = preview_rop.parm("camera")
        if camera_parm is None:
            return
        camera_path = camera_parm.evalAsString()
        if camera_path and self.get_node(camera_path) is not None:
            return
        obj_network = self.get_node("/obj")
        if obj_network is None:
            return
        camera = obj_network.node("cloth_tool_preview_cam")
        if camera is None:
            camera = obj_network.createNode("cam", "cloth_tool_preview_cam")
            camera.setPosition(hou.Vector2(-3, 2))
        camera_parm.set(camera.path())

    def _set_preview_rop_options(
        self, preview_rop, part_name, version_attr_name, preview_options
    ):
        picture_parm = preview_rop.parm("picture")
        if picture_parm is not None:
            picture_parm.deleteAllKeyframes()
            picture_parm.set(
                "$HIP/cloth_previews/{}_`if(haspdgattrib(\"{}\"), pdgattrib(\"{}\", 0), 1)`.$F4.jpg".format(
                    part_name,
                    version_attr_name,
                    version_attr_name
                )
            )
        self._set_scene_frame_range(preview_rop, ("f1", "f2", "f3"))
        trange_parm = preview_rop.parm("trange")
        if trange_parm is not None:
            trange_parm.set(1)
        tres_parm = preview_rop.parm("tres")
        if tres_parm is not None:
            tres_parm.set(1)
        width, height = preview_options.get("resolution", (960, 540))
        if preview_rop.parm("res1") is not None:
            preview_rop.parm("res1").set(int(width))
        if preview_rop.parm("res2") is not None:
            preview_rop.parm("res2").set(int(height))

    def _set_scene_frame_range(self, node, parm_names):
        if node is None:
            return
        if node.parm("trange") is not None:
            try:
                node.parm("trange").set(1)
            except hou.PermissionError:
                pass
        for parm_name, expression in (
            (parm_names[0], "$FSTART"),
            (parm_names[1], "$FEND"),
            (parm_names[2], None)
        ):
            parm = node.parm(parm_name)
            if parm is not None:
                try:
                    parm.deleteAllKeyframes()
                    if expression is None:
                        parm.set(1)
                    else:
                        parm.setExpression(expression, hou.exprLanguage.Hscript)
                except hou.PermissionError:
                    pass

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
            if token.startswith("@path="):
                token = token[len("@path="):]
                token_match_basename = False
            else:
                token_match_basename = match_basename
            matches = []
            for object_path in all_objects:
                if token_match_basename:
                    candidates = [abc_parser.object_basename(object_path)]
                    candidates.extend(self._path_parts(object_path))
                else:
                    candidates = [
                        object_path,
                        abc_parser.object_basename(object_path),
                    ]
                if any(
                        candidate == token or fnmatch.fnmatchcase(candidate, token)
                        for candidate in candidates):
                    matches.append(object_path)
            if (
                    not matches
                    and not token_match_basename
                    and token.startswith("/")
                    and not any(char in token for char in "*?[")):
                parent_token = token.rstrip("/")
                matches = [
                    object_path for object_path in all_objects
                    if object_path.startswith(parent_token + "/")
                ]
            if not matches and not token_match_basename and not any(char in token for char in "*?["):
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
