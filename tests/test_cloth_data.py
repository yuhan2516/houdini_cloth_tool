# -*- coding: utf-8 -*-

import unittest

from core.cloth_data import ClothAssetData


class ClothAssetDataTests(unittest.TestCase):
    def test_part_assignment_is_unique_and_moves_between_parts(self):
        data = ClothAssetData()
        data.add_to_part("coat", ["/cloth/piece_a", "/cloth/piece_b"])
        data.add_to_part("skirt", ["/cloth/piece_b", "/cloth/piece_c"])

        self.assertEqual(data.cloth_parts["coat"], ["/cloth/piece_a"])
        self.assertEqual(data.cloth_parts["skirt"], ["/cloth/piece_b", "/cloth/piece_c"])

    def test_dedupe_keeps_preferred_part_first(self):
        data = ClothAssetData()
        data.cloth_parts = {
            "coat": ["/cloth/piece_a", "/cloth/piece_b"],
            "skirt": ["/cloth/piece_b", "/cloth/piece_c"],
        }

        data.dedupe_part_assignments("skirt")

        self.assertEqual(data.cloth_parts["skirt"], ["/cloth/piece_b", "/cloth/piece_c"])
        self.assertEqual(data.cloth_parts["coat"], ["/cloth/piece_a"])

    def test_excluding_one_manual_output_keeps_other_outputs(self):
        data = ClothAssetData()
        data.set_output_match_override(
            "/cloth/piece_a",
            ["/out/piece_a_01", "/out/piece_a_02"]
        )

        data.add_output_match_exclusion("/cloth/piece_a", "/out/piece_a_01")

        self.assertEqual(data.output_match_overrides["/cloth/piece_a"], "/out/piece_a_02")
        self.assertNotIn("/cloth/piece_a", data.output_match_auto_disabled_parts)


if __name__ == "__main__":
    unittest.main()
