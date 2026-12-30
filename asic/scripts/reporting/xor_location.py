#!/usr/bin/env python3
"""Show where Magic and KLayout stream-outs differ, relative to the SRAM macros.

Magic misreads SRAM-specific layers of the OpenRAM GDS, so the XOR checker is
waived (ERROR_ON_XOR_ERROR). The waiver only holds while every difference is
inside an SRAM footprint; this exits 1 when one is not.

usage: xor_location.py <run directory>
"""

import collections
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

MACRO = "sram_1rw1r_32_256_8_sky130"
ROTATED = {"E", "W", "FE", "FW", "R90", "R270", "MY90", "MX90"}
TOLERANCE_UM = 1.0


def macro_boxes(config: dict) -> list[tuple[float, float, float, float]]:
    macro = config["MACROS"][MACRO]
    lef = Path(macro["lef"][0]).read_text(encoding="utf-8")
    size = re.search(rf"MACRO {MACRO}.*?SIZE ([\d.]+) BY ([\d.]+)", lef, re.S)
    boxes = []
    for instance in macro["instances"].values():
        width, height = map(float, size.groups())
        if instance.get("orientation", "N") in ROTATED:
            width, height = height, width
        x, y = instance["location"]
        boxes.append((x - TOLERANCE_UM, y - TOLERANCE_UM,
                      x + width + TOLERANCE_UM, y + height + TOLERANCE_UM))
    return boxes


def locate(report: Path, boxes: list) -> tuple[int, collections.Counter, dict]:
    """(differences inside macros, outside count per layer, example boxes)."""
    inside = 0
    outside: collections.Counter = collections.Counter()
    examples = collections.defaultdict(list)
    for _, item in ET.iterparse(report):
        if item.tag != "item":
            continue
        layer = item.findtext("category", "").strip("'")
        for value in item.findall("values/value"):
            points = [
                tuple(map(float, pair))
                for pair in re.findall(r"(-?[\d.]+),(-?[\d.]+)", value.text or "")
            ]
            if not points:
                continue
            xs, ys = zip(*points)
            box = (min(xs), min(ys), max(xs), max(ys))
            if any(m[0] <= box[0] and m[1] <= box[1] and box[2] <= m[2]
                   and box[3] <= m[3] for m in boxes):
                inside += 1
            else:
                outside[layer] += 1
                if len(examples[layer]) < 3:
                    examples[layer].append(box)
        item.clear()
    return inside, outside, examples


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    run_dir = Path(sys.argv[1])
    reports = sorted(
        run_dir.glob("*-klayout-xor/xor.xml"),
        key=lambda path: int(path.parent.name.split("-")[0]),
    )
    if not reports:
        print(f"ERROR: no XOR report in {run_dir}; run 'make streamout'", file=sys.stderr)
        return 2
    config = json.loads((run_dir / "config.json").read_text(encoding="utf-8"))
    inside, outside, examples = locate(reports[-1], macro_boxes(config))
    print(f"XOR differences inside SRAM macros: {inside:,}")
    print(f"XOR differences outside SRAM macros: {sum(outside.values()):,}")
    for layer, count in outside.most_common():
        print(f"  layer {layer}: {count:,}, e.g. {examples[layer]}")
    return 1 if outside else 0


if __name__ == "__main__":
    raise SystemExit(main())
