import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/reporting"))
import xor_location  # noqa: E402

REPORT = """<report-database><items>
 <item><category>'65/20'</category><values>
  <value>polygon: (101,201;101,210;110,210;110,201)</value></values></item>
 <item><category>'65/20'</category><values>
  <value>edge-pair: (135,210;145,210)|(135,220;145,220)</value></values></item>
</items></report-database>
"""


class XorLocationTest(unittest.TestCase):
    def test_differences_are_split_by_rotated_macro_footprint(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            lef = root / "ram.lef"
            lef.write_text(f"MACRO {xor_location.MACRO}\n  SIZE 20 BY 40 ;\n", "utf-8")
            report = root / "xor.xml"
            report.write_text(REPORT, encoding="utf-8")
            config = {"MACROS": {xor_location.MACRO: {
                "lef": [str(lef)],
                "instances": {"a": {"location": [100, 200], "orientation": "E"}},
            }}}
            inside, outside, _ = xor_location.locate(
                report, xor_location.macro_boxes(config)
            )
        # Rotated, the macro spans x 100..140: the second difference crosses it.
        self.assertEqual((inside, outside["65/20"]), (1, 1))


if __name__ == "__main__":
    unittest.main()
