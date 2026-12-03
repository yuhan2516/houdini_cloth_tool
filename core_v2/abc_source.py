# -*- coding: utf-8 -*-
"""Read Alembic object paths through a non-mutating v2 source abstraction."""
from .path_resolver import resolve_houdini_path

try:
    from core import abc_parser
except Exception:  # pragma: no cover - import layout guard for Houdini shelves.
    abc_parser = None


class AlembicSourceSnapshot(object):
    """Read-only snapshot of an Alembic path expression and parsed objects."""

    def __init__(self, raw_path="", resolved_path="", objects=None, error=""):
        self.raw_path = raw_path or ""
        self.resolved_path = resolved_path or ""
        self.objects = list(objects or [])
        self.error = error or ""

    @property
    def ok(self):
        return bool(self.objects) and not self.error


def read_alembic_source(raw_path, hip_path=None, env=None):
    """Parse an Alembic path expression without writing scene state."""
    resolved = resolve_houdini_path(raw_path, hip_path=hip_path, env=env)
    if not resolved.raw_path:
        return AlembicSourceSnapshot(error="ABC path is empty.")
    if not resolved.exists():
        return AlembicSourceSnapshot(
            raw_path=resolved.raw_path,
            resolved_path=resolved.resolved_path,
            error="ABC file does not exist: {}".format(resolved.resolved_path),
        )
    if abc_parser is None:
        return AlembicSourceSnapshot(
            raw_path=resolved.raw_path,
            resolved_path=resolved.resolved_path,
            error="Legacy abc_parser module is unavailable.",
        )
    try:
        objects = abc_parser.parse_abc_file(resolved.resolved_path)
    except Exception as error:
        return AlembicSourceSnapshot(
            raw_path=resolved.raw_path,
            resolved_path=resolved.resolved_path,
            error=str(error),
        )
    return AlembicSourceSnapshot(
        raw_path=resolved.raw_path,
        resolved_path=resolved.resolved_path,
        objects=objects,
    )

