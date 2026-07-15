# -*- coding: utf-8 -*-
import itertools


class WedgeManager(object):
    DEFAULT_MAX_VERSIONS = 256

    def generate_versions(self, base_params, multipliers, max_versions=None):
        """Build deterministic parameter combinations without touching Houdini."""
        keys = sorted(key for key, values in multipliers.items() if values)
        if not keys:
            return []

        limit = self.DEFAULT_MAX_VERSIONS if max_versions is None else max_versions
        count = 1
        for key in keys:
            count *= len(multipliers[key])
        if limit is not None and count > limit:
            raise ValueError(
                "Version combination count {} exceeds limit {}".format(count, limit)
            )

        versions = []
        for index, combo in enumerate(
            itertools.product(*[multipliers[key] for key in keys]), 1
        ):
            params = dict(base_params)
            version_parts = []
            for key, multiplier in zip(keys, combo):
                if key in params and params[key] is not None:
                    params[key] = params[key] * multiplier
                version_parts.append("{}x{}".format(key, multiplier))
            versions.append({
                "index": index,
                "name": "_".join(version_parts),
                "params": params,
                "multipliers": dict(zip(keys, combo))
            })
        return versions
