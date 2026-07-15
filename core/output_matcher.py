# -*- coding: utf-8 -*-
import re

from . import abc_parser


class OutputMatcher(object):
    """Project-configurable matcher for cloth part objects and output objects.

    The matcher intentionally keeps the rules data-driven.  Projects can add
    regex normalization rules in cloth_part_rules.json without editing Python.
    """

    DEFAULT_RULES = {
        "ignored_prefixes": ["output", "out", "render", "final", "target", "deform"],
        "variant_suffixes": ["low", "high", "sdm", "sim", "cache", "geo", "mesh", "model"],
        "regex_rules": []
    }

    def __init__(self, rules=None):
        self.rules = self._merged_rules(rules)

    def set_rules(self, rules):
        self.rules = self._merged_rules(rules)

    def match_object(self, part_name, part_object_paths, output_object_paths,
                     match_mode="exact_suffix", overrides=None, exclusions=None,
                     cardinality="one_to_one", disabled_parts=None):
        matches = self.match_objects(
            part_name, part_object_paths, output_object_paths, match_mode,
            overrides=overrides, exclusions=exclusions, cardinality=cardinality,
            disabled_parts=disabled_parts
        )
        return matches[0] if matches else ""

    def match_objects(self, part_name, part_object_paths, output_object_paths,
                      match_mode="exact_suffix", overrides=None, exclusions=None,
                      cardinality="one_to_one", disabled_parts=None):
        pairs = self.match_pairs(
            part_name, part_object_paths, output_object_paths, match_mode,
            overrides=overrides, exclusions=exclusions, cardinality=cardinality,
            disabled_parts=disabled_parts
        )
        result = []
        for pair in pairs:
            output = pair.get("output", "")
            if output and output not in result:
                result.append(output)
        return result

    def match_status(self, part_name, part_object_paths, output_object_paths,
                     match_mode="exact_suffix", overrides=None, exclusions=None,
                     cardinality="one_to_one", disabled_parts=None):
        parts = self.leaf_only_paths(part_object_paths or [])
        if not parts:
            return []
        pairs = self.match_pairs(
            part_name, parts, output_object_paths, match_mode,
            overrides=overrides, exclusions=exclusions, cardinality=cardinality,
            disabled_parts=disabled_parts
        )
        pairs_by_part = {}
        for pair in pairs:
            pairs_by_part.setdefault(pair.get("part", ""), []).append(pair)
        result = []
        for part_path in parts:
            part_pairs = pairs_by_part.get(part_path, [])
            if not part_pairs:
                result.append({
                    "part": part_path,
                    "output": "",
                    "score": 0,
                    "matched": False,
                    "rule": "",
                })
                continue
            for pair in part_pairs:
                output_path = pair.get("output", "")
                result.append({
                    "part": part_path,
                    "output": output_path,
                    "score": pair.get("score", 0),
                    "matched": bool(output_path),
                    "rule": pair.get("rule", ""),
                })
        return result

    def match_pairs(self, part_name, part_object_paths, output_object_paths,
                    match_mode="exact_suffix", overrides=None, exclusions=None,
                    cardinality="one_to_one", disabled_parts=None):
        outputs = self.leaf_only_paths(output_object_paths or [])
        parts = self.leaf_only_paths(part_object_paths or [])
        if not outputs or not parts:
            return []
        match_mode = self.normalized_match_mode(match_mode)
        cardinality = self.normalized_cardinality(cardinality)
        overrides = dict(overrides or {})
        exclusions = self.normalized_exclusions(exclusions)
        excluded_parts = set(part_path for part_path, output_path in exclusions)
        disabled_part_keys = self.normalized_disabled_parts(disabled_parts)
        pairs = []
        used_outputs = set()

        # Manual overrides are authoritative and may intentionally contain
        # more than one output.  Automatic matching remains one-to-one: its
        # candidates are selected globally by score below so an early weak
        # relaxed match cannot consume a later exact/suffix match.
        manual_part_paths = set()
        for part_path in parts:
            override_outputs = self.normalized_override_outputs(overrides.get(part_path, ""))
            if override_outputs:
                manual_pairs = []
                for override_index, override_output in enumerate(override_outputs):
                    if override_output and override_output in outputs and override_output not in used_outputs:
                        manual_pairs.append({
                            "part": part_path,
                            "output": override_output,
                            "score": 100000 - override_index,
                            "rule": "manual",
                        })
                for pair in manual_pairs:
                    pairs.append(pair)
                    used_outputs.add(pair["output"])
                if manual_pairs:
                    manual_part_paths.add(part_path)

        candidates = []
        for part_path in parts:
            if part_path in manual_part_paths:
                continue
            if part_path in excluded_parts or self.is_part_disabled(part_path, disabled_part_keys):
                continue
            for output_path in outputs:
                if output_path in used_outputs:
                    continue
                if (part_path, output_path) in exclusions:
                    continue
                score, rule_name = self.basename_pair_score(
                    abc_parser.object_basename(part_path),
                    abc_parser.object_basename(output_path),
                    match_mode
                )
                if score <= 0:
                    continue
                candidates.append({
                    "part": part_path,
                    "output": output_path,
                    "score": score,
                    "rule": rule_name,
                })

        used_parts = set(manual_part_paths)
        for candidate in sorted(
                candidates,
                key=lambda item: (-item["score"], item["part"], item["output"])
        ):
            if candidate["part"] in used_parts or candidate["output"] in used_outputs:
                continue
            pairs.append(candidate)
            used_parts.add(candidate["part"])
            used_outputs.add(candidate["output"])
        pairs.sort(key=lambda item: (-item["score"], item["part"], item["output"]))
        return pairs

    def score_matches(self, part_name, part_object_paths, output_object_paths,
                      match_mode="exact_suffix", overrides=None, exclusions=None,
                      cardinality="one_to_one", disabled_parts=None):
        return [
            {
                "output": pair["output"],
                "score": pair["score"],
                "source": pair["part"],
                "rule": pair.get("rule", ""),
            }
            for pair in self.match_pairs(
                part_name, part_object_paths, output_object_paths, match_mode,
                overrides=overrides, exclusions=exclusions, cardinality=cardinality,
                disabled_parts=disabled_parts
            )
        ]

    def normalized_disabled_parts(self, disabled_parts):
        result = set()
        for part_path in disabled_parts or []:
            if not part_path:
                continue
            result.add(part_path)
            result.add(abc_parser.object_basename(part_path))
        return result

    def is_part_disabled(self, part_path, disabled_part_keys):
        return (
            part_path in disabled_part_keys
            or abc_parser.object_basename(part_path) in disabled_part_keys
        )

    def normalized_override_outputs(self, value):
        if not value:
            return []
        if isinstance(value, (list, tuple)):
            result = []
            for item in value:
                if item and item not in result:
                    result.append(item)
            return result
        return [value]

    def normalized_cardinality(self, cardinality):
        value = str(cardinality or "one_to_one").strip().lower()
        aliases = {
            "1": "one_to_one",
            "one": "one_to_one",
            "one-to-one": "one_to_one",
            "1:1": "one_to_one",
            "many": "one_to_many",
            "one-to-many": "one_to_many",
            "1:n": "one_to_many",
            "1:many": "one_to_many",
        }
        value = aliases.get(value, value)
        if value not in ("one_to_one", "one_to_many"):
            return "one_to_one"
        return value

    def normalized_exclusions(self, exclusions):
        result = set()
        for record in exclusions or []:
            if isinstance(record, dict):
                part_path = record.get("part", "")
                output_path = record.get("output", "")
            else:
                try:
                    part_path, output_path = record
                except Exception:
                    continue
            if part_path and output_path:
                result.add((part_path, output_path))
        return result

    def basename_pair_score(self, left, right, match_mode="exact_suffix"):
        match_mode = self.normalized_match_mode(match_mode)
        left_exact = self.exact_key(left)
        right_exact = self.exact_key(right)
        if not left_exact or not right_exact:
            return 0, ""
        if left_exact == right_exact:
            return 3000 + len(left_exact), "exact"
        if match_mode == "exact":
            return 0, ""

        regex_score, regex_rule = self.regex_pair_score(left, right)
        if regex_score > 0:
            return regex_score, regex_rule

        left_key = self.suffix_key(left)
        right_key = self.suffix_key(right)
        if left_key and right_key and left_key == right_key:
            return 2000 + len(left_key), "strip_suffix"
        if match_mode == "relaxed":
            relaxed_score = self.name_match_score(left, right)
            if relaxed_score > 0:
                return 1000 + relaxed_score, "relaxed"
        return 0, ""

    def regex_pair_score(self, left, right):
        best_score = 0
        best_rule = ""
        for index, rule in enumerate(self.rules.get("regex_rules", []) or []):
            if not rule or rule.get("enabled", True) is False:
                continue
            left_key = self.apply_regex_rule(left, rule, "part")
            right_key = self.apply_regex_rule(right, rule, "output")
            if not left_key or not right_key or left_key != right_key:
                continue
            try:
                score = int(rule.get("score", 2500))
            except Exception:
                score = 2500
            score += len(left_key)
            if score > best_score:
                best_score = score
                best_rule = rule.get("name") or "regex_{}".format(index + 1)
        return best_score, best_rule

    def apply_regex_rule(self, value, rule, side):
        scope = str(rule.get("scope", "both")).lower()
        if scope not in ("both", side):
            return self.exact_key(value)
        pattern = rule.get("pattern", "")
        if not pattern:
            return self.exact_key(value)
        text = str(value or "").lower()
        try:
            if rule.get("extract"):
                match = re.search(pattern, text)
                if not match:
                    return ""
                group = rule.get("group", 1)
                try:
                    return self.exact_key(match.group(group))
                except Exception:
                    return ""
            replaced = re.sub(pattern, rule.get("replace", ""), text)
            return self.exact_key(replaced)
        except Exception:
            return ""

    def name_match_score(self, left, right):
        left_parts = self.match_parts(left)
        right_parts = self.match_parts(right)
        if not left_parts or not right_parts:
            return 0
        if not self.has_strong_name_overlap(left_parts, right_parts):
            return 0
        left_token = "".join(left_parts)
        right_token = "".join(right_parts)
        if left_token == right_token:
            return 1000 + len(left_token)
        if (
                min(len(left_token), len(right_token)) >= 5
                and (left_token in right_token or right_token in left_token)):
            return 700 + min(len(left_token), len(right_token))
        shared = {
            part for part in set(left_parts) & set(right_parts)
            if len(part) >= 3
        }
        if shared:
            return 500 + sum(len(item) for item in shared)
        return 0

    def has_strong_name_overlap(self, left_parts, right_parts):
        for left_part in left_parts:
            for right_part in right_parts:
                if left_part == right_part and len(left_part) >= 3:
                    return True
                if min(len(left_part), len(right_part)) >= 5 and (
                        left_part in right_part or right_part in left_part):
                    return True
        return False

    def exact_key(self, value):
        return "_".join([
            part for part in re.split(r"[^0-9a-zA-Z]+", str(value or "").lower())
            if part
        ])

    def suffix_key(self, value):
        parts = [
            part for part in re.split(r"[^0-9a-zA-Z]+", str(value or "").lower())
            if part
        ]
        ignored_prefixes = set(self.rules.get("ignored_prefixes", []) or [])
        while parts and parts[0] in ignored_prefixes:
            parts = parts[1:]
        variant_suffixes = set(self.rules.get("variant_suffixes", []) or [])
        while len(parts) > 1 and parts[-1] in variant_suffixes:
            parts = parts[:-1]
        return "_".join(parts)

    def match_parts(self, value):
        ignored = set((self.rules.get("ignored_prefixes", []) or []))
        ignored.update(self.rules.get("variant_suffixes", []) or [])
        raw_parts = re.split(r"[^0-9a-zA-Z]+", str(value or "").lower())
        return [
            part for part in raw_parts
            if part and part not in ignored and not part.isdigit()
        ]

    def normalized_match_mode(self, mode):
        mode = str(mode or "exact_suffix").strip().lower()
        aliases = {
            "strict": "exact",
            "exact_only": "exact",
            "suffix": "exact_suffix",
            "strip_suffix": "exact_suffix",
            "basename_suffix": "exact_suffix",
            "exact_then_suffix": "exact_suffix",
            "fuzzy": "relaxed",
            "loose": "relaxed",
            "best": "relaxed",
        }
        mode = aliases.get(mode, mode)
        if mode not in ("exact", "exact_suffix", "relaxed"):
            return "exact_suffix"
        return mode

    def leaf_only_paths(self, paths):
        normalized_paths = []
        for path in paths or []:
            normalized = str(path).replace("\\", "/").rstrip("/")
            if normalized and normalized not in normalized_paths:
                normalized_paths.append(normalized)
        path_set = set(normalized_paths)
        return [
            path for path in normalized_paths
            if not any(
                other != path and other.startswith(path + "/")
                for other in path_set
            )
        ]

    def _merged_rules(self, rules):
        merged = {
            "ignored_prefixes": list(self.DEFAULT_RULES["ignored_prefixes"]),
            "variant_suffixes": list(self.DEFAULT_RULES["variant_suffixes"]),
            "regex_rules": [],
        }
        if rules:
            for key in ("ignored_prefixes", "variant_suffixes", "regex_rules"):
                if key in rules:
                    merged[key] = rules.get(key) or []
        return merged
