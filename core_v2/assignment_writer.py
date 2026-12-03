# -*- coding: utf-8 -*-
"""Explicit writers for v2 ABC assignment marker nodes.

These functions are deliberately small and only update existing configured
nodes.  They do not create nodes, rename nodes, save JSON, or repair networks.
"""
try:
    import hou
except Exception:  # pragma: no cover - exercised outside Houdini.
    hou = None

try:
    from core import abc_parser
except Exception:  # pragma: no cover - import layout guard for Houdini shelves.
    abc_parser = None


DEFAULT_OBJECT_PATH_PARM = "objectPath"


def group_node_path(node_config, group_name):
    """Return configured marker/alembic node path for an assignment group."""
    cfg = node_config or {}
    group_data = (cfg.get("abc_groups", {}) or {}).get(group_name, {}) or {}
    return group_data.get("alembic", "") or group_data.get("marker", "")


def group_object_path_parm(node_config, group_name):
    cfg = node_config or {}
    group_data = (cfg.get("abc_groups", {}) or {}).get(group_name, {}) or {}
    return group_data.get("object_path_parm", DEFAULT_OBJECT_PATH_PARM)


def set_group_object_paths(node_config, group_name, object_paths):
    """Write object paths to an existing group marker node.

    Returns a result dict instead of raising so UI actions can report cleanly.
    """
    if hou is None:
        return _result(False, group_name, "", "", "Houdini is unavailable.")
    node_path = group_node_path(node_config, group_name)
    parm_name = group_object_path_parm(node_config, group_name)
    if not node_path:
        return _result(False, group_name, "", parm_name, "No configured node path for group: {}".format(group_name))
    node = hou.node(node_path)
    if node is None:
        return _result(False, group_name, node_path, parm_name, "Configured node does not exist: {}".format(node_path))
    parm = node.parm(parm_name)
    if parm is None:
        return _result(False, group_name, node_path, parm_name, "Parm not found: {}.{}".format(node_path, parm_name))
    expression = object_paths_to_object_path_expression(object_paths)
    try:
        parm.set(expression)
    except Exception as error:
        return _result(False, group_name, node_path, parm_name, str(error))
    return _result(True, group_name, node_path, parm_name, "", expression)


def sync_assignment_groups(node_config, assignment_state, include_finalmesh=True):
    """Update all configured ABC group marker nodes from state."""
    groups = {
        "collision": assignment_state.collision_objects,
        "cloth": assignment_state.cloth_objects,
        "output": assignment_state.output_objects,
    }
    if include_finalmesh:
        groups["finalmesh"] = assignment_state.finalmesh_objects
    results = {}
    for group_name, values in groups.items():
        results[group_name] = set_group_object_paths(node_config, group_name, values)
    return results


def sync_finalmesh_diff_groups(node_config, assignment_state, finalmesh_only_objects):
    """Update finalmesh and finalmesh_only marker nodes from current state."""
    return {
        "finalmesh": set_group_object_paths(
            node_config,
            "finalmesh",
            assignment_state.finalmesh_objects,
        ),
        "finalmesh_only": set_group_object_paths(
            node_config,
            "finalmesh_only",
            finalmesh_only_objects,
        ),
    }


def set_blast_group_paths(node_path, object_paths, parm_name="group"):
    """Write object paths to an existing Blast-style group parameter."""
    if hou is None:
        return _result(False, "blast", "", parm_name, "Houdini is unavailable.")
    if not node_path:
        return _result(False, "blast", "", parm_name, "No configured blast node path.")
    node = hou.node(node_path)
    if node is None:
        return _result(False, "blast", node_path, parm_name, "Configured blast node does not exist: {}".format(node_path))
    parm = node.parm(parm_name)
    if parm is None:
        return _result(False, "blast", node_path, parm_name, "Parm not found: {}.{}".format(node_path, parm_name))
    expression = object_paths_to_blast_group_expression(object_paths)
    try:
        parm.set(expression)
    except Exception as error:
        return _result(False, "blast", node_path, parm_name, str(error))
    return _result(True, "blast", node_path, parm_name, "", expression)


def object_paths_to_object_path_expression(object_paths):
    if abc_parser is not None:
        return abc_parser.object_paths_to_object_path_expression(object_paths)
    return " ".join([str(path) for path in object_paths or [] if path])


def object_paths_to_blast_group_expression(object_paths):
    if abc_parser is not None:
        return abc_parser.object_paths_to_group_expression(object_paths)
    return " ".join([
        str(path).rstrip("/").rsplit("/", 1)[-1]
        for path in object_paths or []
        if path
    ])


def _result(ok, group_name, node_path, parm_name, error="", expression=""):
    return {
        "ok": bool(ok),
        "group": group_name,
        "node": node_path,
        "parm": parm_name,
        "expression": expression,
        "error": error,
    }
