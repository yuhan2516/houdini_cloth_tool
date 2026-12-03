# -*- coding: utf-8 -*-
"""Plan VLP Warp work independently from node creation."""
try:
    from core.output_matcher import OutputMatcher
except Exception:  # pragma: no cover - import layout guard for Houdini shelves.
    OutputMatcher = None


class WarpPlanItem(object):
    def __init__(self, part_name, part_objects=None, pairs=None, status="ready"):
        self.part_name = part_name or ""
        self.part_objects = list(part_objects or [])
        self.pairs = list(pairs or [])
        self.status = status or "ready"

    @property
    def has_matches(self):
        return bool(self.pairs)

    def to_dict(self):
        return {
            "part_name": self.part_name,
            "part_objects": list(self.part_objects),
            "pairs": list(self.pairs),
            "status": self.status,
        }


def plan_warp_for_all_parts(cloth_parts, output_objects, match_mode="exact_suffix",
                            cardinality="one_to_one", rules=None, overrides=None,
                            exclusions=None, disabled_parts=None):
    """Return VLP Warp match plans for every existing cloth part."""
    matcher = OutputMatcher() if OutputMatcher is not None else None
    if matcher is not None:
        matcher.set_rules(rules or {})
    plans = []
    for part_name in sorted((cloth_parts or {}).keys()):
        part_objects = list((cloth_parts or {}).get(part_name, []) or [])
        if not part_objects:
            plans.append(WarpPlanItem(part_name, [], [], "empty_part"))
            continue
        if not output_objects:
            plans.append(WarpPlanItem(part_name, part_objects, [], "empty_output"))
            continue
        if matcher is None:
            plans.append(WarpPlanItem(part_name, part_objects, [], "matcher_unavailable"))
            continue
        pairs = matcher.match_pairs(
            part_name,
            part_objects,
            output_objects,
            match_mode=match_mode,
            overrides=overrides or {},
            exclusions=exclusions or [],
            disabled_parts=disabled_parts or [],
            cardinality=cardinality,
        )
        plans.append(WarpPlanItem(
            part_name,
            part_objects,
            pairs,
            "ready" if pairs else "unmatched",
        ))
    return plans


def matched_part_names(plans):
    return [item.part_name for item in plans or [] if item.has_matches]

