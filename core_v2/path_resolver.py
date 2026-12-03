# -*- coding: utf-8 -*-
"""Path expression handling for Houdini file parameters.

The main rule is to preserve the artist-authored raw expression for Houdini
parameters, while resolving it only when Python needs to touch the filesystem.
"""
import os

try:
    import hou
except Exception:  # pragma: no cover - exercised outside Houdini.
    hou = None


class ResolvedPath(object):
    """Container for a Houdini path expression and its filesystem path."""

    def __init__(self, raw_path, resolved_path):
        self.raw_path = raw_path or ""
        self.resolved_path = resolved_path or ""

    def exists(self):
        return bool(self.resolved_path and os.path.exists(self.resolved_path))

    def __repr__(self):
        return "ResolvedPath(raw_path={!r}, resolved_path={!r})".format(
            self.raw_path, self.resolved_path
        )


def resolve_houdini_path(raw_path, hip_path=None, env=None):
    """Resolve Houdini-style variables such as ``$HIP`` for Python IO.

    Args:
        raw_path: The expression stored on a Houdini parameter.  It is returned
            unchanged in the resulting ``ResolvedPath.raw_path``.
        hip_path: Optional HIP file path or HIP directory used outside Houdini.
        env: Optional environment mapping for tests or custom contexts.

    Returns:
        ResolvedPath: raw expression plus expanded filesystem path.
    """
    raw_path = raw_path or ""
    if not raw_path:
        return ResolvedPath("", "")

    explicit_context = bool(hip_path or env)
    if hou is not None and not explicit_context:
        try:
            return ResolvedPath(raw_path, hou.text.expandString(raw_path))
        except Exception:
            pass

    env_map = dict(os.environ)
    if env:
        env_map.update(env)
    hip_dir = _hip_directory(hip_path, env_map)
    if hip_dir:
        env_map["HIP"] = hip_dir
    resolved = _expand_vars(raw_path, env_map)
    return ResolvedPath(raw_path, os.path.normpath(resolved))


def _hip_directory(hip_path, env_map):
    if hip_path:
        normalized = os.path.normpath(hip_path)
        _, ext = os.path.splitext(normalized)
        return os.path.dirname(normalized) if ext else normalized
    if env_map.get("HIP"):
        return env_map.get("HIP")
    if hou is not None:
        try:
            return os.path.dirname(hou.hipFile.path())
        except Exception:
            return ""
    return ""


def _expand_vars(path, env_map):
    result = path
    for key, value in sorted(env_map.items(), key=lambda item: len(item[0]), reverse=True):
        if value is None:
            continue
        result = result.replace("${" + key + "}", str(value))
        result = result.replace("$" + key, str(value))
    return os.path.expandvars(result)
