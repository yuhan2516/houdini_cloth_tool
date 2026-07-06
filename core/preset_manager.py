# -*- coding: utf-8 -*-
from . import config


class PresetManager(object):
    def __init__(self, preset_path):
        self.preset_path = preset_path
        self.presets = config.load_json(preset_path, {})

    def names(self):
        return sorted(self.presets.keys())

    def get(self, preset_name):
        return dict(self.presets.get(preset_name, {}))

    def set(self, preset_name, params):
        self.presets[preset_name] = dict(params)
        self.save()

    def delete(self, preset_name):
        if preset_name in self.presets:
            del self.presets[preset_name]
            self.save()

    def save(self):
        config.save_json(self.preset_path, self.presets)

