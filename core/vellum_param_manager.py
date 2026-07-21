# -*- coding: utf-8 -*-


class VellumParamManager(object):
    def __init__(self, node_manager, parm_map=None, exponent_map=None):
        self.node_manager = node_manager
        self.parm_map = parm_map or {}
        self.exponent_map = exponent_map or {}

    def get_params(self, vellum_node_path):
        result = {}
        for ui_name, parm_name in self.parm_map.items():
            result[ui_name] = self.node_manager.get_node_parm(
                vellum_node_path, parm_name
            )
        return result

    def set_params(self, vellum_node_path, params):
        result = {}
        for ui_name, value in params.items():
            if value is None:
                continue
            parm_name = self.parm_map.get(ui_name, ui_name)
            result[ui_name] = self.node_manager.set_node_parm(
                vellum_node_path, parm_name, value
            )
        return result

    def get_exponents(self, vellum_node_path):
        result = {}
        for ui_name, parm_name in self.exponent_map.items():
            result[ui_name] = self.node_manager.get_node_parm(
                vellum_node_path, parm_name
            )
        return result

    def set_exponents(self, vellum_node_path, exponents):
        result = {}
        for ui_name, value in exponents.items():
            if value is None:
                continue
            parm_name = self.exponent_map.get(ui_name)
            if parm_name:
                result[ui_name] = self.node_manager.set_node_parm(
                    vellum_node_path, parm_name, int(value)
                )
        return result

    def get_state(self, vellum_node_path):
        return {
            "params": self.get_params(vellum_node_path),
            "exponents": self.get_exponents(vellum_node_path)
        }

    def apply_params_to_part(self, part_name, params):
        vellum_path = self.node_manager.get_vellum_node_path(part_name)
        if not vellum_path:
            return {}
        return self.set_params(vellum_path, params)

    def apply_state_to_part(self, part_name, params, exponents):
        vellum_path = self.node_manager.get_vellum_node_path(part_name)
        if not vellum_path:
            return {}
        return {
            "params": self.set_params(vellum_path, params),
            "exponents": self.set_exponents(vellum_path, exponents)
        }
