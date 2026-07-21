# -*- coding: utf-8 -*-


class ClothAssetData(object):
    """In-memory state shared by assignment UI and Houdini node sync.

    This object deliberately has no Houdini dependency.  It owns list identity,
    uniqueness rules, manual output overrides, and auto-match exclusions so the
    UI can update quickly before slower scene-node synchronization happens.
    """
    def __init__(self):
        self.abc_path = ""
        self.all_objects = []
        self.collision_objects = []
        self.cloth_objects = []
        self.output_objects = []
        self.cloth_parts = {}
        self.active_part = ""
        self.output_match_mode = "exact_suffix"
        self.output_match_cardinality = "one_to_one"
        self.output_match_overrides = {}
        self.output_match_exclusions = []
        self.output_match_auto_disabled_parts = []

    def ensure_part(self, part_name):
        if part_name and part_name not in self.cloth_parts:
            self.cloth_parts[part_name] = []

    def add_to_part(self, part_name, object_names):
        self.ensure_part(part_name)
        self.remove_from_other_parts(part_name, object_names)
        current = self.cloth_parts[part_name]
        for name in object_names:
            if name not in current:
                current.append(name)

    def set_part_objects(self, part_name, object_names):
        self.ensure_part(part_name)
        values = []
        for name in object_names or []:
            if name not in values:
                values.append(name)
        self.remove_from_other_parts(part_name, values)
        self.cloth_parts[part_name] = values

    def remove_from_other_parts(self, part_name, object_names):
        remove_set = set(object_names or [])
        if not remove_set:
            return
        for other_part in list(self.cloth_parts):
            if other_part == part_name:
                continue
            self.cloth_parts[other_part] = [
                name for name in self.cloth_parts[other_part]
                if name not in remove_set
            ]

    def dedupe_part_assignments(self, preferred_part=None):
        seen = set()
        ordered_parts = []
        if preferred_part in self.cloth_parts:
            ordered_parts.append(preferred_part)
        ordered_parts.extend([
            part_name for part_name in sorted(self.cloth_parts)
            if part_name not in ordered_parts
        ])
        for part_name in ordered_parts:
            unique = []
            for name in self.cloth_parts.get(part_name, []):
                if name in seen or name in unique:
                    continue
                unique.append(name)
                seen.add(name)
            self.cloth_parts[part_name] = unique

    def remove_from_part(self, part_name, object_names):
        if part_name not in self.cloth_parts:
            return
        remove_set = set(object_names)
        self.cloth_parts[part_name] = [
            name for name in self.cloth_parts[part_name]
            if name not in remove_set
        ]

    def rename_part(self, old_name, new_name):
        if not old_name or not new_name or old_name not in self.cloth_parts:
            return False
        if new_name in self.cloth_parts and new_name != old_name:
            return False
        self.cloth_parts[new_name] = self.cloth_parts.pop(old_name)
        if self.active_part == old_name:
            self.active_part = new_name
        return True

    def delete_part(self, part_name):
        if part_name not in self.cloth_parts:
            return False
        del self.cloth_parts[part_name]
        if self.active_part == part_name:
            self.active_part = ""
        return True

    def set_output_match_override(self, part_path, output_path):
        if not part_path or not output_path:
            return
        self.output_match_overrides[part_path] = output_path
        self.enable_output_auto_match(part_path)
        for value in self._as_list(output_path):
            self.remove_output_match_exclusion(part_path, value)

    def remove_output_match_override(self, part_path):
        self.output_match_overrides.pop(part_path, None)

    def add_output_match_exclusion(self, part_path, output_path):
        if not part_path or not output_path:
            return
        remaining_override_outputs = self._remove_output_from_override(part_path, output_path)
        self.disable_output_auto_match(part_path)
        record = {"part": part_path, "output": output_path}
        if record not in self.output_match_exclusions:
            self.output_match_exclusions.append(record)
        if remaining_override_outputs:
            self.enable_output_auto_match(part_path)

    def remove_output_match_exclusion(self, part_path, output_path):
        self.output_match_exclusions = [
            record for record in self.output_match_exclusions
            if not (
                record.get("part") == part_path
                and record.get("output") == output_path
            )
        ]

    def remove_output_match_exclusions_for_part(self, part_path):
        self.output_match_exclusions = [
            record for record in self.output_match_exclusions
            if record.get("part") != part_path
        ]
        self.enable_output_auto_match(part_path)

    def _remove_output_from_override(self, part_path, output_path):
        if part_path not in self.output_match_overrides:
            return []
        current = self.output_match_overrides.get(part_path)
        values = [
            value for value in self._as_list(current)
            if value != output_path
        ]
        if not values:
            self.remove_output_match_override(part_path)
            return []
        self.output_match_overrides[part_path] = values if len(values) > 1 else values[0]
        return values

    def disable_output_auto_match(self, part_path):
        if part_path and part_path not in self.output_match_auto_disabled_parts:
            self.output_match_auto_disabled_parts.append(part_path)

    def enable_output_auto_match(self, part_path):
        self.output_match_auto_disabled_parts = [
            path for path in self.output_match_auto_disabled_parts
            if path != part_path
        ]

    def _as_list(self, value):
        if isinstance(value, (list, tuple)):
            return list(value)
        return [value]
