import json
import sys
import tempfile
import unittest
from pathlib import Path

ASIC = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ASIC / "scripts/flow"), str(ASIC / "scripts/reporting")]
import report  # noqa: E402
import stages  # noqa: E402


class RunDir:
    """A run directory holding only step directories and their output states."""

    def __init__(self, path: Path):
        self.path = path
        self.ordinal = 0

    def step(self, step_id: str, completed: bool = True) -> Path:
        self.ordinal += 1
        directory = self.path / f"{self.ordinal:02d}-{stages.slug(step_id)}"
        directory.mkdir()
        if completed:
            (directory / "state_out.json").write_text("{}", encoding="utf-8")
        return directory / "state_out.json"

    def run(self, name: str) -> Path:
        for step_id in stages.find_stage(name).steps:
            state = self.step(step_id)
        return state


class StageStateTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.run_dir = RunDir(Path(temporary.name))

    def state_for(self, name: str) -> Path:
        return stages.input_state(self.run_dir.path, stages.find_stage(name))

    def test_first_stage_needs_no_state(self):
        self.assertIsNone(self.state_for("lint"))

    def test_rerun_of_a_stage_starts_from_the_stage_before_it(self):
        self.run_dir.run("lint")
        synthesis = self.run_dir.run("synthesis")
        self.run_dir.run("pre_pnr")
        self.assertEqual(self.state_for("pre_pnr"), synthesis)

    def test_missing_previous_stage_is_reported(self):
        self.run_dir.run("lint")
        with self.assertRaisesRegex(stages.StageError, "make synthesis"):
            self.state_for("pre_pnr")

    def test_failed_key_step_blocks_the_next_stage(self):
        self.run_dir.run("lint")
        self.run_dir.step("Yosys.JsonHeader")
        self.run_dir.step("Yosys.Synthesis", completed=False)
        with self.assertRaisesRegex(stages.StageError, "'synthesis' has not completed"):
            self.state_for("pre_pnr")

    def test_rerunning_an_earlier_stage_makes_later_results_stale(self):
        for name in ("lint", "synthesis", "pre_pnr", "floorplan"):
            self.run_dir.run(name)
        synthesis = self.run_dir.run("synthesis")
        self.assertEqual(self.state_for("pre_pnr"), synthesis)
        with self.assertRaisesRegex(stages.StageError, "'pre_pnr' is out of date"):
            self.state_for("floorplan")

    def test_resume_uses_the_state_preceding_the_step(self):
        self.run_dir.run("lint")
        self.run_dir.step("Yosys.JsonHeader")
        header = self.run_dir.step("Yosys.JsonHeader")
        self.run_dir.step("Yosys.Synthesis")
        self.assertEqual(
            stages.state_before(self.run_dir.path, "Yosys.Synthesis"), header
        )

    def test_report_marks_failed_checker_and_stale_stage(self):
        self.run_dir.run("lint")
        self.run_dir.run("synthesis")
        self.run_dir.step("OpenROAD.CheckSDCFiles", completed=False)
        (self.run_dir.path / "error.log").write_text("error\n", encoding="utf-8")
        self.run_dir.run("lint")
        run = report.Run(self.run_dir.path)
        status = {
            name: run.stage_status(stages.find_stage(name))
            for name in ("lint", "synthesis", "pre_pnr", "floorplan")
        }
        self.assertEqual(status, {
            "lint": "done", "synthesis": "out of date",
            "pre_pnr": "FAILED", "floorplan": "not run",
        })
    def test_report_ignores_waived_checks_and_stale_corners(self):
        def metrics(state: Path, **values):
            state.write_text(json.dumps({"metrics": values}), encoding="utf-8")

        corner = "timing__setup__ws__corner:nom_ss_100C_1v60"
        for name in ("lint", "synthesis"):
            self.run_dir.run(name)
        metrics(self.run_dir.run("pre_pnr"),
                **{"timing__setup__ws": -9, corner: -9})
        metrics(self.run_dir.run("cts"),
                **{"timing__setup__ws": 4, corner: -9})
        metrics(self.run_dir.run("lvs"), design__lvs_error__count=0,
                design__power_grid_violation__count=5)
        (self.run_dir.path / "config.json").write_text(
            '{"ERROR_ON_PDN_VIOLATIONS": false}', encoding="utf-8"
        )
        run = report.Run(self.run_dir.path)
        self.assertIn("waived", run.checks_table())
        timing = "\n".join(run.timing_tables())
        self.assertIn("Timing by corner (after synthesis (no wires))", timing)


if __name__ == "__main__":
    unittest.main()
