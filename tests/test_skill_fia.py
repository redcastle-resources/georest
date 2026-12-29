"""The ``fia`` skill: it loads, it is in the index, and the FIA vocabulary it
teaches (attribute numbers, grouping labels) is real.

Offline: the attribute and grouping catalogs are bundled with georest. The
skill's Python blocks are checked for real georest names by test_skills.py.
"""
import re
import unittest

from georest import skills
from georest.usfs import fia


class FiaSkill(unittest.TestCase):
    def setUp(self):
        self.body = skills.load_skill("fia")

    def test_it_loads_without_front_matter(self):
        self.assertFalse(self.body.startswith("---"))
        self.assertIn("fia.estimate", self.body)

    def test_its_index_line_appears(self):
        lines = [l for l in skills.index_markdown().splitlines() if l.startswith("- `fia`:")]
        self.assertEqual(len(lines), 1)
        self.assertIn("FIA", lines[0])

    def test_it_names_the_mcp_tools(self):
        for tool in ("search_fia", "describe_fia_grouping", "fia_estimate", "lcms_summary"):
            self.assertIn(tool, self.body)

    def test_it_carries_the_reporting_rules(self):
        for phrase in ("se_pct", "plots", "unreliable", "Total row", "0-plot", "LCMS"):
            self.assertIn(phrase, self.body)

    def test_every_attribute_number_it_names_exists(self):
        cited = {
            2: "Area of forest land",
            53000: "Aboveground carbon in live trees",
            10: "Aboveground biomass of live trees",
            574171: "Net merchantable bole wood volume of live trees",
            4: "Number of live trees",
        }
        for snum, words in cited.items():
            with self.subTest(snum=snum):
                self.assertIn(f"{snum} =", self.body)
                attr = fia.get_attribute(snum)
                self.assertIsNotNone(attr, f"no attribute {snum}")
                self.assertIn(words, attr["ATTRIBUTE_DESCR"])

    def test_every_grouping_label_it_names_exists(self):
        labels = set(fia.grouping_labels())
        cited = set(re.findall(r'(?:rselected|cselected)="([^"]+)"', self.body))
        cited |= set(re.findall(r'`"([A-Z][A-Za-z -]+)"`', self.body))
        cited -= {"FIADEF", "RPADEF"}
        self.assertGreaterEqual(len(cited), 8)
        for label in sorted(cited):
            with self.subTest(label=label):
                self.assertIn(label, labels)


if __name__ == "__main__":
    unittest.main()
