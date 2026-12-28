import importlib.util
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/configuration/prepare_config.py"
spec = importlib.util.spec_from_file_location("prepare_config", SCRIPT)
assert spec is not None and spec.loader is not None
prepare_config = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prepare_config)


class PrepareConfigTest(unittest.TestCase):
    def test_selects_lef_from_requested_pdk_root(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            lef = root / "sky130A" / prepare_config.MACRO_LEF
            lef.parent.mkdir(parents=True)
            lef.touch()
            self.assertEqual(prepare_config.find_pdk_root(str(root)), lef)

    def test_missing_lef_is_an_error(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(FileNotFoundError, "Sky130 SRAM LEF not found"):
                prepare_config.find_pdk_root(directory)

    def test_normalizes_layer_spacing_variants(self):
        original = "LAYER m3 ;\nLAYER  m1 ;\nLAYER\tm4;\nLAYER met5 ;"
        result = prepare_config.LAYER_ALIAS.sub(
            lambda match: f"LAYER met{match.group(1)} ;", original
        )
        self.assertEqual(
            result, "LAYER met3 ;\nLAYER met1 ;\nLAYER met4 ;\nLAYER met5 ;"
        )

    def test_macro_obstructions_follow_placement_and_orientation(self):
        macro = {
            "instances": {
                "a": {"location": [100, 200], "orientation": "N"},
                "b": {"location": [1000, 2000], "orientation": "E"},
            }
        }
        lef = "MACRO ram\n  SIZE 40.5 BY 60 ;\nEND ram\n"
        width, height = prepare_config.macro_size(lef, "ram")
        self.assertEqual((width, height), (40.5, 60.0))
        obstructions = prepare_config.macro_obstructions(macro, width, height)
        self.assertEqual(
            obstructions,
            [
                ["met4", 103.0, 203.0, 137.5, 257.0],
                ["met5", 103.0, 203.0, 137.5, 257.0],
                ["met4", 1003.0, 2003.0, 1057.0, 2037.5],
                ["met5", 1003.0, 2003.0, 1057.0, 2037.5],
            ],
        )


if __name__ == "__main__":
    unittest.main()
