# -*- coding: utf-8 -*-
"""FinalMesh minus Output set-difference helpers."""
import os
import re


def object_basename(object_path):
    text = (object_path or "").rstrip("/")
    if not text:
        return ""
    return text.rsplit("/", 1)[-1]


def normalize_object_key(object_path, strip_suffixes=None, case_sensitive=False):
    """Return the comparison key used by finalmesh-output diff."""
    key = object_basename(object_path)
    if strip_suffixes:
        key = strip_known_suffixes(key, strip_suffixes)
    if not case_sensitive:
        key = key.lower()
    return key


def strip_known_suffixes(name, suffixes):
    """Strip the first matching suffix from ``name``.

    Suffixes can be plain strings such as ``_low_geo`` or regular expressions
    prefixed with ``re:``.
    """
    result = name or ""
    for suffix in suffixes or []:
        if not suffix:
            continue
        if suffix.startswith("re:"):
            pattern = suffix[3:]
            new_value = re.sub(pattern, "", result)
            if new_value != result:
                return new_value
            continue
        if result.endswith(suffix):
            return result[: -len(suffix)]
    return result


def finalmesh_minus_output(finalmesh_objects, output_objects, strip_suffixes=None,
                           case_sensitive=False):
    """Return FinalMesh items that do not exist in Output.

    This is a list/set operation, not a geometric delta.  The original
    FinalMesh object paths are returned so downstream node builders can create
    blasts/object merges with the exact source path.
    """
    output_keys = set(
        normalize_object_key(
            item,
            strip_suffixes=strip_suffixes,
            case_sensitive=case_sensitive,
        )
        for item in output_objects or []
    )
    result = []
    seen = set()
    for item in finalmesh_objects or []:
        key = normalize_object_key(
            item,
            strip_suffixes=strip_suffixes,
            case_sensitive=case_sensitive,
        )
        if key in output_keys or key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result


def safe_node_name(text, fallback="item"):
    """Build a conservative Houdini node-name fragment from an ABC path."""
    name = object_basename(text) or fallback
    name = re.sub(r"[^0-9A-Za-z_]+", "_", name)
    name = re.sub(r"_+", "_", name).strip("_")
    if not name:
        name = fallback
    if name[0].isdigit():
        name = "_" + name
    return name

