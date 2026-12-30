#!/usr/bin/env python3
"""Prepare a run-local LibreLane config and normalize the Sky130 SRAM LEF layers."""

import argparse
import json
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[3]
MACRO_NAME = "sram_1rw1r_32_256_8_sky130"
MACRO_LEF = "libs.ref/sky130_sram_macros/lef/sram_1rw1r_32_256_8_sky130.lef"
LAYER_ALIAS = re.compile(r"\bLAYER\s+m(\d+)\s*;")
MACRO_SIZE = re.compile(r"\bSIZE\s+([\d.]+)\s+BY\s+([\d.]+)\s*;")
# The macro's signal pins all lie within 0.4 um of its boundary, so signal routing
# is only blocked in the interior, away from the pins.
OBSTRUCTION_LAYERS = ("met4", "met5")
OBSTRUCTION_INSET_UM = 3.0
ROTATED_ORIENTATIONS = {"E", "W", "FE", "FW", "R90", "R270", "MY90", "MX90"}


def macro_size(lef_text: str, macro_name: str) -> tuple[float, float]:
    start = lef_text.index(f"MACRO {macro_name}")
    match = MACRO_SIZE.search(lef_text, start)
    if not match:
        raise ValueError(f"SIZE of {macro_name} not found in its LEF")
    return float(match.group(1)), float(match.group(2))


def macro_obstructions(macro: dict, width: float, height: float) -> list:
    """Routing obstructions over the interior of every placed macro instance.

    Signal routes over the SRAM collide with the macro power grid on met4/met5
    (detailed routing otherwise ends with shorts to VPWR/VGND), and the macro has
    no pins in its interior. The areas follow the instance placements, so
    moving a macro in config.json moves its obstruction.
    """
    obstructions = []
    for instance in macro.get("instances", {}).values():
        x, y = instance["location"]
        w, h = (
            (height, width)
            if instance.get("orientation", "N") in ROTATED_ORIENTATIONS
            else (width, height)
        )
        for layer in OBSTRUCTION_LAYERS:
            obstructions.append(
                [
                    layer,
                    round(x + OBSTRUCTION_INSET_UM, 3),
                    round(y + OBSTRUCTION_INSET_UM, 3),
                    round(x + w - OBSTRUCTION_INSET_UM, 3),
                    round(y + h - OBSTRUCTION_INSET_UM, 3),
                ]
            )
    return obstructions

def find_pdk_root(pdk_root: str) -> Path:
    root = Path(pdk_root).expanduser().resolve()
    candidate = root / "sky130A" / MACRO_LEF
    if not candidate.is_file():
        raise FileNotFoundError(f"Sky130 SRAM LEF not found: {candidate}")
    return candidate


def record_manifest(output_dir: Path, pdk_root: str, fields: list[str]) -> None:
    """Append what this invocation used to <run>/manifest.json."""

    def git(path: Path, *args: str) -> str:
        result = subprocess.run(
            ["git", "-C", str(path), *args], capture_output=True, text=True, check=False
        )
        return result.stdout.strip() if result.returncode == 0 else "unknown"

    def commit(path: Path) -> str:
        head = git(path, "rev-parse", "HEAD")
        changes = git(path, "status", "--porcelain", "--untracked-files=no")
        return f"{head} (modified)" if changes and changes != "unknown" else head

    sources = Path(pdk_root) / "sky130A" / "SOURCES"
    entry = {
        "time": datetime.now().astimezone().isoformat(timespec="seconds"),
        "repo_commit": commit(REPO_ROOT),
        "design_commit": commit(REPO_ROOT / "auriga"),
        "pdk_root": pdk_root,
        "pdk_version": sources.read_text(encoding="utf-8").strip()
        if sources.is_file() else "unknown",
    }
    entry.update(dict(field.split("=", 1) for field in fields))

    path = output_dir / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []
    path.write_text(json.dumps(manifest + [entry], indent=2) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument(
        "--pdk-root", required=True,
        help="PDK root containing sky130A; the same root is passed to LibreLane",
    )
    parser.add_argument(
        "--record", action="append", default=[], metavar="KEY=VALUE",
        help="extra field for the run manifest",
    )
    args = parser.parse_args()

    try:
        config = json.loads(args.config.read_text(encoding="utf-8"))
        source_lef = find_pdk_root(args.pdk_root)
        lef_text = source_lef.read_text(encoding="utf-8")
    except (OSError, json.JSONDecodeError, FileNotFoundError) as error:
        print(f"ERROR: cannot prepare ASIC configuration: {error}", file=sys.stderr)
        return 1

    normalized_lef, replacements = LAYER_ALIAS.subn(
        lambda match: f"LAYER met{match.group(1)} ;",
        lef_text,
    )
    if not replacements:
        print(
            f"ERROR: expected non-standard routing layers in {source_lef}",
            file=sys.stderr,
        )
        return 1
    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    normalized_lef_path = output_dir / "sram_1rw1r_32_256_8_sky130.lef"
    config_path = output_dir / "config.json"
    normalized_lef_path.write_text(normalized_lef, encoding="utf-8")

    macro = config.get("MACROS", {}).get(MACRO_NAME)
    if not isinstance(macro, dict):
        print(f"ERROR: missing MACROS.{MACRO_NAME} configuration", file=sys.stderr)
        return 1
    macro["lef"] = [str(normalized_lef_path)]
    try:
        width, height = macro_size(lef_text, MACRO_NAME)
    except ValueError as error:
        print(f"ERROR: cannot prepare ASIC configuration: {error}", file=sys.stderr)
        return 1
    config["ROUTING_OBSTRUCTIONS"] = (
        config.get("ROUTING_OBSTRUCTIONS") or []
    ) + macro_obstructions(macro, width, height)
    config_path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    record_manifest(output_dir, args.pdk_root, args.record)

    print(
        f"Prepared {config_path} with {replacements} SRAM pin layers mapped "
        f"to the Sky130 technology LEF naming and "
        f"{len(config['ROUTING_OBSTRUCTIONS'])} macro routing obstructions"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
