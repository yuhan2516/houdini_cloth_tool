# -*- coding: utf-8 -*-
import itertools


class WedgeManager(object):
    def generate_versions(self, base_params, multipliers):
        keys = [key for key, values in multipliers.items() if values]
        if not keys:
            return []

        versions = []
        for combo in itertools.product(*[multipliers[key] for key in keys]):
            params = dict(base_params)
            version_parts = []
            for key, multiplier in zip(keys, combo):
                if key in params and params[key] is not None:
                    params[key] = params[key] * multiplier
                version_parts.append("{}x{}".format(key, multiplier))
            versions.append({
                "name": "_".join(version_parts),
                "params": params,
                "multipliers": dict(zip(keys, combo))
            })
        return versions

