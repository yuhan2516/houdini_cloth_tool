# -*- coding: utf-8 -*-
import os


try:
    import hou
except Exception:
    hou = None

try:
    import _alembic_hom_extensions as alembic_hom
except Exception:
    alembic_hom = None


def parse_from_houdini_alembic_node(node_path):
    """Read primitive path/name/group style data from an existing Houdini node."""
    if hou is None:
        return []

    node = hou.node(node_path)
    if node is None:
        return []

    try:
        geometry = node.geometry()
    except Exception:
        return []
    if geometry is None:
        return []

    names = set()
    for prim in geometry.prims():
        value = _prim_string_attrib(prim, ("path", "name", "shop_materialpath"))
        if value:
            names.add(_normalize_object_path(value))

    for group in geometry.primGroups():
        names.add(group.name())

    return sorted(name for name in names if name)


def parse_abc_file(abc_path):
    """Parse object paths from an Alembic file."""
    if not abc_path or not os.path.exists(abc_path):
        return []

    paths = _parse_with_hou_alembic(abc_path)
    if paths:
        return _strip_archive_root(sorted(paths))

    basename = os.path.splitext(os.path.basename(abc_path))[0]
    return ["/" + basename]


def classify_objects_by_name(objects, rules):
    result = {
        "collision": [],
        "cloth": [],
        "output": [],
        "cloth_parts": {}
    }

    collision_keys = [item.lower() for item in rules.get("collision", [])]
    output_keys = [item.lower() for item in rules.get("output", [])]
    part_rules = rules.get("cloth_parts", {})

    for object_path in objects:
        name = object_basename(object_path)
        lowered = name.lower()
        full_lowered = object_path.lower()

        if _matches_any(full_lowered, collision_keys):
            result["collision"].append(object_path)
            continue
        if _matches_any(full_lowered, output_keys):
            result["output"].append(object_path)
            continue

        result["cloth"].append(object_path)
        part_name = _match_part(lowered, part_rules) or _match_part(full_lowered, part_rules)
        if part_name:
            result["cloth_parts"].setdefault(part_name, []).append(object_path)

    for part_name in part_rules:
        result["cloth_parts"].setdefault(part_name, [])

    return result


def object_basename(object_path):
    if not object_path:
        return ""
    normalized = _normalize_object_path(object_path)
    return normalized.rstrip("/").rsplit("/", 1)[-1]


def object_paths_to_group_expression(object_paths):
    return " ".join([_path_to_group_token(path) for path in object_paths if path])


def object_paths_to_object_path_expression(object_paths):
    return " ".join([_normalize_object_path(path) for path in object_paths if path])


def _parse_with_hou_alembic(abc_path):
    hierarchy_reader = None
    if alembic_hom is not None:
        hierarchy_reader = getattr(alembic_hom, "alembicGetSceneHierarchy", None)
    if hierarchy_reader is None and hou is not None:
        hierarchy_reader = getattr(hou, "alembicGetSceneHierarchy", None)
    if hierarchy_reader is None:
        return []

    try:
        hierarchy = hierarchy_reader(abc_path, "/")
    except TypeError:
        try:
            hierarchy = hierarchy_reader(abc_path)
        except Exception:
            return []
    except Exception:
        return []

    paths = []
    _walk_hierarchy(hierarchy, "", paths)
    return sorted(set(paths))


def _walk_hierarchy(item, parent_path, paths):
    if item is None:
        return

    if isinstance(item, (list, tuple)):
        if item and isinstance(item[0], str):
            name = item[0]
            current_path = _join_abc_path(parent_path, name)
            object_type = ""
            if len(item) > 1 and isinstance(item[1], str):
                object_type = item[1].lower()
            if (current_path != "/"
                    and not _is_non_geometry_type(object_type)
                    and not _is_shape_type(object_type)):
                paths.append(current_path)
            for child in item[1:]:
                if not isinstance(child, str):
                    _walk_hierarchy(child, current_path, paths)
            return
        for child in item:
            _walk_hierarchy(child, parent_path, paths)
        return

    if isinstance(item, dict):
        name = item.get("name") or item.get("path") or ""
        current_path = _join_abc_path(parent_path, name) if name else parent_path
        if current_path and current_path != "/":
            paths.append(current_path)
        for key in ("children", "child", "objects"):
            for child in item.get(key, []) or []:
                _walk_hierarchy(child, current_path, paths)


def _is_non_geometry_type(object_type):
    """Types present in an archive but hidden by Houdini's object picker."""
    return any(token in object_type for token in (
        "faceset", "face set", "material", "shader"
    ))


def _is_shape_type(object_type):
    """Hide geometry shape children; their parent transform is selectable."""
    return object_type in (
        "polymesh", "subdmesh", "curves", "points", "nupatch", "camera"
    )


def _strip_archive_root(paths):
    """Hide a single archive wrapper root while preserving its descendants."""
    normalized = sorted(set(_normalize_object_path(path) for path in paths if path))
    split_paths = [path.strip("/").split("/") for path in normalized]
    if not split_paths or any(not parts for parts in split_paths):
        return normalized
    root_name = split_paths[0][0]
    if not all(parts[0] == root_name for parts in split_paths):
        return normalized
    if not any(len(parts) > 1 for parts in split_paths):
        return normalized
    stripped = []
    for parts in split_paths:
        if len(parts) > 1:
            stripped.append("/" + "/".join(parts[1:]))
    return sorted(set(stripped))


def _join_abc_path(parent_path, name):
    if not name or name == "/":
        return parent_path or "/"
    name = str(name).strip("/")
    if not parent_path or parent_path == "/":
        return "/" + name
    return parent_path.rstrip("/") + "/" + name


def _prim_string_attrib(prim, attrib_names):
    for name in attrib_names:
        attrib = prim.geometry().findPrimAttrib(name)
        if attrib is None:
            continue
        try:
            value = prim.attribValue(attrib)
        except Exception:
            continue
        if value:
            return str(value)
    return ""


def _normalize_object_path(value):
    value = str(value).replace("\\", "/").strip()
    if not value:
        return ""
    if not value.startswith("/"):
        value = "/" + value
    return value


def _path_to_group_token(object_path):
    name = object_basename(object_path)
    return name or object_path


def _matches_any(text, keys):
    return any(key and key in text for key in keys)


def _match_part(text, part_rules):
    for part_name, keys in part_rules.items():
        lowered_keys = [item.lower() for item in keys]
        if _matches_any(text, lowered_keys):
            return part_name
    return ""
