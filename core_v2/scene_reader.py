# -*- coding: utf-8 -*-
"""Read-only scene inspection helpers for the v2 tool.

No function in this module should create nodes, set parameters, save JSON, or
write HIP state.  It is safe to call when the panel opens or refreshes.
"""

try:
    import hou
except Exception:  # pragma: no cover - exercised outside Houdini.
    hou = None


def node_exists(node_path):
    if hou is None or not node_path:
        return False
    return hou.node(node_path) is not None


def read_node_parm(node_path, parm_name, default=""):
    if hou is None or not node_path or not parm_name:
        return default
    node = hou.node(node_path)
    if node is None:
        return default
    parm = node.parm(parm_name)
    if parm is None:
        return default
    try:
        return parm.unexpandedString()
    except Exception:
        try:
            return parm.evalAsString()
        except Exception:
            return default


def read_first_existing_file_parm(node_paths, parm_names=None):
    parm_names = parm_names or ("fileName", "filename", "file", "abcfile")
    for node_path in node_paths or []:
        for parm_name in parm_names:
            value = read_node_parm(node_path, parm_name, "")
            if value:
                return value
    return ""

