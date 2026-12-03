# -*- coding: utf-8 -*-
"""Pure data model for v2 ABC assignment.

This module has no Houdini dependency and performs no filesystem or scene
mutation.  It is designed to be the single source of truth for the new panel's
lists before explicit build/apply actions write anything to Houdini.
"""
try:
    from core import abc_parser
except Exception:  # pragma: no cover - import layout guard for Houdini shelves.
    abc_parser = None

from .finalmesh_diff import finalmesh_minus_output


PRIMARY_GROUPS = ("collision", "cloth", "output")


class AssignmentState(object):
    """In-memory ABC assignment state for the v2 tool."""

    def __init__(self):
        self.abc_path = ""
        self.all_objects = []
        self.collision_objects = []
        self.cloth_objects = []
        self.output_objects = []
        self.finalmesh_objects = []
        self.cloth_parts = {}
        self.active_part = ""

    def copy(self):
        return AssignmentState.from_dict(self.to_dict())

    def to_dict(self):
        return {
            "abc_path": self.abc_path,
            "all_objects": list(self.all_objects),
            "collision_objects": list(self.collision_objects),
            "cloth_objects": list(self.cloth_objects),
            "output_objects": list(self.output_objects),
            "finalmesh_objects": list(self.finalmesh_objects),
            "cloth_parts": {
                name: list(values)
                for name, values in (self.cloth_parts or {}).items()
            },
            "active_part": self.active_part,
        }

    @classmethod
    def from_dict(cls, data):
        state = cls()
        data = data or {}
        state.abc_path = data.get("abc_path", "") or ""
        state.all_objects = unique_list(data.get("all_objects", []))
        state.collision_objects = unique_list(data.get("collision_objects", []))
        state.cloth_objects = unique_list(data.get("cloth_objects", []))
        state.output_objects = unique_list(data.get("output_objects", []))
        state.finalmesh_objects = unique_list(data.get("finalmesh_objects", []))
        state.cloth_parts = {
            str(name): unique_list(values)
            for name, values in (data.get("cloth_parts", {}) or {}).items()
        }
        state.active_part = data.get("active_part", "") or ""
        return state


class AssignmentService(object):
    """Small operations for editing AssignmentState without scene side effects."""

    def __init__(self, state=None):
        self.state = state or AssignmentState()

    def set_all_objects(self, objects):
        self.state.all_objects = unique_list(objects)
        self._prune_missing_objects()

    def add_to_group(self, group_name, objects):
        objects = unique_list(objects)
        if group_name in PRIMARY_GROUPS:
            self._remove_from_primary_groups(objects)
        target = self._group_list(group_name)
        append_unique(target, objects)
        if group_name == "cloth":
            append_unique(self.state.cloth_objects, objects)

    def set_group(self, group_name, objects):
        objects = unique_list(objects)
        if group_name in PRIMARY_GROUPS:
            self._remove_from_primary_groups(objects)
        target = self._group_list(group_name)
        target[:] = objects
        if group_name == "cloth":
            self.state.cloth_objects = unique_list(objects)

    def remove_from_group(self, group_name, objects):
        remove_set = set(objects or [])
        target = self._group_list(group_name)
        target[:] = [item for item in target if item not in remove_set]
        if group_name == "cloth":
            self._remove_from_all_parts(remove_set)

    def ensure_part(self, part_name):
        if part_name and part_name not in self.state.cloth_parts:
            self.state.cloth_parts[part_name] = []

    def add_to_part(self, part_name, objects):
        if not part_name:
            return
        objects = unique_list(objects)
        self.ensure_part(part_name)
        self._remove_from_other_parts(part_name, set(objects))
        append_unique(self.state.cloth_parts[part_name], objects)
        append_unique(self.state.cloth_objects, objects)

    def set_part(self, part_name, objects):
        if not part_name:
            return
        objects = unique_list(objects)
        self.ensure_part(part_name)
        self._remove_from_other_parts(part_name, set(objects))
        self.state.cloth_parts[part_name] = objects
        self._rebuild_cloth_objects_from_parts()

    def rename_part(self, old_name, new_name):
        if not old_name or not new_name:
            return False
        if old_name not in self.state.cloth_parts:
            return False
        if new_name in self.state.cloth_parts and new_name != old_name:
            return False
        self.state.cloth_parts[new_name] = self.state.cloth_parts.pop(old_name)
        if self.state.active_part == old_name:
            self.state.active_part = new_name
        return True

    def delete_part(self, part_name):
        if part_name not in self.state.cloth_parts:
            return False
        del self.state.cloth_parts[part_name]
        if self.state.active_part == part_name:
            self.state.active_part = ""
        self._rebuild_cloth_objects_from_parts()
        return True

    def finalmesh_only(self, strip_suffixes=None, case_sensitive=False):
        return finalmesh_minus_output(
            self.state.finalmesh_objects,
            self.state.output_objects,
            strip_suffixes=strip_suffixes,
            case_sensitive=case_sensitive,
        )

    def _group_list(self, group_name):
        if group_name == "collision":
            return self.state.collision_objects
        if group_name == "cloth":
            return self.state.cloth_objects
        if group_name == "output":
            return self.state.output_objects
        if group_name == "finalmesh":
            return self.state.finalmesh_objects
        raise ValueError("Unknown assignment group: {}".format(group_name))

    def _remove_from_primary_groups(self, objects):
        remove_set = set(objects or [])
        if not remove_set:
            return
        self.state.collision_objects = without_items(self.state.collision_objects, remove_set)
        self.state.cloth_objects = without_items(self.state.cloth_objects, remove_set)
        self.state.output_objects = without_items(self.state.output_objects, remove_set)
        self._remove_from_all_parts(remove_set)

    def _remove_from_all_parts(self, remove_set):
        for part_name in list(self.state.cloth_parts):
            self.state.cloth_parts[part_name] = without_items(
                self.state.cloth_parts[part_name],
                remove_set,
            )

    def _remove_from_other_parts(self, keep_part, remove_set):
        for part_name in list(self.state.cloth_parts):
            if part_name == keep_part:
                continue
            self.state.cloth_parts[part_name] = without_items(
                self.state.cloth_parts[part_name],
                remove_set,
            )

    def _rebuild_cloth_objects_from_parts(self):
        values = []
        for part_name in sorted(self.state.cloth_parts):
            append_unique(values, self.state.cloth_parts.get(part_name, []))
        self.state.cloth_objects = values

    def _prune_missing_objects(self):
        valid = set(self.state.all_objects)
        if not valid:
            return
        self.state.collision_objects = keep_valid(self.state.collision_objects, valid)
        self.state.cloth_objects = keep_valid(self.state.cloth_objects, valid)
        self.state.output_objects = keep_valid(self.state.output_objects, valid)
        self.state.finalmesh_objects = keep_valid(self.state.finalmesh_objects, valid)
        for part_name in list(self.state.cloth_parts):
            self.state.cloth_parts[part_name] = keep_valid(
                self.state.cloth_parts[part_name],
                valid,
            )


def classify_objects(objects, rules):
    """Classify ABC objects using rules without writing scene state."""
    rules = rules or {}
    state = AssignmentState()
    state.all_objects = unique_list(objects)
    if abc_parser is not None:
        classified = abc_parser.classify_objects_by_name(state.all_objects, rules)
        state.collision_objects = unique_list(classified.get("collision", []))
        state.cloth_objects = unique_list(classified.get("cloth", []))
        state.output_objects = unique_list(classified.get("output", []))
        state.cloth_parts = {
            name: unique_list(values)
            for name, values in (classified.get("cloth_parts", {}) or {}).items()
        }
    finalmesh_keys = [item.lower() for item in rules.get("finalmesh", []) or []]
    if finalmesh_keys:
        state.finalmesh_objects = [
            item for item in state.all_objects
            if _matches_any(item.lower(), finalmesh_keys)
        ]
    return state


def unique_list(values):
    result = []
    append_unique(result, values)
    return result


def append_unique(target, values):
    for item in values or []:
        if item and item not in target:
            target.append(item)


def without_items(values, remove_set):
    return [item for item in values or [] if item not in remove_set]


def keep_valid(values, valid):
    return [item for item in values or [] if item in valid]


def _matches_any(text, keys):
    return any(key and key in text for key in keys)

