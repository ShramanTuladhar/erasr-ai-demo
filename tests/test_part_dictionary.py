import unittest

from part_dictionary import dictionary_stats, extract_parts, recognise_part
from services import category_for


class PartDictionaryTests(unittest.TestCase):
    def test_dictionary_is_large_enough_for_demo_channels(self):
        stats = dictionary_stats()
        self.assertGreaterEqual(stats["canonical_products"], 45)
        self.assertGreaterEqual(stats["aliases"], 400)

    def test_common_collision_shorthand_is_normalised(self):
        cases = {
            "LH H/L": ("left headlight", "headlight", "left"),
            "RL tail lamp": ("left rear tail light", "tail light", "left"),
            "D/S mirror": ("right mirror", "mirror", "right"),
            "NSF wing": ("left front guard", "front guard", "left"),
            "RAD SUPP": ("radiator support", "radiator support", None),
            "A/C COND": ("condenser", "condenser", None),
            "RAD FAN": ("cooling fan", "cooling fan", None),
            "ENG": ("complete engine", "complete engine", None),
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                result = recognise_part(raw)
                self.assertEqual((result["canonical"], result["category"], result["position"]), expected)

    def test_multiple_shortcuts_are_extracted_without_position_leaking(self):
        parts = extract_parts("Need 1 x LH H/L, RAD, A/C COND and 2 x RAD FAN")
        self.assertEqual([part["category"] for part in parts],
                         ["headlight", "radiator", "condenser", "cooling fan"])
        self.assertEqual([part["quantity"] for part in parts], [1, 1, 1, 2])
        self.assertEqual(parts[0]["position"], "left")
        self.assertIsNone(parts[1]["position"])

    def test_uncertain_language_is_flagged_for_human_review(self):
        ambiguous = recognise_part("fan")
        unknown = recognise_part("mystery bracket 42")
        self.assertTrue(ambiguous["review_required"])
        self.assertEqual(ambiguous["confidence_label"], "Low")
        self.assertTrue(unknown["review_required"])
        self.assertEqual(unknown["confidence_percent"], 35)

    def test_catalogue_category_uses_same_dictionary(self):
        self.assertEqual(category_for("LH H/L"), "headlight")
        self.assertEqual(category_for("RAD FAN"), "cooling fan")
        self.assertEqual(category_for("A/C COND"), "condenser")


if __name__ == "__main__":
    unittest.main()
