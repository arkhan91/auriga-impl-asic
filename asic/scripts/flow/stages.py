#!/usr/bin/env python3
"""Physical-design stages of the LibreLane Chip flow and their input states.

Each stage runs a contiguous range of LibreLane steps. Every step directory in a
run (``NN-<step-id>/``) keeps the design state it produced (``state_out.json``),
so a stage can be run or re-run on its own by starting from the state left by the
stage before it. LibreLane alone would instead start from the newest state of the
run, which is wrong when an earlier stage is repeated.

The step lists follow the Chip flow of LibreLane 3.0.17.
"""

import argparse
import re
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Stage:
    name: str
    title: str
    steps: tuple[str, ...]
    key: str  # step that must have completed for the next stage to start
    aliases: tuple[str, ...] = ()


STAGES = (
    Stage("lint", "RTL lint", (
        "Verilator.Lint", "Checker.LintTimingConstructs", "Checker.LintErrors",
        "Checker.LintWarnings",
    ), "Checker.LintErrors", ("rtl_lint",)),
    Stage("synthesis", "Logic synthesis", (
        "Yosys.JsonHeader", "Yosys.Synthesis", "Checker.YosysUnmappedCells",
        "Checker.YosysSynthChecks", "Checker.NetlistAssignStatements",
    ), "Yosys.Synthesis"),
    Stage("pre_pnr", "Pre-layout timing", (
        "OpenROAD.CheckSDCFiles", "OpenROAD.CheckMacroInstances",
        "OpenROAD.STAPrePNR",
    ), "OpenROAD.STAPrePNR"),
    Stage("floorplan", "Floorplan", (
        "OpenROAD.Floorplan", "OpenROAD.DumpRCValues",
        "Odb.CheckMacroAntennaProperties", "Odb.SetPowerConnections",
    ), "Odb.SetPowerConnections"),
    Stage("padring", "I/O pad ring", (
        "OpenROAD.PadRing",
    ), "OpenROAD.PadRing"),
    Stage("macro_place", "Macro placement and tap cells", (
        "Odb.ManualMacroPlacement", "OpenROAD.CutRows",
        "OpenROAD.TapEndcapInsertion",
    ), "OpenROAD.TapEndcapInsertion"),
    Stage("pdn", "Power distribution network", (
        "Odb.AddPDNObstructions", "OpenROAD.GeneratePDN",
        "Odb.RemovePDNObstructions", "Odb.AddRoutingObstructions",
    ), "Odb.AddRoutingObstructions"),
    Stage("placement", "Standard-cell placement", (
        "OpenROAD.GlobalPlacementSkipIO", "Odb.ApplyDEFTemplate",
        "OpenROAD.GlobalPlacement", "Odb.WriteVerilogHeader",
        "Checker.PowerGridViolations", "OpenROAD.STAMidPNR",
        "OpenROAD.RepairDesignPostGPL", "Odb.ManualGlobalPlacement",
        "OpenROAD.DetailedPlacement",
    ), "OpenROAD.DetailedPlacement"),
    Stage("cts", "Clock-tree synthesis", (
        "OpenROAD.CTS", "OpenROAD.STAMidPNR-1", "OpenROAD.ResizerTimingPostCTS",
        "OpenROAD.STAMidPNR-2",
    ), "OpenROAD.STAMidPNR-2"),
    Stage("global_route", "Global routing and antenna repair", (
        "OpenROAD.GlobalRouting", "OpenROAD.CheckAntennas",
        "OpenROAD.RepairDesignPostGRT", "Odb.DiodesOnPorts",
        "Odb.HeuristicDiodeInsertion", "OpenROAD.RepairAntennas",
        "OpenROAD.ResizerTimingPostGRT", "OpenROAD.STAMidPNR-3",
    ), "OpenROAD.GlobalRouting"),
    Stage("detailed_route", "Detailed routing", (
        "OpenROAD.DetailedRouting", "Odb.RemoveRoutingObstructions",
        "OpenROAD.CheckAntennas-1", "Checker.TrDRC",
        "Odb.ReportDisconnectedPins", "Checker.DisconnectedPins",
        "Odb.ReportWireLength", "Checker.WireLength",
    ), "OpenROAD.DetailedRouting", ("route",)),
    Stage("timing", "Fill, extraction, post-route timing, IR drop", (
        "OpenROAD.FillInsertion", "Odb.CellFrequencyTables", "OpenROAD.RCX",
        "OpenROAD.STAPostPNR", "OpenROAD.IRDropReport",
    ), "OpenROAD.STAPostPNR", ("post_route_timing",)),
    Stage("streamout", "GDS stream-out and XOR", (
        "Magic.StreamOut", "KLayout.StreamOut", "KLayout.Render", "KLayout.XOR",
        "Checker.XOR",
    ), "KLayout.StreamOut"),
    Stage("finishing", "Antenna check, seal ring, fill, density", (
        "KLayout.Antenna", "Checker.KLayoutAntenna", "KLayout.SealRing",
        "KLayout.Filler", "KLayout.Density", "Checker.KLayoutDensity",
    ), "KLayout.Filler"),
    Stage("drc", "Design-rule checks", (
        "Magic.DRC", "KLayout.DRC", "Checker.MagicDRC", "Checker.KLayoutDRC",
    ), "KLayout.DRC"),
    Stage("lvs", "Layout versus schematic", (
        "Magic.SpiceExtraction", "Checker.IllegalOverlap", "Netgen.LVS",
        "Checker.LVS",
    ), "Netgen.LVS"),
    Stage("signoff_checks", "Final timing and electrical gates", (
        "Yosys.EQY", "Checker.SetupViolations", "Checker.HoldViolations",
        "Checker.MaxSlewViolations", "Checker.MaxCapViolations",
        "Misc.ReportManufacturability",
    ), "Misc.ReportManufacturability"),
)

FLOW_STEPS = tuple(step for stage in STAGES for step in stage.steps)
STEP_DIR = re.compile(r"^(\d+)-(.+)$")


class StageError(Exception):
    pass


@dataclass(frozen=True)
class StepRun:
    ordinal: int
    path: Path

    @property
    def state(self) -> Path:
        return self.path / "state_out.json"

    @property
    def completed(self) -> bool:
        return self.state.is_file()


def find_stage(name: str) -> Stage:
    for stage in STAGES:
        if name == stage.name or name in stage.aliases:
            return stage
    names = ", ".join(stage.name for stage in STAGES)
    raise StageError(f"unknown stage {name!r}; stages are: {names}")


def slug(step_id: str) -> str:
    return step_id.lower().replace(".", "-")


def step_runs(run_dir: Path) -> dict[str, list[StepRun]]:
    """All executions of each step in a run directory, oldest first."""
    known = {slug(step): step for step in FLOW_STEPS}
    runs: dict[str, list[StepRun]] = {}
    if run_dir.is_dir():
        for entry in run_dir.iterdir():
            match = STEP_DIR.match(entry.name)
            if match and entry.is_dir() and match.group(2) in known:
                runs.setdefault(known[match.group(2)], []).append(
                    StepRun(int(match.group(1)), entry)
                )
    for executions in runs.values():
        executions.sort(key=lambda run: run.ordinal)
    return runs


def latest_completed(runs: dict[str, list[StepRun]], step: str) -> StepRun | None:
    completed = [run for run in runs.get(step, []) if run.completed]
    return completed[-1] if completed else None


def completion(runs: dict[str, list[StepRun]]) -> dict[str, tuple[int, bool]]:
    """For each stage whose key step completed: (ordinal, stale).

    A stage is stale when an earlier stage was run again after it, or an earlier
    stage did not complete, so its result does not derive from the current design.
    """
    result = {}
    newest_upstream = 0
    broken = False
    for stage in STAGES:
        key_runs = runs.get(stage.key, [])
        if not key_runs or not key_runs[-1].completed:
            broken = True
            continue
        ordinal = key_runs[-1].ordinal
        stale = broken or ordinal < newest_upstream
        result[stage.name] = (ordinal, stale)
        broken = stale
        newest_upstream = max(newest_upstream, ordinal)
    return result


def input_state(run_dir: Path, stage: Stage) -> Path | None:
    """The state a stage starts from, or None for the first stage."""
    index = STAGES.index(stage)
    if index == 0:
        return None
    previous = STAGES[index - 1]
    runs = step_runs(run_dir)
    done = completion(runs)
    for candidate in STAGES[:index]:
        if candidate.name not in done or done[candidate.name][1]:
            reason = "is out of date" if candidate.name in done else "has not completed"
            raise StageError(
                f"cannot run {stage.name!r}: stage {candidate.name!r} {reason} in "
                f"{run_dir}; run 'make {candidate.name} RUN_TAG={run_dir.name}' first"
            )
    key_ordinal = done[previous.name][0]
    candidates = [
        run
        for step in previous.steps
        for run in runs.get(step, [])
        if run.completed and run.ordinal >= key_ordinal
    ]
    return max(candidates, key=lambda run: run.ordinal).state


def state_before(run_dir: Path, step_id: str) -> Path | None:
    """The newest state of the closest completed step that precedes step_id."""
    matches = [step for step in FLOW_STEPS if step.lower() == step_id.lower()]
    if not matches:
        raise StageError(f"unknown step {step_id!r}")
    index = FLOW_STEPS.index(matches[0])
    runs = step_runs(run_dir)
    for step in reversed(FLOW_STEPS[:index]):
        run = latest_completed(runs, step)
        if run:
            return run.state
    if index:
        raise StageError(f"no completed step before {step_id} in {run_dir}")
    return None


def librelane_args(first: str, last: str, state: Path | None) -> str:
    args = ["--from", first, "--to", last]
    if state:
        args += ["--with-initial-state", str(state)]
    return " ".join(args)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="list the stages and their LibreLane steps")
    stage_cmd = commands.add_parser("args", help="LibreLane arguments for one stage")
    stage_cmd.add_argument("stage")
    stage_cmd.add_argument("--run-dir", type=Path, required=True)
    stage_cmd.add_argument("--state", type=Path, help="start from this state_out.json")
    upto_cmd = commands.add_parser("upto", help="arguments to run from lint to a stage")
    upto_cmd.add_argument("stage")
    range_cmd = commands.add_parser("range", help="arguments for a step range")
    range_cmd.add_argument("--from", dest="first", required=True)
    range_cmd.add_argument("--to", dest="last", required=True)
    range_cmd.add_argument("--run-dir", type=Path, required=True)
    args = parser.parse_args(argv)

    try:
        if args.command == "list":
            for number, stage in enumerate(STAGES, 1):
                print(f"{number:2}. {stage.name:15} {stage.title}")
                print(f"    {stage.steps[0]} .. {stage.steps[-1]}")
        elif args.command == "args":
            stage = find_stage(args.stage)
            if args.state:
                if not args.state.is_file():
                    raise StageError(f"state file not found: {args.state}")
                state = args.state.resolve()
            else:
                state = input_state(args.run_dir.resolve(), stage)
            print(librelane_args(stage.steps[0], stage.steps[-1], state))
        elif args.command == "upto":
            print(f"--to {find_stage(args.stage).steps[-1]}")
        else:
            state = state_before(args.run_dir.resolve(), args.first)
            print(librelane_args(args.first, args.last, state))
    except StageError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
