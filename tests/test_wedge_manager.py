# -*- coding: utf-8 -*-
import unittest

from core.wedge_manager import WedgeManager


class WedgeManagerTests(unittest.TestCase):
    def test_generates_deterministic_cartesian_product(self):
        versions = WedgeManager().generate_versions(
            {"stretch": 10.0, "bend": 2.0},
            {"stretch": [0.5, 1.0], "bend": [1.0, 2.0]}
        )
        self.assertEqual(4, len(versions))
        self.assertEqual("bendx1.0_stretchx0.5", versions[0]["name"])
        self.assertEqual({"stretch": 5.0, "bend": 2.0}, versions[0]["params"])
        self.assertEqual(1, versions[0]["index"])

    def test_rejects_excessive_combinations(self):
        with self.assertRaises(ValueError):
            WedgeManager().generate_versions(
                {"a": 1, "b": 1},
                {"a": list(range(20)), "b": list(range(20))}
            )


if __name__ == "__main__":
    unittest.main()
