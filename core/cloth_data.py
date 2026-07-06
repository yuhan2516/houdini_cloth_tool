# -*- coding: utf-8 -*-


class ClothAssetData(object):
    def __init__(self):
        self.abc_path = ""
        self.all_objects = []
        self.collision_objects = []
        self.output_objects = []
        self.cloth_parts = {}
        self.active_part = ""

    def ensure_part(self, part_name):
        if part_name and part_name not in self.cloth_parts:
            self.cloth_parts[part_name] = []

    def add_to_part(self, part_name, object_names):
        self.ensure_part(part_name)
        current = self.cloth_parts[part_name]
        for name in object_names:
            if name not in current:
                current.append(name)

    def remove_from_part(self, part_name, object_names):
        if part_name not in self.cloth_parts:
            return
        remove_set = set(object_names)
        self.cloth_parts[part_name] = [
            name for name in self.cloth_parts[part_name]
            if name not in remove_set
        ]
