#!/usr/bin/env python3
"""Summarize a LibreLane run directory: stages, timing, physical data, checks.

Writes <run>/report/summary.md and <run>/report/metrics.json and prints the
summary. Only the newest execution of each step is reported.
"""

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "flow"))
from stages import STAGES, STEP_DIR, Stage, StepRun, completion, step_runs  # noqa: E402

CORNERS_PREFIX = "__corner:"
UNCONSTRAINED = 1e30  # OpenSTA reports about 1e39 slack when no path is timed
WARNING_CODE = re.compile(r"\[(?:WARNING|ERROR) ([A-Z]{2,5}-\d{3,4})\]|%Warning-([A-Z0-9_]+)")

# Values each stage computes, as (label, metric key).
STAGE_RESULTS = {
    "lint": [("errors", "design__lint_error__count"),
             ("warnings", "design__lint_warning__count")],
    "synthesis": [("cells", "design__instance__count"),
                  ("check errors", "synthesis__check_error__count")],
    "pre_pnr": [("setup WS", "timing__setup__ws"), ("hold WS", "timing__hold__ws")],
    "floorplan": [("die µm²", "design__die__area"), ("core µm²", "design__core__area")],
    "padring": [("pad cells", "design__instance__count__padcells")],
    "macro_place": [("macros", "design__instance__count__macros"),
                    ("instances", "design__instance__count")],
    "pdn": [],
    "placement": [("util", "design__instance__utilization"),
                  ("setup WS", "timing__setup__ws"),
                  ("PDN violations", "design__power_grid_violation__count")],
    "cts": [("skew", "clock__skew__worst_setup"), ("setup WS", "timing__setup__ws"),
            ("hold WS", "timing__hold__ws")],
    "global_route": [("wirelength µm", "global_route__wirelength"),
                     ("antenna nets", "antenna__violating__nets"),
                     ("setup WS", "timing__setup__ws")],
    "detailed_route": [("DRC", "route__drc_errors"),
                       ("wirelength µm", "route__wirelength"),
                       ("antenna nets", "antenna__violating__nets")],
    "timing": [("setup WS", "timing__setup__ws"), ("hold WS", "timing__hold__ws"),
               ("IR drop V", "ir__drop__worst")],
    "streamout": [("XOR", "design__xor_difference__count")],
    "finishing": [("antenna", "klayout__antenna_error__count"),
                  ("density", "klayout__density_error__count")],
    "drc": [("Magic", "magic__drc_error__count"),
            ("KLayout", "klayout__drc_error__count")],
    "lvs": [("LVS errors", "design__lvs_error__count")],
    "signoff_checks": [],
}
# Stages that run static timing analysis, labelled by when the analysis ran. The
# Chip flow's last STA of the placement stage precedes its design repair step.
TIMING_STAGES = {
    "pre_pnr": "synthesis (no wires)",
    "placement": "global placement, before repair",
    "cts": "clock tree + timing repair",
    "global_route": "global routing",
    "timing": "extraction (signoff)",
}
# Only these analyse every corner; the STA between them updates nom_tt alone and
# leaves the other per-corner metrics unchanged.
ALL_CORNER_STAGES = ("pre_pnr", "timing")
# Checks that decide a stage's status. Earlier values of these are estimates: e.g.
# antenna violations after global routing are still repaired by detailed routing.
STAGE_GATES = {
    "lint": ("design__lint_error__count",),
    "synthesis": ("synthesis__check_error__count",),
    "detailed_route": ("route__drc_errors", "antenna__violating__nets"),
    "timing": ("timing__setup__ws", "timing__hold__ws"),
    "streamout": ("design__xor_difference__count",),
    "drc": ("magic__drc_error__count", "klayout__drc_error__count"),
    "lvs": ("design__lvs_error__count",),
}
TIMING_COLUMNS = [
    ("setup WS", "timing__setup__ws"), ("setup TNS", "timing__setup__tns"),
    ("setup vio", "timing__setup_vio__count"), ("hold WS", "timing__hold__ws"),
    ("hold vio", "timing__hold_vio__count"),
    ("max slew", "design__max_slew_violation__count"),
    ("max cap", "design__max_cap_violation__count"),
]
PHYSICAL = [
    ("Die area (µm²)", "design__die__area"),
    ("Core area (µm²)", "design__core__area"),
    ("Instances", "design__instance__count"),
    ("Standard-cell area (µm²)", "design__instance__area__stdcell"),
    ("Macro area (µm²)", "design__instance__area__macros"),
    ("Core utilization", "design__instance__utilization"),
    ("Flip-flops", "design__instance__count__class:sequential_cell"),
    ("Buffers", "design__instance__count__class:buffer"),
    ("Clock buffers", "design__instance__count__class:clock_buffer"),
    ("Antenna diodes", "design__instance__count__class:antenna_cell"),
    ("Routed wirelength (µm)", "route__wirelength"),
    ("Vias", "route__vias"),
    ("Total power (W)", "power__total"),
    ("Worst IR drop (V)", "ir__drop__worst"),
]
# (check, metric key, passes when) — "zero" for counts, "nonneg" for slack.
CHECKS = [
    ("Lint errors", "design__lint_error__count", "zero"),
    ("Synthesis check errors", "synthesis__check_error__count", "zero"),
    ("Power-grid violations", "design__power_grid_violation__count", "zero"),
    ("Routing DRC errors", "route__drc_errors", "zero"),
    ("Antenna violating nets", "antenna__violating__nets", "zero"),
    ("Disconnected pins (critical)", "design__critical_disconnected_pin__count", "zero"),
    ("Setup worst slack (ns)", "timing__setup__ws", "nonneg"),
    ("Hold worst slack (ns)", "timing__hold__ws", "nonneg"),
    ("Max slew violations", "design__max_slew_violation__count", "zero"),
    ("Max capacitance violations", "design__max_cap_violation__count", "zero"),
    ("Magic/KLayout XOR differences", "design__xor_difference__count", "zero"),
    ("Magic DRC errors", "magic__drc_error__count", "zero"),
    ("KLayout DRC errors", "klayout__drc_error__count", "zero"),
    ("LVS errors", "design__lvs_error__count", "zero"),
]


# Checks the configuration waives: metric key -> config variable set to false.
WAIVABLE = {
    "design__power_grid_violation__count": "ERROR_ON_PDN_VIOLATIONS",
    "design__xor_difference__count": "ERROR_ON_XOR_ERROR",
}


def load_json(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def metrics_of(run: StepRun) -> dict:
    state = load_json(run.state)
    return state.get("metrics", {}) if isinstance(state, dict) else {}


def fmt(value: object) -> str:
    if isinstance(value, str):
        try:
            value = float(value)
        except ValueError:
            return value
    if value is None:
        return "-"
    if abs(value) >= UNCONSTRAINED:
        return "unconstrained"
    if isinstance(value, int) or value == int(value):
        return f"{int(value):,}"
    return f"{value:,.3f}"


def passes(value: object, rule: str) -> bool:
    number = float(value)
    if rule == "zero":
        return number == 0
    return 0 <= number < UNCONSTRAINED


def parse_runtime(run: StepRun) -> float:
    path = run.path / "runtime.txt"
    if not path.is_file():
        return 0.0
    seconds = 0.0
    for part in path.read_text(encoding="utf-8").strip().split(":"):
        seconds = seconds * 60 + float(part)
    return seconds


def duration(seconds: float) -> str:
    minutes, rest = divmod(int(round(seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}h{minutes:02d}m"
    return f"{minutes}m{rest:02d}s" if minutes else f"{rest}s"


def table(header: list[str], rows: list[list[str]]) -> str:
    widths = [max(len(str(cell)) for cell in column) for column in zip(header, *rows)]
    def line(cells: list[str]) -> str:
        return "| " + " | ".join(str(c).ljust(w) for c, w in zip(cells, widths)) + " |"
    separator = "|" + "|".join("-" * (w + 2) for w in widths) + "|"
    return "\n".join([line(header), separator] + [line(row) for row in rows])


class Run:
    def __init__(self, run_dir: Path):
        self.dir = run_dir
        self.runs = step_runs(run_dir)
        self.done = completion(self.runs)
        self.latest = {step: runs[-1] for step, runs in self.runs.items()}
        self.newest = max(
            (run.ordinal for run in self.latest.values()), default=0
        )
        errors = run_dir / "error.log"
        self.error_log = errors.read_text(encoding="utf-8", errors="replace") \
            if errors.is_file() else ""
        config = load_json(run_dir / "config.json")
        self.waived = {
            key for key, variable in WAIVABLE.items()
            if isinstance(config, dict) and config.get(variable) is False
        }

    def step_status(self, run: StepRun) -> str:
        if run.completed:
            return "ok"
        # LibreLane writes no output state for a failed step or checker. The
        # newest step with no error logged since it started (when its input state
        # was written) is still running or was interrupted.
        started = run.path / "state_in.json"
        if run.ordinal == self.newest and (
            not self.error_log
            or not started.is_file()
            or (self.dir / "error.log").stat().st_mtime < started.stat().st_mtime
        ):
            return "running"
        return "failed"

    def stage_runs(self, stage: Stage) -> list[StepRun]:
        return [self.latest[step] for step in stage.steps if step in self.latest]

    def stage_metrics(self, stage: Stage) -> dict:
        completed = [run for run in self.stage_runs(stage) if run.completed]
        return metrics_of(max(completed, key=lambda run: run.ordinal)) if completed else {}

    def stage_status(self, stage: Stage) -> str:
        runs = self.stage_runs(stage)
        if not runs:
            return "not run"
        statuses = {self.step_status(run) for run in runs}
        if stage.name in self.done and self.done[stage.name][1]:
            return "out of date"
        if "running" in statuses:
            return "running"
        if "failed" in statuses:
            return "FAILED"
        if stage.name not in self.done:
            return "incomplete"
        metrics = self.stage_metrics(stage)
        for _, key, rule in CHECKS:
            if (key in STAGE_GATES.get(stage.name, ()) and key in metrics
                    and key not in self.waived and not passes(metrics[key], rule)):
                return "violations"
        return "done"

    def final_metrics(self) -> dict:
        completed = [run for run in self.latest.values() if run.completed]
        return metrics_of(max(completed, key=lambda run: run.ordinal)) if completed else {}

    def header(self) -> list[str]:
        lines = [f"# Run report: {self.dir.name}", "", f"Run directory: `{self.dir}`"]
        manifest = load_json(self.dir / "manifest.json")
        if isinstance(manifest, list) and manifest:
            entry = manifest[-1]
            config = load_json(self.dir / "config.json")
            fields = [
                ("Last invocation", entry.get("time")),
                ("Design commit", entry.get("design_commit")),
                ("Implementation commit", entry.get("repo_commit")),
                ("PDK", entry.get("pdk_version")),
                ("LibreLane image", entry.get("librelane_image")),
                ("Clock period (ns)", config.get("CLOCK_PERIOD")),
                ("Boot ROM image", entry.get("rom_image") or "none"),
                ("Overrides", entry.get("overrides") or "none"),
            ]
            lines += [""] + [f"- {name}: {value}" for name, value in fields]
        return lines

    def stage_table(self) -> str:
        rows = []
        for number, stage in enumerate(STAGES, 1):
            metrics = self.stage_metrics(stage)
            results = ", ".join(
                f"{label} {fmt(metrics[key])}" + (" (waived)" if key in self.waived else "")
                for label, key in STAGE_RESULTS[stage.name]
                if key in metrics
            )
            seconds = sum(parse_runtime(run) for run in self.stage_runs(stage))
            rows.append([
                str(number), stage.name, self.stage_status(stage),
                duration(seconds) if self.stage_runs(stage) else "-", results,
            ])
        return table(["#", "stage", "status", "time", "results"], rows)

    def checks_table(self) -> str:
        metrics = self.final_metrics()
        rows = []
        for name, key, rule in CHECKS:
            if key not in metrics:
                rows.append([name, "-", "not run"])
                continue
            verdict = "pass" if passes(metrics[key], rule) else "FAIL"
            if verdict == "FAIL" and key in self.waived:
                verdict = f"waived ({WAIVABLE[key]}=false)"
            rows.append([name, fmt(metrics[key]), verdict])
        return table(["check", "value", "result"], rows)

    def timing_tables(self) -> list[str]:
        rows = []
        all_corners = None
        for stage in STAGES:
            if stage.name not in TIMING_STAGES:
                continue
            metrics = self.stage_metrics(stage)
            if "timing__setup__ws" in metrics:
                rows.append([TIMING_STAGES[stage.name]] + [
                    fmt(metrics.get(key)) for _, key in TIMING_COLUMNS
                ])
                if stage.name in ALL_CORNER_STAGES:
                    all_corners = (TIMING_STAGES[stage.name], metrics)
        if not rows:
            return []
        sections = [
            "## Timing by stage (worst analyzed corner)", "",
            table(["analysis after"] + [label for label, _ in TIMING_COLUMNS], rows),
        ]
        if not all_corners:
            return sections
        stage_name, metrics = all_corners
        corners = sorted(
            key.split(CORNERS_PREFIX, 1)[1] for key in metrics
            if key.startswith("timing__setup__ws" + CORNERS_PREFIX)
        )
        corner_rows = [
            [corner] + [
                fmt(metrics.get(f"{key}{CORNERS_PREFIX}{corner}"))
                for _, key in TIMING_COLUMNS
            ]
            for corner in corners
        ]
        if corner_rows:
            sections += [
                "", f"## Timing by corner (after {stage_name})", "",
                table(["corner"] + [label for label, _ in TIMING_COLUMNS], corner_rows),
            ]
        return sections

    def physical_table(self) -> str:
        metrics = self.final_metrics()
        rows = [[name, fmt(metrics[key])] for name, key in PHYSICAL if key in metrics]
        return table(["quantity", "value"], rows) if rows else "No data yet."

    def warnings(self) -> list[str]:
        counts: Counter = Counter()
        for run in self.latest.values():
            for log in run.path.glob("*.log"):
                with log.open(encoding="utf-8", errors="replace") as lines:
                    for line in lines:
                        match = WARNING_CODE.search(line)
                        if match:
                            code = match.group(1) or match.group(2)
                            counts[(run.path.name, code)] += 1
        if not counts:
            return []
        rows = [
            [step, code, f"{count:,}"]
            for (step, code), count in counts.most_common(20)
        ]
        return ["## Most frequent tool warnings", "", table(["step", "code", "count"], rows)]

    def failures(self) -> list[str]:
        failed = sorted(
            (run for run in self.latest.values() if self.step_status(run) == "failed"),
            key=lambda run: run.ordinal,
        )
        if not failed:
            return []
        sections = ["## Failed steps", ""]
        for run in failed:
            sections.append(f"### {run.path.name}")
            logs = sorted(
                (p for p in run.path.glob("*.log")), key=lambda p: p.stat().st_size
            )
            if logs:
                lines = logs[-1].read_text(encoding="utf-8", errors="replace").splitlines()
                sections += ["", f"Last lines of `{logs[-1].name}`:", "", "```"]
                sections += [line[:200] for line in lines if line.strip()][-12:]
                sections += ["```", ""]
        if self.error_log:
            sections += ["### error.log (last lines)", "", "```"]
            sections += [line[:300] for line in self.error_log.splitlines()[-25:]]
            sections += ["```"]
        return sections

    def slowest(self) -> str:
        timed = sorted(self.latest.values(), key=parse_runtime, reverse=True)[:8]
        return table(
            ["step", "time"],
            [[run.path.name, duration(parse_runtime(run))] for run in timed],
        )

    def outputs(self) -> list[str]:
        final = self.dir / "final"
        if not final.is_dir():
            return []
        lines = ["## Final views", ""]
        for view in sorted(final.iterdir()):
            if view.is_dir():
                files = sorted(p.name for p in view.iterdir())[:3]
                lines.append(f"- `final/{view.name}/`: {', '.join(files)}")
        return lines

    def summary(self) -> str:
        parts = self.header()
        parts += ["", "## Stages", "", self.stage_table()]
        parts += ["", "## Signoff checks", "", self.checks_table()]
        for section in (self.timing_tables(), ["## Physical data", "", self.physical_table()],
                        self.failures(), self.warnings(),
                        ["## Slowest steps", "", self.slowest()], self.outputs()):
            if section:
                parts += [""] + section
        return "\n".join(parts) + "\n"

    def console(self) -> str:
        parts = self.header() + ["", self.stage_table(), "", self.checks_table()]
        failed = [
            run.path.name for run in self.latest.values()
            if self.step_status(run) == "failed"
        ]
        if failed:
            parts += ["", "Failed steps: " + ", ".join(sorted(failed))]
        return "\n".join(parts)


def newest_run(runs_dir: Path) -> Path | None:
    candidates = [
        path for path in runs_dir.iterdir()
        if path.is_dir() and any(STEP_DIR.match(child.name) for child in path.iterdir())
    ] if runs_dir.is_dir() else []
    return max(candidates, key=lambda path: path.stat().st_mtime, default=None)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("run_dir", type=Path, nargs="?")
    parser.add_argument("--runs-dir", type=Path, help="report the newest run here")
    parser.add_argument("--status", action="store_true", help="only the stage table")
    args = parser.parse_args(argv)

    run_dir = args.run_dir or (newest_run(args.runs_dir) if args.runs_dir else None)
    if not run_dir or not run_dir.is_dir():
        print(f"ERROR: no run found ({args.run_dir or args.runs_dir})", file=sys.stderr)
        return 1
    run = Run(run_dir.resolve())
    if args.status:
        print("\n".join([f"Run: {run.dir}", "", run.stage_table()]))
        return 0

    report_dir = run.dir / "report"
    report_dir.mkdir(exist_ok=True)
    (report_dir / "summary.md").write_text(run.summary(), encoding="utf-8")
    (report_dir / "metrics.json").write_text(
        json.dumps(run.final_metrics(), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print("\n" + run.console())
    print(f"\nFull report: {report_dir / 'summary.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
