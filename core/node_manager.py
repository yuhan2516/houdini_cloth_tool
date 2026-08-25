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

try:
    string_types = (basestring,)
except NameError:
    string_types = (str,)


class NodeManager(object):
    """Houdini-facing service for node paths, generated networks and TOPs.

    The UI routes scene mutation through this class instead of calling HOM
    directly.  That keeps role templates, generated-node names, file cache
    paths, TOP wiring and scene-state recovery under one consistent policy.
    """
    STATE_USER_DATA_KEY = "houdini_cloth_tool_state"
    ROLE_USER_DATA_KEY = "houdini_cloth_tool_roles"
    DEFAULT_SCENE_ROLE_NAME = "xuezu"
    ROLE_OBJECT_SUFFIXES = ("", "_cloth", "_hair")
    ROLE_TEMPLATE_PATHS = (
        (("alembic_node",), "/obj/{role}/full_abc"),
        (("alembic_display",), "/obj/{role}/full_abc"),
        (("role_info_node",), "/obj/null1"),
        (("abc_groups", "collision", "alembic"), "/obj/{role}/alembic40"),
        (("abc_groups", "collision", "display"), "/obj/{role}/col"),
        (("abc_groups", "cloth", "alembic"), "/obj/{role}/alembic42"),
        (("abc_groups", "cloth", "display"), "/obj/{role}/yifu"),
        (("abc_groups", "output", "alembic"), "/obj/{role}/alembic41"),
        (("abc_groups", "output", "display"), "/obj/{role}/warp"),
        (("cloth_parts_root",), "/obj/{role}_cloth/cloth_out"),
        (("centriod_out",), "/obj/{role}_cloth/centriod_out"),
        (("collision_vlp_trans",), "/obj/{role}_cloth/vlp_trans4"),
        (("collision_filecache",), "/obj/{role}_cloth/filecache_outcol"),
        (("collision_out",), "/obj/{role}_cloth/col_out"),
        (("solver_node",), "/obj/{role}_cloth/vellumsolver_sim"),
        (("top_network",), "/obj/{role}_cloth/topnet1"),
        (("warp_dynamic_source",), "/obj/{role}_cloth/vellum_out"),
        (("warp_output_source",), "/obj/{role}_cloth/warp_out"),
        (("hair_abc_node",), "/obj/{role}/alembic27"),
        (("hair_display_node",), "/obj/{role}/hair"),
        (("hair_root",), "/obj/{role}_hair/hair_out"),
        (("hair", "sim_out"), "/obj/{role}_hair/sim_out_hair"),
        (("hair", "rescale_object"), "/obj/cloth_rescale3"),
        (("hair", "abc_out_object"), "/obj/{role}_abc_out"),
        (("hair", "top_network"), "/obj/{role}_hair/topnet1"),
        (("hair", "abc_node"), "/obj/{role}/alembic27"),
        (("hair", "display_node"), "/obj/{role}/hair"),
        (("hair", "root"), "/obj/{role}_hair/hair_out"),
    )
    ROLE_TEMPLATE_NODE_TYPES = {
        "full_abc": ("alembic", "null"),
        "full_abc_display": ("alembic", "null"),
        "role_info": ("null",),
        "collision_abc": ("alembic", "null"),
        "collision_display": ("null",),
        "cloth_abc": ("alembic", "null"),
        "cloth_display": ("null",),
        "output_abc": ("alembic", "null"),
        "output_display": ("null",),
        "cloth_parts_root": ("null",),
        "centriod_out": ("null",),
        "collision_vlp_trans": ("vlp_trans", "xform", "null"),
        "collision_filecache": ("filecache",),
        "collision_out": ("null",),
        "solver": ("vellumsolver", "null"),
        "top_network": ("topnet", "null"),
        "warp_dynamic_source": ("null",),
        "warp_output_source": ("null",),
        "hair_abc": ("alembic", "null"),
        "hair_display": ("null",),
        "hair_root": ("null",),
        "hair_sim_out": ("null",),
        "hair_rescale_object": ("geo",),
        "hair_abc_out_object": ("geo",),
        "hair_top_network": ("topnet",),
    }
    # These are the only externally authored entry nodes that need a stable
    # identity across a HIP rename or network move.  Generated part nodes are
    # recovered from cloth_parts_root by their managed naming convention.
    SCENE_ROLE_BINDINGS = (
        ("full_abc", ("alembic_node",)),
        ("full_abc_display", ("alembic_display",)),
        ("role_info", ("role_info_node",)),
        ("collision_abc", ("abc_groups", "collision", "alembic")),
        ("collision_display", ("abc_groups", "collision", "display")),
        ("cloth_abc", ("abc_groups", "cloth", "alembic")),
        ("cloth_display", ("abc_groups", "cloth", "display")),
        ("output_abc", ("abc_groups", "output", "alembic")),
        ("output_display", ("abc_groups", "output", "display")),
        ("cloth_parts_root", ("cloth_parts_root",)),
        ("centriod_out", ("centriod_out",)),
        ("collision_vlp_trans", ("collision_vlp_trans",)),
        ("collision_filecache", ("collision_filecache",)),
        ("collision_out", ("collision_out",)),
        ("solver", ("solver_node",)),
        ("top_network", ("top_network",)),
        ("warp_dynamic_source", ("warp_dynamic_source",)),
        ("warp_output_source", ("warp_output_source",)),
        ("hair_abc", ("hair_abc_node",)),
        ("hair_display", ("hair_display_node",)),
        ("hair_root", ("hair_root",)),
        ("hair_sim_out", ("hair", "sim_out")),
        ("hair_rescale_object", ("hair", "rescale_object")),
        ("hair_abc_out_object", ("hair", "abc_out_object")),
        ("hair_top_network", ("hair", "top_network")),
    )

    def __init__(self, node_config=None):
        self.node_config = node_config or {}
        self.last_version_outputs = {}
        self.output_matcher = OutputMatcher()
        self.output_match_overrides = {}
        self.output_match_exclusions = []
        self.output_match_auto_disabled_parts = []
        self.output_match_cardinality = "one_to_one"

    def infer_scene_role_name(self, default=None):
        """Infer the role root name from stable scene-entry paths only.

        Generated part, warp, hair group, cache and export nodes may contain
        old role paths after an artist edits or rebuilds a scene.  Those nodes
        should never vote on the project role; only fixed entry bindings do.
        """
        configured = self._safe_optional_name(
            self.node_config.get("scene_role_name", "")
        )
        default = default or self.DEFAULT_SCENE_ROLE_NAME
        counts = {}
        for role, key_path in self.SCENE_ROLE_BINDINGS:
            node_path = self._get_config_path(key_path)
            role_name = self._role_name_from_obj_path(node_path)
            if role_name:
                counts[role_name] = counts.get(role_name, 0) + 1
        if not counts:
            return configured or self._safe_node_name(default)
        if configured and configured in counts:
            return configured
        return sorted(counts.items(), key=lambda item: (-item[1], item[0]))[0][0]

    def current_scene_role_name(self, default=None):
        """Return the explicit scene role before falling back to scene markers.

        The UI and project config are the authoritative source while the tool is
        open.  /obj/null1.role_name is still used as a fallback for reopening an
        existing HIP, but it must not override a role the artist has already set
        in the tool panel.
        """
        configured = self._safe_optional_name(
            self.node_config.get("scene_role_name", "")
        )
        if configured:
            return configured
        info_role_name = self._role_info_scene_role_name()
        if info_role_name:
            return info_role_name
        return self.infer_scene_role_name(default=default)

    def _role_info_scene_role_name(self):
        info_path = self.node_config.get("role_info_node", "")
        node = self.get_node(info_path)
        parm = node.parm("role_name") if node is not None else None
        if parm is None:
            return ""
        try:
            return self._safe_optional_name(parm.evalAsString())
        except Exception:
            return ""

    def apply_scene_role_template(
            self,
            role_name,
            rename_scene_nodes=True,
            create_missing=True,
            bind_roles=True):
        """Apply the standard role-root layout to fixed scene entry nodes.

        The template intentionally touches only stable entry paths and role
        roots.  Part nodes keep their managed names; their stored paths are
        rewritten when they live under the old role root.
        """
        role_name = self._safe_node_name(role_name or self.DEFAULT_SCENE_ROLE_NAME)
        old_role_name = self.infer_scene_role_name(default=role_name)
        result = {
            "role_name": role_name,
            "old_role_name": old_role_name,
            "renamed": {},
            "rename_skipped": {},
            "updated_paths": 0,
            "created": {},
            "existing": {},
            "missing": [],
            "bound": {},
            "bind_missing": [],
        }
        if rename_scene_nodes and old_role_name and old_role_name != role_name:
            rename_result = self.rename_scene_role_roots(old_role_name, role_name)
            result["renamed"] = rename_result.get("renamed", {})
            result["rename_skipped"] = rename_result.get("skipped", {})
        self.node_config, updated = self._replace_role_paths_in_value(
            self.node_config,
            old_role_name,
            role_name
        )
        result["updated_paths"] = updated
        self.node_config["scene_role_name"] = role_name
        self._apply_role_template_paths(role_name)
        if create_missing:
            ensure_result = self.ensure_scene_role_template_nodes(role_name)
            result["created"] = ensure_result.get("created", {})
            result["existing"] = ensure_result.get("existing", {})
            result["missing"] = ensure_result.get("missing", [])
        result["role_info_node"] = self.sync_scene_role_info_node(role_name)
        if bind_roles:
            bind_result = self.bind_scene_node_roles()
            result["bound"] = bind_result.get("bound", {})
            result["bind_missing"] = bind_result.get("missing", [])
            result["cleared"] = bind_result.get("cleared", [])
        return result

    def rename_scene_role_roots(self, old_role_name, new_role_name):
        result = {"renamed": {}, "skipped": {}}
        if hou is None:
            return result
        old_role_name = self._safe_node_name(old_role_name)
        new_role_name = self._safe_node_name(new_role_name)
        if not old_role_name or not new_role_name or old_role_name == new_role_name:
            return result
        obj = self.get_node("/obj")
        if obj is None:
            return result
        for suffix in self.ROLE_OBJECT_SUFFIXES:
            old_root = old_role_name + suffix
            new_root = new_role_name + suffix
            node = self.get_node("/obj/{}".format(old_root))
            if node is None:
                result["skipped"][old_root] = "missing"
                continue
            existing = obj.node(new_root)
            if existing is not None and existing.path() != node.path():
                result["skipped"][old_root] = "target exists: {}".format(existing.path())
                continue
            try:
                node.setName(new_root, unique_name=False)
                result["renamed"][old_root] = node.path()
            except Exception as error:
                result["skipped"][old_root] = str(error)
        return result

    def ensure_scene_role_template_nodes(self, role_name=None):
        result = {"created": {}, "existing": {}, "missing": []}
        if hou is None:
            return result
        role_name = self._safe_node_name(
            role_name
            or self.node_config.get("scene_role_name", "")
            or self.infer_scene_role_name()
        )
        self._ensure_role_object_roots(role_name, result)
        for role, key_path in self.SCENE_ROLE_BINDINGS:
            node_path = self._get_config_path(key_path)
            if not node_path:
                result["missing"].append(role)
                continue
            node = self.get_node(node_path)
            if node is not None:
                result["existing"][role] = node.path()
                continue
            node = self._ensure_node_at_path(
                node_path,
                self.ROLE_TEMPLATE_NODE_TYPES.get(role, ("null",))
            )
            if node is None:
                result["missing"].append(role)
            else:
                result["created"][role] = node.path()
        self.ensure_collision_flow_nodes(create_missing=False)
        return result

    def sync_scene_role_info_node(self, role_name=None):
        """Store the role name on /obj/null1 for scene expressions."""
        if hou is None:
            return ""
        role_name = self._safe_node_name(
            role_name
            or self.node_config.get("scene_role_name", "")
            or self.infer_scene_role_name()
        )
        if not role_name:
            return ""
        info_path = self.node_config.get("role_info_node", "")
        if not info_path:
            info_path = "/obj/null1"
            self.node_config["role_info_node"] = info_path
        node = self._ensure_node_at_path(info_path, ("null",))
        if node is None:
            return ""
        parm = self._ensure_string_parm(node, "role_name", "Role Name")
        if parm is None:
            return ""
        try:
            parm.set(role_name)
        except Exception:
            return ""
        self.node_config["scene_role_name"] = role_name
        self.node_config["role_info_node"] = node.path()
        return node.path()

    def _apply_role_template_paths(self, role_name):
        for key_path, template in self.ROLE_TEMPLATE_PATHS:
            self._set_config_path(key_path, template.format(role=role_name))

    def _role_name_from_obj_path(self, node_path):
        if not isinstance(node_path, str) or not node_path.startswith("/obj/"):
            return ""
        parts = node_path.split("/")
        if len(parts) < 3:
            return ""
        root_name = parts[2]
        if root_name == "null1":
            return ""
        for suffix in sorted(self.ROLE_OBJECT_SUFFIXES, key=len, reverse=True):
            if suffix and root_name.endswith(suffix):
                role_name = root_name[:-len(suffix)]
                return self._safe_node_name(role_name) if role_name else ""
        return self._safe_node_name(root_name)

    def _replace_role_paths_in_value(self, value, old_role_name, new_role_name):
        if not old_role_name or old_role_name == new_role_name:
            return value, 0
        if isinstance(value, dict):
            result = {}
            count = 0
            for key, child in value.items():
                result[key], child_count = self._replace_role_paths_in_value(
                    child,
                    old_role_name,
                    new_role_name
                )
                count += child_count
            return result, count
        if isinstance(value, list):
            result = []
            count = 0
            for child in value:
                new_child, child_count = self._replace_role_paths_in_value(
                    child,
                    old_role_name,
                    new_role_name
                )
                result.append(new_child)
                count += child_count
            return result, count
        if isinstance(value, tuple):
            result = []
            count = 0
            for child in value:
                new_child, child_count = self._replace_role_paths_in_value(
                    child,
                    old_role_name,
                    new_role_name
                )
                result.append(new_child)
                count += child_count
            return tuple(result), count
        if isinstance(value, str):
            replaced = self._replace_role_in_obj_path(
                value,
                old_role_name,
                new_role_name
            )
            return replaced, 1 if replaced != value else 0
        return value, 0

    def _replace_role_in_obj_path(self, node_path, old_role_name, new_role_name):
        if not isinstance(node_path, str) or not node_path.startswith("/obj/"):
            return node_path
        parts = node_path.split("/")
        if len(parts) < 3:
            return node_path
        root_name = parts[2]
        for suffix in sorted(self.ROLE_OBJECT_SUFFIXES, key=len, reverse=True):
            if root_name == old_role_name + suffix:
                parts[2] = new_role_name + suffix
                return "/".join(parts)
        return node_path

    def _ensure_role_object_roots(self, role_name, result=None):
        obj = self.get_node("/obj")
        if obj is None:
            return {}
        roots = {}
        for suffix in self.ROLE_OBJECT_SUFFIXES:
            root_name = self._safe_node_name(role_name + suffix)
            node = obj.node(root_name)
            if node is None:
                try:
                    node = obj.createNode("geo", root_name, run_init_scripts=False)
                except TypeError:
                    try:
                        node = obj.createNode("geo", root_name)
                    except Exception:
                        node = None
                except Exception:
                    node = None
                if node is not None and result is not None:
                    result.setdefault("created", {})["root{}".format(suffix or "_main")] = node.path()
            elif result is not None:
                result.setdefault("existing", {})["root{}".format(suffix or "_main")] = node.path()
            if node is not None:
                roots[suffix] = node
        return roots

    def _ensure_node_at_path(self, node_path, type_names):
        node = self.get_node(node_path)
        if node is not None:
            return node
        if hou is None or not node_path or "/" not in node_path:
            return None
        parent_path, node_name = node_path.rsplit("/", 1)
        parent = self.get_node(parent_path)
        if parent is None:
            parent = self._ensure_parent_obj_container(parent_path)
        if parent is None:
            return None
        return self._create_first_available(
            parent,
            type_names or ("null",),
            self._safe_node_name(node_name)
        )

    def _ensure_parent_obj_container(self, parent_path):
        if not parent_path or not parent_path.startswith("/obj/"):
            return None
        parts = parent_path.split("/")
        if len(parts) != 3:
            return None
        obj = self.get_node("/obj")
        if obj is None:
            return None
        node_name = self._safe_node_name(parts[2])
        node = obj.node(node_name)
        if node is not None:
            return node
        try:
            return obj.createNode("geo", node_name, run_init_scripts=False)
        except TypeError:
            try:
                return obj.createNode("geo", node_name)
            except Exception:
                return None
        except Exception:
            return None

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

    def adopt_existing_scene(self, target_role_name=None, source_role_name=None):
        """Bind this tool to an already-built HIP without creating nodes.

        This is the "old file to new standard file" entry point.  It locates
        stable template nodes that already exist under the best matching source
        role roots, writes those paths into node_config, tags the nodes for
        future Auto Locate, and preserves target_role_name as the desired role
        for a later Apply Role rename.
        """
        result = {
            "target_role": "",
            "source_role": "",
            "adopted": {},
            "missing": [],
            "bound": {},
            "cleared": [],
        }
        if hou is None:
            return result
        target_role = self._safe_optional_name(
            target_role_name or self.node_config.get("scene_role_name", "")
        )
        source_role = self._safe_optional_name(source_role_name or "")
        if not source_role:
            source_role = self._best_existing_scene_role(target_role)
        if not target_role:
            target_role = source_role or self.current_scene_role_name()
        result["target_role"] = target_role
        result["source_role"] = source_role
        if target_role:
            self.node_config["scene_role_name"] = target_role
        if not source_role:
            return result

        for role, key_path in self.SCENE_ROLE_BINDINGS:
            template = self._role_template_for_key_path(key_path)
            if not template:
                result["missing"].append(role)
                continue
            candidate_path = template.format(role=source_role)
            node = self.get_node(candidate_path)
            if node is None:
                result["missing"].append(role)
                continue
            self._set_config_path(key_path, node.path())
            result["adopted"][role] = node.path()

        bind_result = self.bind_scene_node_roles()
        result["bound"] = bind_result.get("bound", {})
        result["cleared"] = bind_result.get("cleared", [])
        result["missing"] = sorted(set(result["missing"] + bind_result.get("missing", [])))
        return result

    def _role_template_for_key_path(self, key_path):
        key_tuple = tuple(key_path)
        for template_key_path, template in self.ROLE_TEMPLATE_PATHS:
            if tuple(template_key_path) == key_tuple:
                return template
        return ""

    def _best_existing_scene_role(self, preferred_role=None):
        scores = self._existing_scene_role_scores()
        if not scores:
            return ""
        preferred_role = self._safe_optional_name(preferred_role or "")
        if preferred_role and preferred_role in scores:
            return preferred_role
        return sorted(scores.items(), key=lambda item: (-item[1], item[0]))[0][0]

    def _existing_scene_role_scores(self):
        result = {}
        obj = self.get_node("/obj")
        if obj is None:
            return result
        try:
            children = list(obj.children())
        except Exception:
            children = []
        root_names = set()
        for node in children:
            try:
                root_names.add(node.name())
            except Exception:
                pass
        role_names = set()
        for root_name in root_names:
            if root_name == "null1":
                continue
            role_name = self._role_name_from_obj_path("/obj/{}".format(root_name))
            if role_name:
                role_names.add(role_name)
        for role_name in role_names:
            score = 0
            for suffix in self.ROLE_OBJECT_SUFFIXES:
                if role_name + suffix in root_names:
                    score += 10
            for key_path, template in self.ROLE_TEMPLATE_PATHS:
                node = self.get_node(template.format(role=role_name))
                if node is not None:
                    score += 1
            if score > 0:
                result[role_name] = score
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

        for key in (
                "alembic_node",
                "solver_node",
                "top_network",
                "collision_vlp_trans",
                "collision_filecache",
                "collision_out"):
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
                "cloth_cache",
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
        if value is None:
            return False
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
        try:
            parm.set(value)
            return True
        except Exception:
            return False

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

    def get_hair_sim_out_path(self):
        path = self.node_config.get("hair", {}).get("sim_out", "")
        if path:
            return path
        role_name = self.current_scene_role_name(default=self.DEFAULT_SCENE_ROLE_NAME)
        return "/obj/{}_hair/sim_out_hair".format(role_name)

    def get_hair_rescale_object_path(self):
        return (
            self.node_config.get("hair", {}).get("rescale_object", "")
            or "/obj/cloth_rescale3"
        )

    def get_hair_abc_out_object_path(self):
        path = self.node_config.get("hair", {}).get("abc_out_object", "")
        if path:
            return path
        role_name = self.current_scene_role_name(default=self.DEFAULT_SCENE_ROLE_NAME)
        return "/obj/{}_abc_out".format(role_name)

    def get_hair_top_network_path(self):
        path = self.node_config.get("hair", {}).get("top_network", "")
        if path:
            return path
        role_name = self.current_scene_role_name(default=self.DEFAULT_SCENE_ROLE_NAME)
        return "/obj/{}_hair/topnet1".format(role_name)

    def get_hair_abc_output_dir(self):
        return self.node_config.get("hair", {}).get(
            "abc_output_dir",
            "$HIP/hair_abc"
        )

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
                "key": "cloth_cache",
                "label": "Cloth Out File Cache",
                "type": "filecache",
                "node_name_type": "clothout",
                "configurable": True,
                "ui_visible": False,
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

    def get_solver_input_mode(self):
        data = self.node_config.get("solver_input", {})
        return self._normalized_solver_input_mode(data.get("mode", "active_part"))

    def set_solver_input_mode(self, mode):
        mode = self._normalized_solver_input_mode(mode)
        self.node_config.setdefault("solver_input", {})["mode"] = mode
        return mode

    def get_solver_input_selected_parts(self):
        data = self.node_config.get("solver_input", {}) or {}
        return self._normalized_solver_input_part_names(
            data.get("selected_parts", [])
        )

    def set_solver_input_selected_parts(self, part_names):
        parts = self._normalized_solver_input_part_names(part_names)
        self.node_config.setdefault("solver_input", {})["selected_parts"] = parts
        return parts

    def rename_solver_input_part(self, old_part_name, new_part_name):
        if not old_part_name or not new_part_name:
            return
        data = self.node_config.setdefault("solver_input", {})
        for key in ("selected_parts", "parts"):
            values = []
            for part_name in data.get(key, []) or []:
                values.append(new_part_name if part_name == old_part_name else part_name)
            data[key] = self._normalized_solver_input_part_names(values)

    def remove_solver_input_part(self, part_name):
        if not part_name:
            return
        data = self.node_config.setdefault("solver_input", {})
        for key in ("selected_parts", "parts"):
            data[key] = [
                name for name in self._normalized_solver_input_part_names(
                    data.get(key, []) or []
                )
                if name != part_name
            ]

    def ensure_solver_input_nodes(self, active_part=None, mode=None, selected_parts=None):
        """Merge selected part pack streams into a fixed solver-input cache chain.

        The tool supports three user-facing scopes: active part, selected parts
        and all parts.  Only the merge/null/cache helper nodes are maintained
        here; the final solver connection remains user-controlled in the scene.
        """
        mode = self._normalized_solver_input_mode(mode or self.get_solver_input_mode())
        solver_input_data = self.node_config.setdefault("solver_input", {})
        if selected_parts is not None:
            solver_input_data["selected_parts"] = self._normalized_solver_input_part_names(
                selected_parts
            )
        result = {
            "created": False,
            "mode": mode,
            "parts": [],
            "selected_parts": self._normalized_solver_input_part_names(
                solver_input_data.get("selected_parts", [])
            ),
            "merge": "",
            "null": "",
            "input_cache": "",
            "solver": self.node_config.get("solver_node", ""),
        }
        if hou is None:
            return result
        solver = self.get_node(self.node_config.get("solver_node", ""))
        if solver is None:
            return result
        parent = solver.parent()
        if parent is None:
            return result

        pack_nodes = self._solver_input_pack_nodes(active_part, result["mode"])
        if not pack_nodes:
            if result["mode"] == "selected_parts":
                # Keep helper nodes valid even when the user intentionally
                # selects an empty set.  Downstream TOP nodes can then still
                # reference filecache_vellumin without rebuilding the network.
                cleared = self._clear_existing_solver_input_nodes(parent)
                if cleared.get("updated"):
                    data = self.node_config.setdefault("solver_input", {})
                    data["mode"] = result["mode"]
                    data["merge"] = cleared.get("merge", "")
                    data["null"] = cleared.get("null", "")
                    data["parts"] = []
                    input_cache = self.ensure_solver_input_cache_node(
                        parent=parent,
                        null_node=self.get_node(data["null"]),
                        active_part=active_part
                    )
                    if input_cache is not None:
                        data["input_cache"] = input_cache.path()
                    result.update({
                        "created": True,
                        "parts": [],
                        "merge": data["merge"],
                        "null": data["null"],
                        "input_cache": data.get("input_cache", ""),
                        "solver": solver.path(),
                    })
            return result

        merge = parent.node("merge_solver_input")
        if merge is not None and not self._node_type_matches(merge, "merge"):
            return result
        merge_created = False
        if merge is None:
            try:
                merge = parent.createNode("merge", "merge_solver_input")
                merge_created = True
            except Exception:
                return result
        null_node = parent.node("null_solver_input")
        if null_node is not None and not self._node_type_matches(null_node, "null"):
            return result
        null_created = False
        if null_node is None:
            try:
                null_node = parent.createNode("null", "null_solver_input")
                null_created = True
            except Exception:
                return result

        try:
            for input_index in reversed(range(len(merge.inputs()))):
                merge.setInput(input_index, None)
        except Exception:
            pass
        for input_index, item in enumerate(pack_nodes):
            try:
                merge.setInput(input_index, item["node"])
            except Exception:
                pass
        try:
            null_node.setInput(0, merge)
        except Exception:
            pass
        input_cache = self.ensure_solver_input_cache_node(
            parent=parent,
            null_node=null_node,
            active_part=active_part
        )
        if merge_created:
            try:
                merge.setPosition(solver.position() + hou.Vector2(-1.5, 2.8))
            except Exception:
                pass
        if null_created:
            try:
                null_node.setPosition(solver.position() + hou.Vector2(-1.5, 1.4))
            except Exception:
                pass

        data = self.node_config.setdefault("solver_input", {})
        data["mode"] = result["mode"]
        data["merge"] = merge.path()
        data["null"] = null_node.path()
        data["input_cache"] = input_cache.path() if input_cache is not None else ""
        data["parts"] = [item["part"] for item in pack_nodes]
        result.update({
            "created": True,
            "parts": data["parts"],
            "selected_parts": self._normalized_solver_input_part_names(
                data.get("selected_parts", [])
            ),
            "merge": merge.path(),
            "null": null_node.path(),
            "input_cache": data["input_cache"],
            "solver": solver.path(),
        })
        return result

    def ensure_solver_input_cache_node(
            self, parent=None, null_node=None, active_part=None):
        """Create/configure the fixed cache directly after null_solver_input.

        The cache file name is derived from the solver input scope, not just
        the active part, so active/selected/all cooks do not overwrite each
        other when the user changes merge_solver_input mode.
        """
        if hou is None:
            return None
        if null_node is None:
            data = self.node_config.get("solver_input", {}) or {}
            null_node = self.get_node(data.get("null", ""))
        if null_node is None and parent is not None:
            null_node = parent.node("null_solver_input")
        if null_node is None:
            return None
        parent = parent or null_node.parent()
        if parent is None:
            return None
        node = parent.node("filecache_vellumin")
        created = False
        if node is not None and not self._node_type_matches(node, "filecache"):
            return None
        if node is None:
            try:
                node = parent.createNode("filecache", "filecache_vellumin")
                created = True
            except Exception:
                return None
        try:
            node.setInput(0, null_node)
        except Exception:
            pass
        if created:
            try:
                node.setPosition(null_node.position() + hou.Vector2(0, -1.4))
            except Exception:
                pass
        self._configure_solver_input_filecache(node, active_part=active_part)
        self.node_config.setdefault("solver_input", {})["input_cache"] = node.path()
        return node

    def _clear_existing_solver_input_nodes(self, parent):
        result = {"updated": False, "merge": "", "null": ""}
        if parent is None:
            return result
        merge = parent.node("merge_solver_input")
        if merge is not None and not self._node_type_matches(merge, "merge"):
            merge = None
        null_node = parent.node("null_solver_input")
        if null_node is not None and not self._node_type_matches(null_node, "null"):
            null_node = None
        if merge is None and null_node is None:
            return result
        if merge is not None:
            result["merge"] = merge.path()
            try:
                for input_index in reversed(range(len(merge.inputs()))):
                    merge.setInput(input_index, None)
                result["updated"] = True
            except Exception:
                pass
        if null_node is not None:
            result["null"] = null_node.path()
            try:
                null_node.setInput(0, merge)
                result["updated"] = True
            except Exception:
                pass
        return result

    def _solver_input_pack_nodes(self, active_part, mode):
        part_names = []
        if mode == "all_parts":
            part_names = sorted(self.node_config.get("parts", {}))
        elif mode == "selected_parts":
            part_names = [
                name for name in self.get_solver_input_selected_parts()
                if name in self.node_config.get("parts", {})
            ]
        elif active_part:
            part_names = [active_part]
        result = []
        for part_name in part_names:
            self.ensure_part_flow_nodes(part_name)
            part_data = self.node_config.get("parts", {}).get(part_name, {})
            pack = self.get_node(part_data.get("vellumpack", ""))
            if pack is not None:
                result.append({"part": part_name, "node": pack})
        return result

    def solver_input_part_names(self, active_part=None, mode=None, selected_parts=None):
        """Return the part names that should currently feed solver-side work.

        This is the non-mutating companion to ``ensure_solver_input_nodes``.  It
        is used by TOP sync so part cache ROP Fetch nodes can follow the same
        enable order as ``merge_solver_input`` without forcing a SOP rebuild.
        """
        available = self.node_config.get("parts", {}) or {}
        solver_input_data = self.node_config.get("solver_input", {}) or {}
        actual_parts = self._normalized_solver_input_part_names(
            solver_input_data.get("parts", [])
        )
        if actual_parts:
            return [name for name in actual_parts if name in available]

        mode = self._normalized_solver_input_mode(mode or self.get_solver_input_mode())
        if selected_parts is not None:
            part_names = self._normalized_solver_input_part_names(selected_parts)
        elif mode == "all_parts":
            part_names = sorted(available)
        elif mode == "selected_parts":
            part_names = self.get_solver_input_selected_parts()
        elif active_part:
            part_names = [active_part]
        else:
            part_names = []
        return [
            name for name in self._normalized_solver_input_part_names(part_names)
            if name in available
        ]

    def solver_input_cache_key(self, active_part=None):
        mode = self.get_solver_input_mode()
        if mode == "all_parts":
            return "solverinput_all"
        if mode == "selected_parts":
            return "solverinput_selected"
        parts = self.solver_input_part_names(active_part, mode="active_part")
        part_name = parts[0] if parts else active_part
        return self._safe_pdg_attribute_name(part_name or "active")

    def _normalized_solver_input_mode(self, mode):
        mode = str(mode or "active_part").strip().lower()
        aliases = {
            "active": "active_part",
            "single": "active_part",
            "current": "active_part",
            "all": "all_parts",
            "merge_all": "all_parts",
            "selected": "selected_parts",
            "selection": "selected_parts",
            "multi": "selected_parts",
            "multiple": "selected_parts",
            "manual": "selected_parts",
        }
        mode = aliases.get(mode, mode)
        if mode not in ("active_part", "selected_parts", "all_parts"):
            return "active_part"
        return mode

    def _normalized_solver_input_part_names(self, part_names):
        if isinstance(part_names, string_types):
            part_names = [part_names]
        result = []
        seen = set()
        for part_name in part_names or []:
            name = str(part_name or "").strip()
            if not name or name in seen:
                continue
            seen.add(name)
            result.append(name)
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
            group_name = self._hair_group_token(group_name)
            if not group_name:
                continue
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
        previous_groups = hair_data.setdefault("groups", {})
        hair_groups = {}
        result = {}
        for index, group_name in enumerate(sorted(groups)):
            result[group_name] = self._ensure_hair_group_nodes(
                root,
                group_name,
                groups[group_name],
                index,
                len(groups)
            )
            if group_name in previous_groups and previous_groups[group_name].get("flow"):
                result[group_name]["flow"] = previous_groups[group_name].get("flow", {})
            hair_groups[group_name] = result[group_name]
        hair_data["groups"] = hair_groups
        self._ensure_hair_flow_nodes(root, result)
        merge_node = self._ensure_hair_merge_node(root, result)
        hair_data["merge"] = merge_node.path() if merge_node is not None else ""
        disabled_merge = self.get_node(hair_data.get("disabled_merge", ""))
        return {
            "created": True,
            "groups": result,
            "merge": merge_node.path() if merge_node is not None else "",
            "disabled_merge": disabled_merge.path() if disabled_merge is not None else "",
        }

    def ensure_hair_flow_nodes(self):
        if hou is None:
            return {}
        root = self.ensure_hair_root_node()
        hair_data = self.node_config.setdefault("hair", {})
        self.sync_existing_hair_groups_from_scene()
        all_groups = hair_data.setdefault("groups", {})
        groups = {
            group_name: all_groups[group_name]
            for group_name in self.hair_group_names()
            if group_name in all_groups
        }
        if root is None or not groups:
            return {}
        self._ensure_hair_flow_nodes(root, groups)
        merge_node = self._ensure_hair_merge_node(root, all_groups)
        hair_data["merge"] = merge_node.path() if merge_node is not None else ""
        disabled_merge = self.get_node(hair_data.get("disabled_merge", ""))
        hair_data["disabled_merge"] = disabled_merge.path() if disabled_merge is not None else ""
        return groups

    def hair_group_names(self):
        groups = self.node_config.get("hair", {}).get("groups", {}) or {}
        return [
            group_name for group_name in sorted(groups)
            if self._hair_group_is_scene_valid(groups.get(group_name, {}))
        ]

    def _hair_group_is_scene_valid(self, group_data):
        if hou is None:
            return bool(group_data)
        for key in ("null", "blast", "group", "attribute_wrangle", "vellum_hair", "vellum_pin", "vellumpack"):
            if self.get_node((group_data or {}).get(key, "")) is not None:
                return True
        return False

    def sync_existing_hair_groups_from_scene(self):
        if hou is None:
            return {}
        root = self.get_node(self.get_hair_root_path())
        parent = root.parent() if root is not None else None
        if parent is None:
            return {}
        hair_data = self.node_config.setdefault("hair", {})
        groups = hair_data.setdefault("groups", {})
        discovered = {}
        try:
            children = list(parent.children())
        except Exception:
            children = []
        for node in children:
            try:
                name = node.name()
            except Exception:
                continue
            if not name.startswith("null_"):
                continue
            group_name = name[len("null_"):]
            group_data = groups.setdefault(group_name, {"name": group_name})
            group_data["name"] = group_name
            group_data["null"] = node.path()
            for key, prefix in (
                    ("blast", "blast_"),
                    ("group", "grp_"),
                    ("attribute_wrangle", "attribwrangle_"),
                    ("vellum_hair", "vellum_hair_"),
                    ("vellum_pin", "vellum_pin_"),
                    ("vellumpack", "vellumpack_")):
                candidate = parent.node(prefix + group_name)
                if candidate is not None:
                    group_data[key] = candidate.path()
            self._sync_hair_flow_state_from_nodes(group_name, group_data)
            discovered[group_name] = group_data
        stale = [
            group_name for group_name, group_data in groups.items()
            if group_name not in discovered and not self._hair_group_is_scene_valid(group_data)
        ]
        for group_name in stale:
            groups.pop(group_name, None)
        return discovered

    def _sync_hair_flow_state_from_nodes(self, group_name, group_data):
        flow = group_data.setdefault("flow", {})
        solve_enabled = flow.get("solve_enabled", True)
        solver_nodes_found = False
        for key in ("vellum_hair", "vellum_pin", "vellumpack"):
            node = self.get_node(group_data.get(key, ""))
            if node is None:
                continue
            solver_nodes_found = True
            try:
                if node.isBypassed():
                    solve_enabled = False
            except Exception:
                pass
        if solver_nodes_found or "solve_enabled" not in flow:
            flow["solve_enabled"] = bool(solve_enabled)
        vellum_hair = self.get_node(group_data.get("vellum_hair", ""))
        if vellum_hair is not None:
            values = flow.setdefault("vellum_hair", {})
            for parm_name in (
                    "density",
                    "thickness",
                    "stretchstiffness",
                    "stretchstiffnessexp",
                    "bendstiffness",
                    "bendstiffnessexp",
                    "benddampingratio"):
                parm = vellum_hair.parm(parm_name)
                if parm is None:
                    continue
                try:
                    value = parm.evalAsString() if parm_name.endswith("exp") else parm.eval()
                    values[parm_name] = int(float(value)) if parm_name.endswith("exp") else value
                except Exception:
                    pass
        vellum_pin = self.get_node(group_data.get("vellum_pin", ""))
        if vellum_pin is not None:
            values = flow.setdefault("vellum_pin", {})
            for parm_name in ("stretchstiffness", "stretchstiffnessexp"):
                parm = vellum_pin.parm(parm_name)
                if parm is None:
                    continue
                try:
                    value = parm.evalAsString() if parm_name.endswith("exp") else parm.eval()
                    values[parm_name] = int(float(value)) if parm_name.endswith("exp") else value
                except Exception:
                    pass
    def get_hair_group_data(self, group_name):
        return (
            self.node_config
            .setdefault("hair", {})
            .setdefault("groups", {})
            .setdefault(group_name, {})
        )

    def get_hair_flow_node_path(self, group_name, key):
        return self.get_hair_group_data(group_name).get(key, "")

    def get_hair_flow_node_parm(self, group_name, key, parm_name, default=None):
        return self.get_node_parm(
            self.get_hair_flow_node_path(group_name, key),
            parm_name,
            default
        )

    def set_hair_flow_node_parm(self, group_name, key, parm_name, value):
        node = self.get_node(self.get_hair_flow_node_path(group_name, key))
        return self._set_node_parm_if_exists(node, parm_name, value)

    def set_hair_flow_node_menu_parm(self, group_name, key, parm_name, value):
        node = self.get_node(self.get_hair_flow_node_path(group_name, key))
        return self._set_menu_parm_if_valid(node, parm_name, value)

    def set_hair_flow_stiffness_exp(self, group_name, key, parm_name, value):
        node = self.get_node(self.get_hair_flow_node_path(group_name, key))
        return self._set_vellum_stiffness_exp(node, parm_name, value)

    def hair_group_solve_enabled(self, group_name):
        flow = self.get_hair_group_data(group_name).setdefault("flow", {})
        if "solve_enabled" not in flow:
            flow["solve_enabled"] = True
        return bool(flow.get("solve_enabled", True))

    def set_hair_group_solve_enabled(self, group_name, enabled):
        group_data = self.get_hair_group_data(group_name)
        group_data.setdefault("flow", {})["solve_enabled"] = bool(enabled)
        for key in ("vellum_hair", "vellum_pin", "vellumpack"):
            node = self.get_node(group_data.get(key, ""))
            if node is not None:
                try:
                    node.bypass(not bool(enabled))
                except Exception:
                    pass
        return True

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

    def _ensure_hair_flow_nodes(self, root, group_results):
        parent = root.parent() if root is not None else None
        if parent is None:
            return {}
        result = {}
        for index, group_name in enumerate(sorted(group_results or {})):
            group_data = group_results[group_name]
            safe_group = self._safe_node_name(group_name)
            previous = self.get_node(group_data.get("null", ""))
            if previous is None:
                result[group_name] = group_data
                continue

            wrangle = self._ensure_child_sop_node(
                parent,
                "attribwrangle",
                "attribwrangle_{}".format(safe_group),
                previous,
                self._hair_layout_position(root, index, len(group_results), 4)
            )
            if wrangle is not None:
                self._configure_hair_glue_wrangle(group_name, wrangle)
                group_data["attribute_wrangle"] = wrangle.path()
                previous = wrangle

            solve_enabled = self.hair_group_solve_enabled(group_name)
            if not solve_enabled:
                self.set_hair_group_solve_enabled(group_name, False)
                result[group_name] = group_data
                continue

            vellum_hair = self._ensure_child_sop_node(
                parent,
                "vellumconstraints",
                "vellum_hair_{}".format(safe_group),
                previous,
                self._hair_layout_position(root, index, len(group_results), 5)
            )
            if vellum_hair is not None:
                self._configure_hair_vellum(group_name, vellum_hair)
                group_data["vellum_hair"] = vellum_hair.path()
                previous = vellum_hair

            vellum_pin = self._ensure_child_sop_node(
                parent,
                "vellumconstraints",
                "vellum_pin_{}".format(safe_group),
                previous,
                self._hair_layout_position(root, index, len(group_results), 6)
            )
            if vellum_pin is not None:
                self._configure_hair_pin(group_name, vellum_pin)
                self._connect_second_input_from_output(vellum_pin, vellum_hair, 1)
                group_data["vellum_pin"] = vellum_pin.path()
                previous = vellum_pin

            vellumpack = self._ensure_child_sop_node(
                parent,
                "vellumpack",
                "vellumpack_{}".format(safe_group),
                previous,
                self._hair_layout_position(root, index, len(group_results), 7)
            )
            if vellumpack is not None:
                self._set_node_parm_if_exists(vellumpack, "doname", 1)
                self._connect_second_input_from_output(vellumpack, vellum_pin, 1)
                group_data["vellumpack"] = vellumpack.path()
            result[group_name] = group_data
        return result

    def _configure_hair_glue_wrangle(self, group_name, wrangle):
        if wrangle is None:
            return
        self._ensure_float_ramp_parm(wrangle, "ramp_curveu", "Glue CurveU Ramp")
        self._ensure_float_ramp_parm(wrangle, "ramp_vblend", "Velocity Blend Ramp")
        snippet = (
            'if(@curveu <0.02){\n'
            '    f@glue=1;\n'
            '}\n'
            'else{\n'
            '    f@glue = chramp("ramp_curveu",@curveu);\n'
            '     f@vblend = chramp("ramp_vblend",@curveu);\n'
            '    @Cd = @glue;\n'
            '}    \n'
            '@disableexternal =@glue;'
        )
        self._set_node_parm_if_exists(wrangle, "snippet", snippet)

    def _configure_hair_vellum(self, group_name, node):
        flow = (
            self.get_hair_group_data(group_name)
            .setdefault("flow", {})
            .setdefault("vellum_hair", {})
        )
        self._set_menu_parm_if_valid(node, "constrainttype", "hair")
        self._set_menu_parm_if_valid(node, "domass", "calcvarying")
        self._set_node_parm_if_exists(node, "density", flow.get("density", 0.000003))
        self._set_menu_parm_if_valid(node, "dothickness", "on")
        self._set_node_parm_if_exists(node, "thickness", flow.get("thickness", 0.0003))
        self._set_node_parm_if_exists(node, "pingroup", "roots")
        self._set_node_parm_if_exists(node, "matchanimation", 1)
        self._set_node_parm_if_exists(node, "stretchstiffness", flow.get("stretchstiffness", 1))
        self._set_menu_parm_if_valid(node, "stretchstiffnessexp", str(flow.get("stretchstiffnessexp", 3)))
        self._set_node_parm_if_exists(node, "bendstiffness", flow.get("bendstiffness", 5))
        self._set_menu_parm_if_valid(node, "bendstiffnessexp", str(flow.get("bendstiffnessexp", -7)))
        self._set_node_parm_if_exists(node, "benddampingratio", flow.get("benddampingratio", 0.03))

    def _configure_hair_pin(self, group_name, node):
        flow = (
            self.get_hair_group_data(group_name)
            .setdefault("flow", {})
            .setdefault("vellum_pin", {})
        )
        self._set_menu_parm_if_valid(node, "constrainttype", "pin")
        self._set_menu_parm_if_valid(node, "pintype", "soft")
        self._set_menu_parm_if_valid(node, "pinrotation", "none")
        self._set_node_parm_if_exists(node, "matchanimation", 1)
        self._set_node_parm_if_exists(node, "stretchstiffness", flow.get("stretchstiffness", 5))
        self._set_menu_parm_if_valid(node, "stretchstiffnessexp", str(flow.get("stretchstiffnessexp", -3)))
        self._set_menu_parm_if_valid(node, "stretchstiffnessscalemode", "attrib")
        self._set_node_parm_if_exists(node, "stretchstiffnessattrib", "glue")

    def _ensure_hair_merge_node(self, root, group_results):
        parent = root.parent() if root is not None else None
        if parent is None:
            return None
        merge = self._ensure_child_merge_node(
            parent,
            "merge_hair",
            self._hair_layout_position(root, 0, 1, 8)
        )
        disabled_merge = self._ensure_child_merge_node(
            parent,
            "merge_hair_disabled",
            self._hair_layout_position(root, 0, 1, 9)
        )
        if merge is None:
            return None
        enabled_nodes = []
        disabled_nodes = []
        for group_name in sorted(group_results or {}):
            group_data = group_results[group_name]
            solve_enabled = self.hair_group_solve_enabled(group_name)
            if not solve_enabled:
                disabled_node = (
                    self.get_node(group_data.get("attribute_wrangle", ""))
                    or self.get_node(group_data.get("null", ""))
                )
                if disabled_node is not None:
                    disabled_nodes.append(disabled_node)
                continue
            output_node = (
                self.get_node(group_data.get("vellumpack", ""))
                or self.get_node(group_data.get("attribute_wrangle", ""))
            )
            if output_node is not None:
                enabled_nodes.append(output_node)
        self._set_merge_inputs(merge, enabled_nodes)
        self._set_merge_inputs(disabled_merge, disabled_nodes)
        hair_data = self.node_config.setdefault("hair", {})
        hair_data["merge"] = merge.path()
        hair_data["disabled_merge"] = disabled_merge.path() if disabled_merge is not None else ""
        return merge

    def _ensure_child_merge_node(self, parent, node_name, position):
        node = parent.node(node_name) if parent is not None else None
        if node is not None and not self._node_type_matches(node, "merge"):
            return None
        if node is None:
            try:
                node = parent.createNode("merge", node_name)
                node.setPosition(position)
            except Exception:
                return None
        return node

    def _set_merge_inputs(self, merge, input_nodes):
        if merge is None:
            return False
        try:
            clear_count = max(
                len(merge.inputs()),
                len(input_nodes or []),
                len(getattr(merge, "inputConnections", lambda: [])())
            )
            for input_index in range(clear_count):
                merge.setInput(input_index, None)
            for input_index, input_node in enumerate(input_nodes or []):
                merge.setInput(input_index, input_node)
            return True
        except Exception:
            return False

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
        target = self._hair_group_token(group_name)
        for object_path in object_paths or []:
            normalized = str(object_path or "").replace("\\", "/").strip("/")
            parts = [part for part in normalized.split("/") if part]
            if not parts or not target:
                continue
            safe_parts = [self._hair_group_token(part) for part in parts]
            try:
                index = safe_parts.index(target)
            except ValueError:
                continue
            prefix = "/" + "/".join(parts[:index + 1])
            if prefix not in prefixes:
                prefixes.append(prefix)
        if not prefixes:
            prefixes = ["/" + (target or "hair")]
        pattern = " ".join("@path={}*".format(prefix) for prefix in prefixes if prefix and prefix != "/")
        return pattern or "@path=/{}*".format(target or "hair")

    def _hair_group_token(self, group_name):
        token = str(group_name or "").replace("\\", "/").strip().strip("/")
        if not token:
            token = "hair"
        return self._safe_node_name(token.rsplit("/", 1)[-1])

    def ensure_hair_abc_export_nodes(self, mode="split", options=None):
        """Build/update the post-sim hair ABC export staging network.

        Two modes are supported:
        - ``direct``: export the complete /obj/<role>_hair/sim_out_hair stream.
        - ``split``: blast sim_out_hair again by the stored hair group rule,
          then stage each group through /obj/cloth_rescale3 and
          /obj/<role>_abc_out before a SOP rop_alembic node writes the ABC.
        """
        result = {
            "created": False,
            "mode": mode,
            "exports": {},
            "sim_out": self.get_hair_sim_out_path(),
            "rescale_object": self.get_hair_rescale_object_path(),
            "abc_out_object": self.get_hair_abc_out_object_path(),
            "top_network": self.get_hair_top_network_path(),
        }
        if hou is None:
            return result
        options = dict(options or {})
        mode = mode or options.get("mode") or "split"
        output_dir = options.get("output_dir") or self.get_hair_abc_output_dir()
        frame_range = self._normalized_frame_options(options)
        sim_out = self.get_node(result["sim_out"])
        if sim_out is None:
            raise RuntimeError(
                "Hair sim output node does not exist: {}".format(result["sim_out"])
            )
        hair_parent = sim_out.parent()
        if hair_parent is None:
            raise RuntimeError("Hair sim output has no parent network: {}".format(sim_out.path()))

        rescale_object = self._ensure_node_at_path(
            result["rescale_object"],
            self.ROLE_TEMPLATE_NODE_TYPES.get("hair_rescale_object", ("geo",))
        )
        abc_out_object = self._ensure_node_at_path(
            result["abc_out_object"],
            self.ROLE_TEMPLATE_NODE_TYPES.get("hair_abc_out_object", ("geo",))
        )
        if rescale_object is None or abc_out_object is None:
            raise RuntimeError("Unable to create hair ABC staging objects.")
        result["rescale_object"] = rescale_object.path()
        result["abc_out_object"] = abc_out_object.path()

        export_sources = self._hair_export_sources_for_mode(mode, sim_out)
        if not export_sources:
            return result

        for index, export_info in enumerate(export_sources):
            group_name = export_info["group"]
            source_node = export_info["source"]
            source_node = self._ensure_hair_export_group_source(
                hair_parent,
                sim_out,
                group_name,
                export_info.get("group_pattern", ""),
                index,
                len(export_sources),
                split=(mode != "direct")
            )
            if source_node is None:
                continue

            rescale_null = self._ensure_hair_rescale_reader(
                rescale_object,
                group_name,
                source_node,
                index,
                len(export_sources)
            )
            abc_nodes = self._ensure_hair_abc_out_reader_and_rop(
                abc_out_object,
                group_name,
                rescale_null,
                output_dir,
                frame_range,
                index,
                len(export_sources)
            )
            result["exports"][group_name] = {
                "source": source_node.path(),
                "rescale_null": rescale_null.path() if rescale_null is not None else "",
                "abc_object_merge": abc_nodes.get("object_merge", ""),
                "abc_null": abc_nodes.get("null", ""),
                "rop_alembic": abc_nodes.get("rop_alembic", ""),
                "filename": abc_nodes.get("filename", ""),
            }
            result["created"] = True

        hair_data = self.node_config.setdefault("hair", {})
        hair_data["sim_out"] = sim_out.path()
        hair_data["rescale_object"] = rescale_object.path()
        hair_data["abc_out_object"] = abc_out_object.path()
        hair_data["abc_output_dir"] = output_dir
        hair_data["abc_export_mode"] = mode
        hair_data["abc_frame_range"] = frame_range
        hair_data["abc_exports"] = result["exports"]
        return result

    def ensure_hair_abc_top_nodes(self, mode="split", options=None):
        """Create TOP ropfetch nodes for every managed hair ABC rop_alembic."""
        options = dict(options or {})
        export_result = self.ensure_hair_abc_export_nodes(mode=mode, options=options)
        result = {
            "top_network": self.get_hair_top_network_path(),
            "fetches": {},
            "exports": export_result.get("exports", {}),
        }
        if hou is None:
            return result
        top_network = self._ensure_node_at_path(
            result["top_network"],
            self.ROLE_TEMPLATE_NODE_TYPES.get("hair_top_network", ("topnet",))
        )
        if top_network is None:
            raise RuntimeError(
                "Unable to create hair TOP network: {}".format(result["top_network"])
            )
        result["top_network"] = top_network.path()
        previous = None
        for index, group_name in enumerate(sorted(export_result.get("exports", {}))):
            export_data = export_result["exports"][group_name]
            rop = self.get_node(export_data.get("rop_alembic", ""))
            if rop is None:
                continue
            fetch_name = "hairabcfetch_{}".format(self._safe_pdg_attribute_name(group_name))
            fetch = top_network.node(fetch_name)
            created = False
            if fetch is None:
                fetch = top_network.createNode("ropfetch", fetch_name)
                created = True
            elif fetch.type().name() != "ropfetch":
                raise RuntimeError("{} exists but is not a ROP Fetch TOP".format(fetch_name))
            self._configure_ropfetch_for_rop(
                fetch,
                rop,
                cache_mode="writefiles",
                single_task=True,
                frame_options=options
            )
            if created:
                if previous is not None:
                    self._set_top_node_input(fetch, previous)
                try:
                    fetch.setPosition(hou.Vector2(0, -1.5 * (index + 1)))
                except Exception:
                    pass
            else:
                self._set_top_node_input_if_empty(fetch, previous)
            previous = fetch
            result["fetches"][group_name] = fetch.path()
        hair_data = self.node_config.setdefault("hair", {})
        hair_data["top_network"] = top_network.path()
        hair_data["abc_top_fetches"] = result["fetches"]
        return result

    def _hair_export_sources_for_mode(self, mode, sim_out):
        if mode == "direct":
            return [{
                "group": "hair",
                "source": sim_out,
                "group_pattern": "",
            }]
        self.sync_existing_hair_groups_from_scene()
        groups = self.node_config.get("hair", {}).get("groups", {}) or {}
        exports = []
        for group_name in self.hair_group_names():
            group_data = groups.get(group_name, {}) or {}
            group_pattern = group_data.get("group_pattern") or self._hair_group_pattern(
                group_name,
                group_data.get("object_paths", [])
            )
            exports.append({
                "group": group_name,
                "source": sim_out,
                "group_pattern": group_pattern,
            })
        return exports

    def _ensure_hair_export_group_source(
            self, parent, sim_out, group_name, group_pattern, index, total_count,
            split=True):
        safe_group = self._safe_node_name(group_name)
        previous = sim_out
        row = 1
        if split:
            blast = self._ensure_child_sop_node(
                parent,
                "blast",
                "blast_export_{}".format(safe_group),
                sim_out,
                self._hair_export_layout_position(sim_out, index, total_count, row)
            )
            if blast is None:
                return None
            self._set_node_parm_if_exists(
                blast,
                "group",
                group_pattern or self._hair_group_pattern(group_name, [])
            )
            self._configure_blast_keep_selected(blast)
            previous = blast
            row += 1
        clean = self._ensure_child_sop_node(
            parent,
            "clean",
            "clean_export_{}".format(safe_group),
            previous,
            self._hair_export_layout_position(sim_out, index, total_count, row)
        )
        if clean is not None:
            self._configure_hair_export_clean(clean)
            previous = clean
            row += 1
        null_node = self._ensure_child_sop_node(
            parent,
            "null",
            "export_{}".format(safe_group),
            previous,
            self._hair_export_layout_position(sim_out, index, total_count, row)
        )
        return null_node

    def _configure_hair_export_clean(self, clean):
        if clean is None:
            return False
        for parm_name in (
                "fusepts",
                "deldegengeo",
                "removeunusedgrp",
                "orientpoly",
                "reversewinding",
                "fixoverlap",
                "deleteoverlap",
                "delunusedpts",
                "dodelattribs",
                "delnans",
                "make_manifold",
                "delete_small"):
            self._set_node_parm_if_exists(clean, parm_name, 0)
        self._set_node_parm_if_exists(clean, "dodelgroups", 1)
        self._set_node_parm_if_exists(clean, "delgroups", "*")
        return True

    def _ensure_hair_rescale_reader(
            self, rescale_object, group_name, source_node, index, total_count):
        safe_group = self._safe_node_name(group_name)
        obj_merge = self._ensure_child_sop_node(
            rescale_object,
            "object_merge",
            "om_{}".format(safe_group),
            None,
            self._abc_export_layout_position(index, total_count, 0)
        )
        if obj_merge is None:
            return None
        self._set_node_parm_if_exists(obj_merge, "objpath1", source_node.path())
        # Keep object_merge xformtype at Houdini's default in this staging layer.
        null_node = self._ensure_child_sop_node(
            rescale_object,
            "null",
            "rescale_{}".format(safe_group),
            obj_merge,
            self._abc_export_layout_position(index, total_count, 1)
        )
        return null_node

    def _ensure_hair_abc_out_reader_and_rop(
            self, abc_out_object, group_name, rescale_null, output_dir,
            frame_options, index, total_count):
        result = {"object_merge": "", "null": "", "rop_alembic": "", "filename": ""}
        if rescale_null is None:
            return result
        safe_group = self._safe_node_name(group_name)
        obj_merge = self._ensure_child_sop_node(
            abc_out_object,
            "object_merge",
            "om_{}".format(safe_group),
            None,
            self._abc_export_layout_position(index, total_count, 0)
        )
        if obj_merge is None:
            return result
        self._set_node_parm_if_exists(obj_merge, "objpath1", rescale_null.path())
        self._set_menu_parm_if_valid(obj_merge, "xformtype", "object")
        out_null = self._ensure_child_sop_node(
            abc_out_object,
            "null",
            "abc_{}".format(safe_group),
            obj_merge,
            self._abc_export_layout_position(index, total_count, 1)
        )
        rop = self._ensure_child_sop_node(
            abc_out_object,
            "rop_alembic",
            "rop_alembic_{}".format(safe_group),
            out_null,
            self._abc_export_layout_position(index, total_count, 2)
        )
        filename = self._hair_abc_filename(output_dir, group_name)
        if rop is not None:
            self._set_node_parm_if_exists(rop, "filename", filename)
            self._set_node_parm_if_exists(rop, "mkpath", 1)
            self._set_menu_parm_if_valid(rop, "trange", "normal")
            self._set_node_frame_range(rop, ("f1", "f2", "f3"), frame_options)
            result["rop_alembic"] = rop.path()
        result["object_merge"] = obj_merge.path()
        result["null"] = out_null.path() if out_null is not None else ""
        result["filename"] = filename
        return result

    def _hair_abc_filename(self, output_dir, group_name):
        safe_group = self._safe_node_name(group_name)
        base_dir = (output_dir or "$HIP/hair_abc").rstrip("/\\")
        return "{}/{}.abc".format(base_dir, safe_group)

    def _hair_export_layout_position(self, reference_node, index, total_count, row):
        try:
            center = (total_count - 1) / 2.0 if total_count else 0.0
            return reference_node.position() + hou.Vector2((index - center) * 3.0, -1.4 * (row + 1))
        except Exception:
            return hou.Vector2(index * 3.0, -1.4 * (row + 1))

    def _abc_export_layout_position(self, index, total_count, row):
        try:
            center = (total_count - 1) / 2.0 if total_count else 0.0
            return hou.Vector2((index - center) * 3.0, -1.4 * row)
        except Exception:
            return hou.Vector2(index * 3.0, -1.4 * row)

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
        vlp_trans = self.get_node(part_data.get("vlp_trans", ""))
        cloth_cache = self.get_node(part_data.get("cloth_cache", ""))
        time_blend = self.get_node(part_data.get("time_blend", ""))
        vellumcloth = self.get_node(part_data.get("vellumcloth", ""))
        attach = self.get_node(part_data.get("vellumconstraint_attach", ""))
        pin = self.get_node(part_data.get("vellumconstraint_pin", ""))
        vellumpack = self.get_node(part_data.get("vellumpack", ""))

        self._set_node_parm_if_exists(primitive_group, "groupname", primitive_group_name)
        self._set_node_parm_if_exists(primitive_group, "basegroup", "")
        self._set_menu_parm_if_valid(primitive_group, "grouptype", "primitive")
        self._set_node_parm_if_exists(constraint_group, "groupname", constraint_group_name)
        self._set_menu_parm_if_valid(constraint_group, "grouptype", "point")
        self._set_node_parm_if_exists(wrangle, "group", constraint_group_name)
        self._configure_collision_disable_wrangle(part_name, wrangle)
        self._set_node_parm_if_exists(paint, "attribname1", glue_attribute_name)

        self._set_node_parm_if_exists(
            vlp_trans,
            "mult",
            self.get_global_vlp_trans_mult()
        )

        self._configure_part_cloth_cache(part_name, cloth_cache)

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

        self._set_menu_parm_if_valid(pin, "constrainttype", "pin" )
        self._set_node_parm_if_exists(pin, "group", primitive_group_name)
        self._set_menu_parm_if_valid(pin, "grouptype", "prims")
        self._set_node_parm_if_exists(
            pin,
            "matchanimation",
            0 if attach_enabled else 1
        )
        self._set_menu_parm_if_valid(pin, "pintype", "soft")
        self._set_menu_parm_if_valid(pin, "pinrotation", "none")
        self._set_menu_parm_if_valid(pin, "stretchstiffnessscalemode", "attrib")
        self._set_node_parm_if_exists(pin, "stretchstiffnessattrib", glue_attribute_name)
        self._apply_flow_node_enabled(part_name, "vellumconstraint_pin", pin)
        self._set_node_parm_if_exists(vellumpack, "doname", 1)

    def _configure_collision_disable_wrangle(self, part_name, wrangle):
        snippet = (
            'int discol_external = chi("discol_external");\n'
            'int discol_self = chi("discol_self");\n'
            'i@disableexternal = discol_external;\n'
            'i@disableself = discol_self;'
        )
        self._ensure_toggle_parm(wrangle, "discol_external", "Disable External")
        self._ensure_toggle_parm(wrangle, "discol_self", "Disable Self")
        self._set_node_parm_if_exists(wrangle, "snippet", snippet)
        flow = (
            self.node_config
            .setdefault("parts", {})
            .setdefault(part_name, {})
            .setdefault("flow", {})
            .setdefault("attribute_wrangle", {})
        )
        self._set_node_parm_if_exists(
            wrangle,
            "discol_external",
            int(bool(flow.get("discol_external", 0)))
        )
        self._set_node_parm_if_exists(
            wrangle,
            "discol_self",
            int(bool(flow.get("discol_self", 0)))
        )

    def _connect_part_vellum_second_inputs(self, part_name):
        part_data = self.node_config.setdefault("parts", {}).setdefault(part_name, {})
        vlp_trans = self.get_node(part_data.get("vlp_trans", ""))
        vellumcloth = self.get_node(part_data.get("vellumcloth", ""))
        attach = self.get_node(part_data.get("vellumconstraint_attach", ""))
        pin = self.get_node(part_data.get("vellumconstraint_pin", ""))
        vellumpack = self.get_node(part_data.get("vellumpack", ""))
        centriod = self.get_vlp_centriod_out_node()
        if vlp_trans is not None and centriod is not None:
            try:
                vlp_trans.setInput(1, centriod)
            except Exception:
                pass
        self._connect_second_input_from_output(attach, vellumcloth, 1)
        self._connect_second_input_from_output(pin, attach, 1)
        self._connect_second_input_from_output(vellumpack, pin, 1)

    def get_vlp_centriod_out_path(self):
        path = (
            self.node_config.get("centriod_out", "")
            or self.node_config.get("centroid_out", "")
        )
        if path:
            return path
        role_name = self.current_scene_role_name(default=self.DEFAULT_SCENE_ROLE_NAME)
        return "/obj/{}_cloth/centriod_out".format(role_name)

    def get_vlp_centriod_out_node(self):
        return self.get_node(self.get_vlp_centriod_out_path())

    def get_collision_vlp_trans_path(self):
        path = self.node_config.get("collision_vlp_trans", "")
        if path:
            return path
        role_name = self.current_scene_role_name(default=self.DEFAULT_SCENE_ROLE_NAME)
        return "/obj/{}_cloth/vlp_trans4".format(role_name)

    def get_collision_filecache_path(self):
        path = self.node_config.get("collision_filecache", "")
        if path:
            return path
        role_name = self.current_scene_role_name(default=self.DEFAULT_SCENE_ROLE_NAME)
        return "/obj/{}_cloth/filecache_outcol".format(role_name)

    def get_collision_out_path(self):
        path = self.node_config.get("collision_out", "")
        if path:
            return path
        role_name = self.current_scene_role_name(default=self.DEFAULT_SCENE_ROLE_NAME)
        return "/obj/{}_cloth/col_out".format(role_name)

    def get_collision_vlp_trans_node(self):
        return self.get_node(self.get_collision_vlp_trans_path())

    def get_collision_filecache_node(self):
        node = self.get_node(self.get_collision_filecache_path())
        if node is not None and self._node_type_matches(node, "filecache"):
            return node
        return None

    def get_collision_out_node(self):
        return self.get_node(self.get_collision_out_path())

    def ensure_collision_flow_nodes(self, create_missing=True):
        """Ensure fixed collision transform/cache/output nodes are configured."""
        result = {
            "created": False,
            "vlp_trans": "",
            "filecache": "",
            "out": "",
            "source": self.get_abc_group_display_node_path("collision"),
        }
        if hou is None:
            return result
        vlp_trans = self.get_collision_vlp_trans_node()
        filecache = self.get_collision_filecache_node()
        out_node = self.get_collision_out_node()
        if create_missing:
            if vlp_trans is None:
                vlp_trans = self._ensure_node_at_path(
                    self.get_collision_vlp_trans_path(),
                    self.ROLE_TEMPLATE_NODE_TYPES.get(
                        "collision_vlp_trans", ("vlp_trans",)
                    )
                )
                result["created"] = result["created"] or vlp_trans is not None
            if filecache is None:
                filecache = self._ensure_node_at_path(
                    self.get_collision_filecache_path(),
                    self.ROLE_TEMPLATE_NODE_TYPES.get(
                        "collision_filecache", ("filecache",)
                    )
                )
                if filecache is not None and not self._node_type_matches(filecache, "filecache"):
                    filecache = None
                result["created"] = result["created"] or filecache is not None
            if out_node is None:
                out_node = self._ensure_node_at_path(
                    self.get_collision_out_path(),
                    self.ROLE_TEMPLATE_NODE_TYPES.get("collision_out", ("null",))
                )
                result["created"] = result["created"] or out_node is not None

        self.node_config["collision_vlp_trans"] = (
            vlp_trans.path() if vlp_trans is not None else self.get_collision_vlp_trans_path()
        )
        self.node_config["collision_filecache"] = (
            filecache.path() if filecache is not None else self.get_collision_filecache_path()
        )
        self.node_config["collision_out"] = (
            out_node.path() if out_node is not None else self.get_collision_out_path()
        )

        source = self.get_node(result["source"])
        if vlp_trans is not None:
            self._set_node_parm_if_exists(
                vlp_trans,
                "mult",
                self.get_global_vlp_trans_mult()
            )
            centriod = self.get_vlp_centriod_out_node()
            if centriod is not None and centriod.parent() == vlp_trans.parent():
                try:
                    vlp_trans.setInput(1, centriod)
                except Exception:
                    pass
            if (
                    source is not None
                    and source.parent() == vlp_trans.parent()
                    and (not vlp_trans.inputs() or vlp_trans.input(0) is None)):
                try:
                    vlp_trans.setInput(0, source)
                except Exception:
                    pass
            result["vlp_trans"] = vlp_trans.path()
        if filecache is not None:
            if vlp_trans is not None and vlp_trans.parent() == filecache.parent():
                try:
                    filecache.setInput(0, vlp_trans)
                except Exception:
                    pass
            self._configure_collision_filecache(filecache)
            result["filecache"] = filecache.path()
        if out_node is not None:
            if filecache is not None and filecache.parent() == out_node.parent():
                try:
                    out_node.setInput(0, filecache)
                except Exception:
                    pass
            result["out"] = out_node.path()
        return result

    def _configure_collision_filecache(self, node):
        if node is None:
            return False
        self._ensure_role_info_for_file_paths()
        self._set_menu_parm_if_valid(node, "filemethod", "explicit")
        self._set_menu_parm_if_valid(node, "trange", "normal")
        self._set_scene_frame_range(node, ("f1", "f2", "f3"))
        self._set_node_parm_if_exists(node, "loadfromdisk", 1)
        self._set_node_parm_if_exists(
            node,
            "file",
            "$HIP/cloth_cache/{}outcol.$F4.bgeo.sc".format(
                self._role_file_prefix_expression()
            )
        )
        self._set_node_parm_if_exists(
            node,
            "basename",
            "{}outcol.$F4".format(self._role_file_prefix_expression())
        )
        return True

    def _configure_solver_input_filecache(self, node, active_part=None):
        if node is None:
            return False
        self._ensure_role_info_for_file_paths()
        self._set_menu_parm_if_valid(node, "filemethod", "explicit")
        self._set_menu_parm_if_valid(node, "trange", "normal")
        self._set_scene_frame_range(node, ("f1", "f2", "f3"))
        self._set_node_parm_if_exists(node, "loadfromdisk", 1)
        cache_key = self.solver_input_cache_key(active_part)
        self._set_node_parm_if_exists(
            node,
            "file",
            "$HIP/cloth_cache/{}vellumin_{}.$F4.bgeo.sc".format(
                self._role_file_prefix_expression(),
                cache_key
            )
        )
        self._set_node_parm_if_exists(
            node,
            "basename",
            "{}vellumin_{}.$F4".format(
                self._role_file_prefix_expression(),
                cache_key
            )
        )
        return True

    def _configure_part_cloth_cache(self, part_name, node):
        if node is None:
            return False
        self._ensure_role_info_for_file_paths()
        self._set_menu_parm_if_valid(node, "filemethod", "explicit")
        self._set_menu_parm_if_valid(node, "trange", "normal")
        self._set_scene_frame_range(node, ("f1", "f2", "f3"))
        self._set_node_parm_if_exists(node, "loadfromdisk", 1)
        safe_part = self._safe_node_name(part_name)
        self._set_node_parm_if_exists(
            node,
            "file",
            "$HIP/cloth_cache/{}{}_clothout.$F4.bgeo.sc".format(
                self._role_file_prefix_expression(),
                safe_part
            )
        )
        self._set_node_parm_if_exists(
            node,
            "basename",
            "{}{}_clothout.$F4".format(
                self._role_file_prefix_expression(),
                safe_part
            )
        )
        return True

    def get_part_cloth_cache_node(self, part_name):
        node_path = (
            self.node_config
            .get("parts", {})
            .get(part_name, {})
            .get("cloth_cache", "")
        )
        node = self.get_node(node_path)
        if node is not None and self._node_type_matches(node, "filecache"):
            return node
        return None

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

    def _ensure_string_parm(self, node, parm_name, label=None):
        if node is None or hou is None:
            return None
        parm = node.parm(parm_name)
        if parm is not None:
            return parm
        try:
            template = hou.StringParmTemplate(
                parm_name,
                label or parm_name,
                1
            )
            node.addSpareParmTuple(template)
        except Exception:
            return node.parm(parm_name)
        return node.parm(parm_name)

    def _ensure_toggle_parm(self, node, parm_name, label=None):
        if node is None or hou is None:
            return None
        parm = node.parm(parm_name)
        if parm is not None:
            return parm
        try:
            template = hou.ToggleParmTemplate(
                parm_name,
                label or parm_name,
                default_value=False
            )
            node.addSpareParmTuple(template)
        except Exception:
            return node.parm(parm_name)
        return node.parm(parm_name)

    def _ensure_float_ramp_parm(self, node, parm_name, label=None):
        if node is None or hou is None:
            return None
        parm_tuple = node.parmTuple(parm_name)
        created = False
        if parm_tuple is None:
            try:
                template = hou.RampParmTemplate(
                    parm_name,
                    label or parm_name,
                    hou.rampParmType.Float,
                    2,
                    hou.rampBasis.Linear
                )
                node.addSpareParmTuple(template)
                created = True
            except Exception:
                parm_tuple = node.parmTuple(parm_name)
        parm_tuple = node.parmTuple(parm_name)
        if parm_tuple is not None and created:
            try:
                ramp = hou.Ramp(
                    (hou.rampBasis.Linear, hou.rampBasis.Linear),
                    (0.0, 1.0),
                    (1.0, 0.0)
                )
                parm_tuple.set((ramp,))
            except Exception:
                pass
        return parm_tuple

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
        values = value if isinstance(value, (list, tuple)) else (value,)
        try:
            menu_items = parm.menuItems()
            for item in values:
                if item in menu_items:
                    parm.set(item)
                    return True
        except Exception:
            pass
        value = values[0] if values else value
        try:
            parm.set(value)
            return True
        except Exception:
            return False

    def _set_vellum_stiffness_exp(self, node, parm_name, value):
        parm = node.parm(parm_name) if node is not None else None
        if parm is None:
            return False
        exponent = value
        try:
            numeric = float(value)
            if numeric > 0:
                import math
                exponent = int(round(math.log10(numeric)))
        except Exception:
            pass
        return self._set_menu_parm_if_valid(node, parm_name, str(exponent))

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
            node_flow["enabled"] = self._default_flow_node_enabled(key)
        return bool(node_flow.get("enabled", True))

    def _default_flow_node_enabled(self, key):
        if key == "vellumconstraint_attach":
            return False
        return True

    def set_part_flow_node_enabled(self, part_name, key, enabled):
        part_data = self.node_config.setdefault("parts", {}).setdefault(part_name, {})
        flow = part_data.setdefault("flow", {})
        flow.setdefault(key, {})["enabled"] = bool(enabled)
        node = self.get_node(part_data.get(key, ""))
        if node is not None:
            self._apply_flow_node_enabled(part_name, key, node)
        self._configure_part_flow_parameters(part_name)
        return node is not None

    def set_all_part_flow_node_enabled(self, key, enabled):
        result = {}
        for part_name in sorted(self.node_config.get("parts", {}) or {}):
            result[part_name] = self.set_part_flow_node_enabled(
                part_name, key, enabled
            )
        return result

    def set_part_wrangle_collision_disable(self, part_name, parm_name, enabled):
        if parm_name not in ("discol_external", "discol_self"):
            return False
        part_data = self.node_config.setdefault("parts", {}).setdefault(part_name, {})
        flow = part_data.setdefault("flow", {}).setdefault("attribute_wrangle", {})
        flow[parm_name] = int(bool(enabled))
        node = self.get_node(part_data.get("attribute_wrangle", ""))
        if node is not None:
            self._configure_collision_disable_wrangle(part_name, node)
            return True
        return False

    def set_all_part_wrangle_collision_disable(self, parm_name, enabled):
        result = {}
        for part_name in sorted(self.node_config.get("parts", {}) or {}):
            result[part_name] = self.set_part_wrangle_collision_disable(
                part_name,
                parm_name,
                enabled
            )
        return result

    def get_part_flow_vlp_mult(self, part_name):
        return self.get_global_vlp_trans_mult()

    def get_global_vlp_trans_mult(self):
        value = (
            self.node_config
            .setdefault("flow", {})
            .setdefault("vlp_trans", {})
            .get("mult", 0.1)
        )
        try:
            return float(value)
        except Exception:
            return 0.1

    def set_global_vlp_trans_mult(self, value):
        try:
            value = float(value)
        except Exception:
            value = 0.1
        self.node_config.setdefault("flow", {}).setdefault("vlp_trans", {})["mult"] = value
        for part_name, part_data in self.node_config.get("parts", {}).items():
            part_data.setdefault("flow", {}).setdefault("vlp_trans", {})["mult"] = value
            node = self.get_node(part_data.get("vlp_trans", ""))
            if node is not None:
                self._set_node_parm_if_exists(node, "mult", value)
        collision_vlp = self.get_collision_vlp_trans_node()
        if collision_vlp is not None:
            self._set_node_parm_if_exists(collision_vlp, "mult", value)
        return value

    def _legacy_part_flow_vlp_mult(self, part_name):
        part_data = self.node_config.setdefault("parts", {}).setdefault(part_name, {})
        node = self.get_node(part_data.get("vlp_trans", ""))
        value = self.get_node_parm(node.path(), "mult", None) if node is not None else None
        if value is None:
            value = part_data.setdefault("flow", {}).setdefault("vlp_trans", {}).get("mult", 0.1)
        try:
            return float(value)
        except Exception:
            return 0.1

    def set_part_flow_vlp_mult(self, part_name, value):
        self.set_global_vlp_trans_mult(value)
        return True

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
            ("cloth_cache", "clothout"),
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

    def _safe_optional_name(self, name):
        text = str(name or "").strip()
        if not text:
            return ""
        return self._safe_node_name(text)

    def _part_node_name(self, node_type, part_name):
        if node_type == "clothout":
            return "{}_clothout".format(self._safe_node_name(part_name))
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
            "cloth_cache",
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

    def sync_existing_part_nodes_from_scene(self, allowed_parts=None, import_unknown=True):
        """Populate node_config part paths from existing standard-named Houdini nodes."""
        if hou is None:
            return {}
        # Scene restore must never create a configured root just because a
        # template path does not exist in this HIP.  Creation remains owned by
        # explicit Build actions.
        existing_parts = self.node_config.setdefault("parts", {})
        allowed_set = None
        if allowed_parts is not None:
            allowed_set = set(
                str(part_name)
                for part_name in allowed_parts
                if str(part_name).strip()
            )
        root = self.get_node(self.get_cloth_parts_root_path())
        parent = root.parent() if root is not None else self._part_network_parent()
        if parent is None:
            if allowed_set is not None and not import_unknown:
                parts = {
                    part_name: dict(existing_parts.get(part_name, {}))
                    for part_name in sorted(allowed_set)
                }
                self.node_config["parts"] = parts
                return parts
            return {}
        if allowed_set is not None and not import_unknown:
            parts = {
                part_name: dict(existing_parts.get(part_name, {}))
                for part_name in sorted(allowed_set)
            }
            self.node_config["parts"] = parts
            discovered = set(allowed_set)
        else:
            parts = existing_parts
            discovered = set(parts.keys())
        try:
            for node in parent.children():
                name = node.name()
                if name.startswith("blast_") and len(name) > len("blast_"):
                    part_name = name[len("blast_"):]
                    if allowed_set is None or import_unknown or part_name in allowed_set:
                        discovered.add(part_name)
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
            self._sync_part_flow_state_from_nodes(part_name, part_data)
        return parts

    def _sync_part_flow_state_from_nodes(self, part_name, part_data):
        """Import editable node-flow state from existing Houdini nodes.

        Scene restore should treat artist-edited node state as authoritative.
        The tool will still normalize fixed wiring and fixed parameters during
        Build/Update, but UI-facing switches and scalar controls are read back
        here so opening the panel does not silently fall back to defaults.
        """
        flow = part_data.setdefault("flow", {})
        for key in (
                "cloth_cache",
                "vellumconstraint_attach",
                "vellumconstraint_pin"):
            node = self.get_node(part_data.get(key, ""))
            if node is None:
                continue
            try:
                enabled = not node.isBypassed()
            except Exception:
                continue
            flow.setdefault(key, {})["enabled"] = bool(enabled)

        wrangle = self.get_node(part_data.get("attribute_wrangle", ""))
        if wrangle is not None:
            wrangle_flow = flow.setdefault("attribute_wrangle", {})
            for parm_name in ("discol_external", "discol_self"):
                parm = wrangle.parm(parm_name)
                if parm is None:
                    continue
                try:
                    wrangle_flow[parm_name] = int(bool(parm.eval()))
                except Exception:
                    pass

        vlp_trans = self.get_node(part_data.get("vlp_trans", ""))
        if vlp_trans is not None:
            parm = vlp_trans.parm("mult")
            if parm is not None:
                try:
                    value = float(parm.eval())
                    flow.setdefault("vlp_trans", {})["mult"] = value
                    self.node_config.setdefault("flow", {}).setdefault(
                        "vlp_trans", {}
                    )["mult"] = value
                except Exception:
                    pass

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
        self._layout_warp_pair_nodes(
            part_name,
            index,
            output_input,
            dynamic_input,
            target_blast,
            dynamic_blast,
            warp,
        )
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

    def _layout_warp_pair_nodes(
            self, part_name, pair_index, output_input, dynamic_input,
            output_blast, dynamic_blast, warp):
        if hou is None:
            return
        try:
            part_names = sorted(self.node_config.get("parts", {}) or {})
            part_index = part_names.index(part_name) if part_name in part_names else len(part_names)
            part_center = (len(part_names) - 1) / 2.0 if part_names else 0.0
            pair_spacing = 3.2
            part_spacing = 5.2
            x_offset = (part_index - part_center) * part_spacing + pair_index * pair_spacing
            reference = output_input or dynamic_input or output_blast
            base = reference.position()
            output_blast.setPosition(base + hou.Vector2(x_offset, -1.4))
            dynamic_blast.setPosition(base + hou.Vector2(x_offset, -3.0))
            warp.setPosition(base + hou.Vector2(x_offset, -4.6))
        except Exception:
            return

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

    def sync_part_cloth_cache_top_nodes(
        self, active_part=None, top_network=None, wedge=None, downstream_fetch=None
    ):
        """Ensure pre-solver File Cache ROP Fetch TOPs and wire the main chain.

        All configured part File Cache SOPs get a matching TOP ROP Fetch node.
        Parts selected by ``merge_solver_input`` are enabled.  Other parts stay
        connected to the main chain but are bypassed, so the TOP layout remains
        complete without cooking unused part caches.
        """
        result = {
            "top_network": "",
            "collision_cache_fetch": "",
            "collision_filecache": "",
            "collision_filecache_rop": "",
            "solver_input_cache_fetch": "",
            "solver_input_filecache": "",
            "solver_input_filecache_rop": "",
            "part_cache_fetches": {},
            "enabled_part_cache_fetches": [],
            "disabled_part_cache_fetches": [],
            "part_cloth_caches": {},
            "part_cloth_cache_rops": {},
            "enabled_parts": [],
            "disabled_parts": [],
            "active_fetch": "",
            "active_part_cloth_cache": "",
            "active_part_cloth_cache_rop": "",
        }
        if hou is None:
            return result
        if top_network is None:
            top_path = self.node_config.get("top_network", "")
            top_network = self.get_node(top_path)
        if top_network is None:
            raise RuntimeError(
                "Configured TOP Network does not exist: {}".format(
                    self.node_config.get("top_network", "")
                )
            )
        result["top_network"] = top_network.path()

        part_entries = {}
        for part_name in sorted(self.node_config.get("parts", {}) or {}):
            part_cloth_cache = self.get_part_cloth_cache_node(part_name)
            if part_cloth_cache is None:
                continue
            self._configure_part_cloth_cache(part_name, part_cloth_cache)
            part_cache_rop = part_cloth_cache.node("render")
            if part_cache_rop is None or part_cache_rop.type().name() != "rop_geometry":
                raise RuntimeError(
                    "Part File Cache internal render ROP is unavailable: {}".format(
                        part_cloth_cache.path()
                    )
                )
            fetch_name = self._part_cloth_cache_fetch_name(part_name)
            fetch = top_network.node(fetch_name)
            created = False
            if fetch is None:
                fetch = top_network.createNode("ropfetch", fetch_name)
                created = True
            elif fetch.type().name() != "ropfetch":
                raise RuntimeError(
                    "{} exists but is not a ROP Fetch TOP".format(fetch_name)
                )
            self._configure_ropfetch_for_rop(fetch, part_cache_rop)
            part_entries[part_name] = {
                "fetch": fetch,
                "cache": part_cloth_cache,
                "rop": part_cache_rop,
                "created": created,
            }
            result["part_cache_fetches"][part_name] = fetch.path()
            result["part_cloth_caches"][part_name] = part_cloth_cache.path()
            result["part_cloth_cache_rops"][part_name] = part_cache_rop.path()
            if part_name == active_part:
                result["active_fetch"] = fetch.path()
                result["active_part_cloth_cache"] = part_cloth_cache.path()
                result["active_part_cloth_cache_rop"] = part_cache_rop.path()
            if created:
                try:
                    fetch.setPosition(hou.Vector2(2.4, -1.5 * max(1, len(part_entries))))
                except Exception:
                    pass

        enabled_parts = [
            part_name for part_name in self.solver_input_part_names(active_part)
            if part_name in part_entries
        ]
        result["enabled_parts"] = list(enabled_parts)
        disabled_parts = [
            part_name for part_name in sorted(part_entries)
            if part_name not in set(enabled_parts)
        ]
        result["disabled_parts"] = list(disabled_parts)
        previous = wedge
        collision_result = self.sync_collision_cache_top_node(
            top_network=top_network,
            upstream=previous
        )
        if collision_result.get("fetch"):
            previous = self.get_node(collision_result.get("fetch", "")) or previous
            result["collision_cache_fetch"] = collision_result.get("fetch", "")
            result["collision_filecache"] = collision_result.get("filecache", "")
            result["collision_filecache_rop"] = collision_result.get("rop", "")
        enabled_set = set(enabled_parts)
        for part_name in list(enabled_parts) + disabled_parts:
            entry = part_entries[part_name]
            fetch = entry["fetch"]
            is_enabled = part_name in enabled_set
            # Disabled part caches stay in the TOP chain but are bypassed.
            # This preserves a complete, predictable graph while letting
            # merge_solver_input decide which parts actually cook.
            self._set_top_node_bypassed(fetch, not is_enabled)
            if entry.get("created"):
                self._set_top_node_input(fetch, previous)
            else:
                self._set_top_node_input_if_empty(fetch, previous)
            previous = fetch
            if is_enabled:
                result["enabled_part_cache_fetches"].append(fetch.path())
            else:
                result["disabled_part_cache_fetches"].append(fetch.path())

        input_cache_result = self.sync_solver_input_cache_top_node(
            top_network=top_network,
            upstream=previous,
            active_part=active_part
        )
        if input_cache_result.get("fetch"):
            previous = self.get_node(input_cache_result.get("fetch", "")) or previous
            result["solver_input_cache_fetch"] = input_cache_result.get("fetch", "")
            result["solver_input_filecache"] = input_cache_result.get("filecache", "")
            result["solver_input_filecache_rop"] = input_cache_result.get("rop", "")

        if downstream_fetch is not None:
            self._set_top_node_input_if_empty(
                downstream_fetch,
                previous if previous is not None else wedge
            )
        return result

    def sync_solver_input_cache_top_node(
            self, top_network=None, upstream=None, active_part=None):
        """Ensure the TOP ropfetch that cooks filecache_vellumin."""
        result = {"fetch": "", "filecache": "", "rop": ""}
        if hou is None:
            return result
        if top_network is None:
            top_network = self.get_node(self.node_config.get("top_network", ""))
        if top_network is None:
            return result
        filecache = self.get_node(
            (self.node_config.get("solver_input", {}) or {}).get("input_cache", "")
        )
        if filecache is None:
            filecache = self.ensure_solver_input_cache_node(active_part=active_part)
        if filecache is None or not self._node_type_matches(filecache, "filecache"):
            return result
        self._configure_solver_input_filecache(filecache, active_part=active_part)
        render_rop = filecache.node("render")
        if render_rop is None or render_rop.type().name() != "rop_geometry":
            raise RuntimeError(
                "Solver Input File Cache internal render ROP is unavailable: {}".format(
                    filecache.path()
                )
            )
        fetch = top_network.node("cloth_tool_velluminfetch")
        created = False
        if fetch is None:
            fetch = top_network.createNode("ropfetch", "cloth_tool_velluminfetch")
            created = True
        elif fetch.type().name() != "ropfetch":
            raise RuntimeError("cloth_tool_velluminfetch exists but is not a ROP Fetch TOP")
        self._configure_ropfetch_for_rop(fetch, render_rop)
        self._set_top_node_bypassed(fetch, False)
        if created:
            self._set_top_node_input(fetch, upstream)
        else:
            self._set_top_node_input_if_empty(fetch, upstream)
        if created and upstream is not None:
            try:
                fetch.setPosition(upstream.position() + hou.Vector2(0, -1.5))
            except Exception:
                pass
        result["fetch"] = fetch.path()
        result["filecache"] = filecache.path()
        result["rop"] = render_rop.path()
        return result

    def sync_collision_cache_top_node(self, top_network=None, upstream=None):
        """Ensure the TOP ropfetch for the shared collision pre-cache."""
        result = {"fetch": "", "filecache": "", "rop": ""}
        if hou is None:
            return result
        if top_network is None:
            top_network = self.get_node(self.node_config.get("top_network", ""))
        if top_network is None:
            return result
        self.ensure_collision_flow_nodes(create_missing=False)
        filecache = self.get_collision_filecache_node()
        if filecache is None:
            return result
        self._configure_collision_filecache(filecache)
        render_rop = filecache.node("render")
        if render_rop is None or render_rop.type().name() != "rop_geometry":
            raise RuntimeError(
                "Collision File Cache internal render ROP is unavailable: {}".format(
                    filecache.path()
                )
            )
        fetch = top_network.node("cloth_tool_colfetch")
        created = False
        if fetch is None:
            fetch = top_network.createNode("ropfetch", "cloth_tool_colfetch")
            created = True
        elif fetch.type().name() != "ropfetch":
            raise RuntimeError("cloth_tool_colfetch exists but is not a ROP Fetch TOP")
        self._configure_ropfetch_for_rop(fetch, render_rop)
        self._set_top_node_bypassed(fetch, False)
        if created:
            self._set_top_node_input(fetch, upstream)
        else:
            self._set_top_node_input_if_empty(fetch, upstream)
        if created and upstream is not None:
            try:
                fetch.setPosition(upstream.position() + hou.Vector2(0, -1.5))
            except Exception:
                pass
        result["fetch"] = fetch.path()
        result["filecache"] = filecache.path()
        result["rop"] = render_rop.path()
        return result

    def _part_cloth_cache_fetch_name(self, part_name):
        return "cloth_tool_clothoutfetch_{}".format(
            self._safe_pdg_attribute_name(part_name)
        )

    def _configure_ropfetch_for_rop(
            self, fetch, rop_node, cache_mode=None, single_task=None,
            frame_options=None):
        if fetch is None or rop_node is None:
            return False
        roppath_parm = fetch.parm("roppath")
        if roppath_parm is not None:
            roppath_parm.set(rop_node.path())
        frame_generation_parm = fetch.parm("framegeneration")
        if frame_generation_parm is not None:
            frame_generation_parm.set(3)
        self._set_node_frame_range(fetch, ("range1", "range2", "range3"), frame_options)
        cook_type_parm = fetch.parm("pdg_cooktype")
        if cook_type_parm is not None:
            cook_type_parm.set(1)
        cache_mode_parm = fetch.parm("pdg_cachemode")
        if cache_mode_parm is not None and cache_mode:
            if cache_mode == "writefiles":
                cache_mode_parm.set(2)
            elif cache_mode == "readfiles":
                cache_mode_parm.set(1)
            else:
                try:
                    cache_mode_parm.set(cache_mode)
                except Exception:
                    pass
        single_task_parm = fetch.parm("singletask")
        if single_task_parm is not None and single_task is not None:
            single_task_parm.set(1 if single_task else 0)
        return True

    def _set_top_node_input(self, node, upstream, input_index=0):
        if node is None:
            return False
        try:
            node.setInput(input_index, upstream)
            return True
        except Exception:
            return False

    def _set_top_node_input_if_empty(self, node, upstream, input_index=0):
        if node is None:
            return False
        try:
            if node.input(input_index) is not None:
                return False
        except Exception:
            return False
        if upstream is None:
            return False
        return self._set_top_node_input(node, upstream, input_index)

    def _set_top_node_bypassed(self, node, bypassed):
        if node is None:
            return False
        try:
            node.bypass(bool(bypassed))
            return True
        except Exception:
            return False

    def ensure_version_top_nodes(self, part_name):
        """Create or locate the managed Wedge/File Cache/ROP Fetch chain.

        Existing TOP nodes are reused and only empty inputs are filled.  This
        protects hand-adjusted layouts and custom links while still allowing
        missing nodes to be generated for a fresh file.
        """
        top_path = self.node_config.get("top_network", "")
        top_network = self.get_node(top_path)
        if top_network is None:
            raise RuntimeError("Configured TOP Network does not exist: {}".format(top_path))

        wedge = top_network.node("cloth_tool_wedge")
        wedge_created = False
        if wedge is None:
            wedge = top_network.createNode("wedge", "cloth_tool_wedge")
            wedge_created = True
        elif wedge.type().name() != "wedge":
            raise RuntimeError("cloth_tool_wedge exists but is not a Wedge TOP")

        fetch = top_network.node("cloth_tool_ropfetch")
        fetch_created = False
        if fetch is None:
            fetch = top_network.createNode("ropfetch", "cloth_tool_ropfetch")
            fetch_created = True
        elif fetch.type().name() != "ropfetch":
            raise RuntimeError("cloth_tool_ropfetch exists but is not a ROP Fetch TOP")

        preview_fetch = top_network.node("cloth_tool_previewfetch")
        preview_fetch_created = False
        if preview_fetch is None:
            preview_fetch = top_network.createNode("ropfetch", "cloth_tool_previewfetch")
            preview_fetch_created = True
        elif preview_fetch.type().name() != "ropfetch":
            raise RuntimeError("cloth_tool_previewfetch exists but is not a ROP Fetch TOP")

        solver_path = self.node_config.get("solver_node", "")
        solver_node = self.get_node(solver_path)
        if solver_node is None:
            raise RuntimeError("Configured Solver node does not exist: {}".format(solver_path))
        sop_network = solver_node.parent()
        cache_key = self.version_cache_key(part_name)
        cache_name = self.version_file_cache_name(part_name)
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

        preview_rop = self._ensure_preview_rop(cache_key)

        part_cache_result = self.sync_part_cloth_cache_top_nodes(
            active_part=part_name,
            top_network=top_network,
            wedge=wedge,
            downstream_fetch=fetch
        )
        if wedge_created:
            wedge.setPosition(hou.Vector2(0, 0))
        if fetch_created:
            if part_cache_result.get("enabled_part_cache_fetches"):
                fetch.setPosition(hou.Vector2(0, -3.0))
            else:
                fetch.setPosition(hou.Vector2(0, -1.5))
        if preview_fetch_created:
            if part_cache_result.get("enabled_part_cache_fetches"):
                preview_fetch.setPosition(hou.Vector2(0, -4.5))
            else:
                preview_fetch.setPosition(hou.Vector2(0, -3.0))
        return (
            wedge,
            part_cache_result,
            fetch,
            preview_fetch,
            file_cache,
            render_rop,
            preview_rop,
            cache_key
        )

    def configure_version_top_nodes(
        self, part_name, base_params, multipliers, parm_map, versions=None,
        preview_options=None
    ):
        """Write generated version values into Wedge TOP and cache expressions."""
        preview_options = preview_options or {}
        (
            wedge,
            part_cache_result,
            fetch,
            preview_fetch,
            file_cache,
            render_rop,
            preview_rop,
            cache_key
        ) = (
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
            # HScript PDG expressions evaluate correctly during TOP cooking and
            # fall back to the base value during ordinary viewport evaluation.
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
        self._ensure_role_info_for_file_paths()
        self._set_pdg_hscript_file_path(
            file_cache.parm("file"),
            cache_key,
            version_attr_name
        )
        file_cache.parm("basename").set(
            "{}{}_{}.$F4".format(
                self._role_file_prefix_expression(),
                cache_key,
                version_attr_name
            )
        )
        self.node_config["version_cache"] = {
            "key": cache_key,
            "mode": self.get_solver_input_mode(),
            "active_part": part_name,
            "file_cache": file_cache.path(),
            "render_rop": render_rop.path(),
        }
        fetch.parm("roppath").set(render_rop.path())
        fetch.parm("framegeneration").set(3)
        self._set_scene_frame_range(fetch, ("range1", "range2", "range3"))
        cook_type_parm = fetch.parm("pdg_cooktype")
        if cook_type_parm is not None:
            cook_type_parm.set(1)
        preview_enabled = bool(preview_options.get("enabled", True))
        if preview_enabled:
            self._set_top_node_bypassed(preview_fetch, False)
            self._set_top_node_input_if_empty(preview_fetch, fetch)
            self._set_preview_rop_options(
                preview_rop,
                cache_key,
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
            self._set_top_node_bypassed(preview_fetch, True)
        return {
            "wedge": wedge.path(),
            "collision_cache_fetch": part_cache_result.get("collision_cache_fetch", ""),
            "collision_filecache": part_cache_result.get("collision_filecache", ""),
            "collision_filecache_rop": part_cache_result.get("collision_filecache_rop", ""),
            "solver_input_cache_fetch": part_cache_result.get("solver_input_cache_fetch", ""),
            "solver_input_filecache": part_cache_result.get("solver_input_filecache", ""),
            "solver_input_filecache_rop": part_cache_result.get("solver_input_filecache_rop", ""),
            "solver_cache_key": cache_key,
            "solver_input_mode": self.get_solver_input_mode(),
            "part_cache_fetch": part_cache_result.get("active_fetch", ""),
            "part_cache_fetches": dict(part_cache_result.get("part_cache_fetches", {})),
            "enabled_part_cache_fetches": list(part_cache_result.get("enabled_part_cache_fetches", [])),
            "disabled_part_cache_fetches": list(part_cache_result.get("disabled_part_cache_fetches", [])),
            "part_cloth_cache": part_cache_result.get("active_part_cloth_cache", ""),
            "part_cloth_cache_rop": part_cache_result.get("active_part_cloth_cache_rop", ""),
            "part_cloth_caches": dict(part_cache_result.get("part_cloth_caches", {})),
            "part_cloth_cache_rops": dict(part_cache_result.get("part_cloth_cache_rops", {})),
            "enabled_parts": list(part_cache_result.get("enabled_parts", [])),
            "disabled_parts": list(part_cache_result.get("disabled_parts", [])),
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
        configured = self.get_node(
            (self.node_config.get("version_cache", {}) or {}).get("file_cache", "")
        )
        if configured is not None and self._node_type_matches(configured, "filecache"):
            return configured
        if not part_name:
            part_name = self._active_generated_part_name()
        if not part_name:
            return None
        cache_name = self.version_file_cache_name(part_name)
        return solver_node.parent().node(cache_name)

    def version_cache_key(self, active_part=None):
        return self.solver_input_cache_key(active_part)

    def version_file_cache_name(self, active_part=None):
        return "cloth_tool_filecache_{}".format(
            self._safe_pdg_attribute_name(self.version_cache_key(active_part))
        )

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
        cache_key = (
            self.node_config.get("version_cache", {}) or {}
        ).get("key", "")
        if cache_key:
            return cache_key
        for prefix in ("cloth_tool_filecache_", "cloth_tool_"):
            for node in solver_node.parent().children():
                if (
                        node.name().startswith(prefix)
                        and self._node_type_matches(node, "filecache")):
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
            "$HIP/cloth_versions/{}{}_`if(haspdgattrib(\"{}\"), pdgattrib(\"{}\", 0), 1)`.$F4.bgeo.sc".format(
                self._role_file_prefix_expression(),
                part_name,
                version_attr_name,
                version_attr_name
            )
        )

    def _role_file_prefix_expression(self):
        info_path = self.node_config.get("role_info_node", "")
        node = self.get_node(info_path)
        parm = node.parm("role_name") if node is not None else None
        if parm is None:
            return ""
        return "`chs(\"{}/role_name\")`_".format(node.path())

    def _ensure_role_info_for_file_paths(self):
        if self.node_config.get("scene_role_name") or self.node_config.get("role_info_node"):
            self.sync_scene_role_info_node(
                self.node_config.get("scene_role_name", "")
                or self.infer_scene_role_name()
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
                "$HIP/cloth_previews/{}{}_`if(haspdgattrib(\"{}\"), pdgattrib(\"{}\", 0), 1)`.$F4.jpg".format(
                    self._role_file_prefix_expression(),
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
        self._set_node_frame_range(node, parm_names, None)

    def _normalized_frame_options(self, options=None):
        options = dict(options or {})
        def value(name, default):
            try:
                return int(options.get(name, default))
            except Exception:
                return default
        return {
            "frame_start": value("frame_start", 1),
            "frame_end": value("frame_end", 100),
            "frame_step": max(1, value("frame_step", 1)),
        }

    def _set_node_frame_range(self, node, parm_names, frame_options=None):
        if node is None:
            return
        if node.parm("trange") is not None:
            try:
                node.parm("trange").set(1)
            except hou.PermissionError:
                pass
        if frame_options:
            frame_options = self._normalized_frame_options(frame_options)
            values = (
                frame_options["frame_start"],
                frame_options["frame_end"],
                frame_options["frame_step"],
            )
            for parm_name, value in zip(parm_names, values):
                parm = node.parm(parm_name)
                if parm is not None:
                    try:
                        parm.deleteAllKeyframes()
                        parm.set(value)
                    except hou.PermissionError:
                        pass
            return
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
