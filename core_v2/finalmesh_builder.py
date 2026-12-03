# -*- coding: utf-8 -*-
"""Explicit scene builder for FinalMesh minus Output nodes."""
try:
    import hou
except Exception:  # pragma: no cover - exercised outside Houdini.
    hou = None

try:
    from core import abc_parser
except Exception:  # pragma: no cover - import layout guard for Houdini shelves.
    abc_parser = None

from .finalmesh_diff import safe_node_name
from .flow_builder import ensure_child_sop_node_preserve_input


def ensure_finalmesh_diff_nodes(parent_path, source_node_path, finalmesh_only_objects,
                                force_repair=False):
    """Create blast/null branches for ``finalmesh-output`` objects.

    This is a mutating builder and should only be called from an explicit UI
    command such as "Build FinalMesh Diff".  Existing node inputs are preserved
    unless ``force_repair`` is True.
    """
    if hou is None:
        return {"created": False, "items": [], "error": "Houdini is unavailable."}
    parent = hou.node(parent_path)
    source = hou.node(source_node_path)
    if parent is None:
        return {"created": False, "items": [], "error": "Parent node not found: {}".format(parent_path)}
    if source is None:
        return {"created": False, "items": [], "error": "Source node not found: {}".format(source_node_path)}

    source_input = _ensure_object_merge(parent, source, force_repair=force_repair)
    if source_input is None:
        return {"created": False, "items": [], "error": "Unable to create finalmesh source object_merge."}

    results = []
    for index, object_path in enumerate(finalmesh_only_objects or []):
        result = _ensure_single_finalmesh_branch(
            parent,
            source_input,
            object_path,
            index,
            force_repair=force_repair,
        )
        results.append(result)
    _layout_branches(parent, source_input, results)
    return {
        "created": any(item.get("created") for item in results),
        "source": source_input.path(),
        "items": results,
        "error": "",
    }


def _ensure_object_merge(parent, source, force_repair=False):
    node = parent.node("om_finalmesh_source")
    created = False
    if node is not None and not _node_type_matches(node, "object_merge"):
        return None
    if node is None:
        try:
            node = parent.createNode("object_merge", "om_finalmesh_source")
            created = True
        except Exception:
            return None
    _set_parm(node, "objpath1", source.path())
    _set_menu_or_string(node, "xformtype", "none")
    if created:
        try:
            node.setPosition(source.position() + hou.Vector2(3.0, 0.0))
        except Exception:
            pass
    return node


def _ensure_single_finalmesh_branch(parent, source_input, object_path, index,
                                    force_repair=False):
    suffix = safe_node_name(object_path, fallback="finalmesh")
    blast_name = "b_final_{}".format(suffix)
    null_name = "final_{}".format(suffix)
    blast_result = ensure_child_sop_node_preserve_input(
        parent,
        "blast",
        blast_name,
        source_input,
        force_repair=force_repair,
    )
    blast = blast_result.node
    if blast is None:
        return {"created": False, "object": object_path, "error": "Unable to create blast."}
    _set_parm(blast, "group", _group_expression([object_path]))
    _set_parm(blast, "negate", 1)

    null_result = ensure_child_sop_node_preserve_input(
        parent,
        "null",
        null_name,
        blast,
        force_repair=force_repair,
    )
    null_node = null_result.node
    return {
        "created": bool(blast_result.created or null_result.created),
        "preserved": bool(blast_result.preserved or null_result.preserved),
        "object": object_path,
        "blast": blast.path() if blast is not None else "",
        "null": null_node.path() if null_node is not None else "",
        "error": "" if null_node is not None else "Unable to create null.",
        "index": index,
    }


def _layout_branches(parent, source_input, results):
    if hou is None or source_input is None:
        return
    try:
        base = source_input.position()
    except Exception:
        return
    for index, item in enumerate(results or []):
        blast = hou.node(item.get("blast", ""))
        null_node = hou.node(item.get("null", ""))
        x = float(index) * 2.2
        if blast is not None:
            try:
                blast.setPosition(base + hou.Vector2(x, -1.5))
            except Exception:
                pass
        if null_node is not None:
            try:
                null_node.setPosition(base + hou.Vector2(x, -3.0))
            except Exception:
                pass


def _group_expression(object_paths):
    if abc_parser is not None:
        return abc_parser.object_paths_to_group_expression(object_paths)
    return " ".join([safe_node_name(path) for path in object_paths or [] if path])


def _set_parm(node, parm_name, value):
    if node is None:
        return False
    parm = node.parm(parm_name)
    if parm is None:
        return False
    try:
        parm.set(value)
        return True
    except Exception:
        return False


def _set_menu_or_string(node, parm_name, value):
    parm = node.parm(parm_name) if node is not None else None
    if parm is None:
        return False
    try:
        menu_items = parm.menuItems()
        if value in menu_items:
            parm.set(value)
            return True
    except Exception:
        pass
    return _set_parm(node, parm_name, value)


def _node_type_matches(node, type_name):
    if node is None:
        return False
    try:
        node_type_name = node.type().name()
    except Exception:
        return False
    return node_type_name == type_name or node_type_name.split("::", 1)[0] == type_name

