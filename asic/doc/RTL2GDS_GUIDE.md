# Auriga RTL-to-GDS guide (step by step)

This guide walks through every step of the Auriga ASIC flow in `asic/`, from a
fresh checkout to GDS and signoff checks. Each step lists what it does, the
command, where the results are, how to decide whether it passed, and what the
reference run in this repository actually reported.

> **Status of the reference run.** The flow runs from RTL to detailed routing but
> has not completed it. In the reference run the `OpenROAD.DetailedRouting`
> step stopped with an unexpected error during its antenna-repair loop (cause not
> determined). The last routing pass had 48 DRC violations and 56 antenna net
> violations (see [Step 12](#step-12--antenna-checks-and-repair) and
> [Step 13](#step-13--detailed-routing)), so the steps after it (parasitics,
> post-route STA, IR drop, stream-out, DRC, LVS, XOR) have **not** been run. The
> design is **not** signed off. Sections marked
> *Observed* state what was measured; sections marked *Not yet verified* state
> what remains. Do not quote this flow as a manufacturable result.

Contents

1. [Flow map](#flow-map)
2. [Step 0 – Environment](#step-0--environment)
3. [Step 1 – Configuration and unit tests](#step-1--configuration-and-unit-tests)
4. [Step 2 – RTL verification](#step-2--rtl-verification)
5. [Step 3 – Lint](#step-3--lint)
6. [Step 4 – Synthesis](#step-4--synthesis)
7. [Step 5 – Pre-layout timing](#step-5--pre-layout-timing)
8. [Step 6 – Floorplan and macro placement](#step-6--floorplan-and-macro-placement)
9. [Step 7 – Pad ring](#step-7--pad-ring)
10. [Step 8 – Power distribution network](#step-8--power-distribution-network)
11. [Step 9 – Placement](#step-9--placement)
12. [Step 10 – Clock tree](#step-10--clock-tree)
13. [Step 11 – Global routing](#step-11--global-routing)
14. [Step 12 – Antenna checks and repair](#step-12--antenna-checks-and-repair)
15. [Step 13 – Detailed routing](#step-13--detailed-routing)
16. [Step 14 – Parasitics, timing and IR drop](#step-14--parasitics-timing-and-ir-drop)
17. [Step 15 – Stream-out, DRC, XOR, LVS](#step-15--stream-out-drc-xor-lvs)
18. [Step 16 – Review and archive](#step-16--review-and-archive)
19. [Resuming and re-running](#resuming-and-re-running)
20. [Problems found and their causes](#problems-found-and-their-causes)

## Flow map

| # | Step | Make target | LibreLane step(s) / checkpoint | Gate |
|---|---|---|---|---|
| 1 | Config and unit tests | `check-config`, `test` | – | inputs exist, tests pass |
| 2 | RTL verification | `sim`, `sim-all` | – | firmware tests pass |
| 3 | Lint | `rtl_lint` / `lint` | `Verilator.Lint` … `Checker.LintWarnings` | 0 errors |
| 4 | Synthesis | `synthesis` / `synth` | `Yosys.Synthesis`, `Checker.YosysSynthChecks` | 0 check errors |
| 5 | Pre-layout STA | `pre_pnr` | `OpenROAD.STAPrePNR` | review |
| 6 | Floorplan, macros | `floorplan`, `macro_place` | `OpenROAD.Floorplan`, `Odb.ManualMacroPlacement` | macros placed |
| 7 | Pad ring | `padring` | `OpenROAD.PadRing` | supply-mapping guard passes |
| 8 | PDN | `pdn` | `OpenROAD.GeneratePDN`, `Checker.PowerGridViolations` | see step |
| 9 | Placement | `placement` | `OpenROAD.GlobalPlacement`, `OpenROAD.DetailedPlacement` | legal placement |
| 10 | CTS | `cts` | `OpenROAD.CTS` | review |
| 11 | Global routing | `global_route` | `OpenROAD.GlobalRouting` | no overflow |
| 12 | Antenna | – | `OpenROAD.CheckAntennas`, `RepairAntennas` | none left |
| 13 | Detailed routing | `detailed_route` | `OpenROAD.DetailedRouting`, `Checker.TrDRC` | 0 violations |
| 14 | RCX, STA, IR drop | `timing` | `OpenROAD.RCX`, `OpenROAD.STAPostPNR`, `OpenROAD.IRDropReport` | no violations |
| 15 | GDS, DRC, XOR, LVS | `signoff` | stream-out, DRC, `KLayout.XOR`, `Netgen.LVS` | all clean |
| 16 | Archive | – | – | checklist |

`make -C asic help` prints the targets. `make -C asic signoff` (alias of
`rtl2gds` and `run`) runs the whole sequence in one command.

## Step 0 – Environment

**What you need**

- Linux (Ubuntu 22.04+) or WSL2. Native Windows is not supported.
- Docker (the flow runs tools inside `ghcr.io/librelane/librelane:3.0.17`).
- LibreLane 3.0.17 on the host (`python3 -m librelane`), or Docker alone; the
  Makefile falls back to `docker run` when `librelane` is not installed.
- The Sky130A PDK at **`/usr/local/share/pdk`** (override with `PDK_ROOT=`). It
  must contain `sky130A/` with the standard-cell, `sky130_fd_io`
  (pad cells) and `sky130_sram_macros` views.
- The design repository checked out at `auriga-impl/auriga` (submodule).
- For RTL simulation: Verilator and a RISC-V GCC toolchain.

**Setup**

```sh
git submodule update --init                 # design repository at ./auriga
export PATH="$HOME/.local/bin:$PATH"        # if LibreLane was installed with pipx
ls /usr/local/share/pdk/sky130A/libs.ref    # PDK present?
docker image ls ghcr.io/librelane/librelane # tool image present?
```

**Why one PDK root.** The Makefile passes `PDK_ROOT` to LibreLane
(`--manual-pdk --pdk-root`) *and* reads the SRAM LEF from the same root. Mixing
a LEF from one PDK revision with views from another gives inconsistent layers.
Do not point the flow at the Ciel cache.

**Pass criteria:** the commands above succeed. *Observed:* LibreLane v3.0.17,
OpenROAD 2026-02-17 and the PDK at `/usr/local/share/pdk` were used.

## Step 1 – Configuration and unit tests

```sh
make -C asic check-config   # inputs, filelist, pin order, SDC clock period
make -C asic test           # unit tests: config preparation and pad-ring guard
```

`check-config` verifies that every `dir::` path in `config.json` exists, that
`VERILOG_FILES` equals the filelist `auriga_asic.f` (fix with
`make -C asic sync-filelist`), that every top-level pin appears once in
`constraints/pin_order.cfg`, and that `CLOCK_PERIOD` matches the SDC.

`test` runs two host-side tests that need neither the PDK nor Docker:

- `tests/test_prepare_config.py` – PDK-root LEF lookup, layer-alias
  normalization, and the macro routing-obstruction generator.
- `tests/padring_connectivity.test.tcl` – the pad-ring hook passes the
  rotation to `make_io_sites`, accepts a correctly connected ring, and rejects
  unconnected or wrongly connected corner/filler supply pins.

**Run setup (done automatically by every flow target).**
`scripts/configuration/prepare_config.py` writes `runs/<RUN_TAG>/config.json`:
it normalizes the SRAM LEF (the PDK file names routing layers `m1…m4`; the
technology LEF uses `met1…met4`) and adds `ROUTING_OBSTRUCTIONS` over each macro
interior (see [Step 13](#step-13--detailed-routing)). The PDK files are never
modified.

**Pass criteria:** both commands exit 0. *Observed:* 46 RTL files, 36 pins
assigned; 4 Python tests and the Tcl test pass.

## Step 2 – RTL verification

Verify the RTL before physical implementation.

```sh
make -C asic sim        # ASIC top with behavioral pads, SoC smoke firmware
make -C asic sim-all    # all system Verilator tests of the design repository
```

For the SPI block (changed in this flow, see
[Problems](#problems-found-and-their-causes)) use its UVM environment:

```sh
make -C auriga/hw/peripherals/spi/verify/dv test BUILD_JOBS=2
```

**Pass criteria:** simulations finish without errors. *Observed:* the SPI
master/slave UVM smoke test reported 0 UVM errors and 0 fatals (module-level
result only; it does not prove SoC-level behavior).

## Step 3 – Lint

```sh
make -C asic rtl_lint RUN_TAG=bringup
```

Runs Verilator lint and the timing-construct, error and warning checkers.

**Results:** `runs/bringup/01-verilator-lint/` … `04-checker-lintwarnings/`.

**Pass criteria:** zero lint errors; review warnings.
*Observed:* 0 errors, 295 warnings (not individually reviewed).

## Step 4 – Synthesis

```sh
make -C asic synthesis RUN_TAG=bringup
```

Slang elaborates the SystemVerilog, Yosys maps it to `sky130_fd_sc_hd`, and the
checkers look for unmapped cells and undriven or multiply driven wires. The SRAM
and pad cells are black boxes (`macros/*_blackbox.v`).

**Results:** `06-yosys-synthesis/` (`reports/stat.json`, `reports/pre_synth_chk.rpt`,
`yosys-synthesis.log`, the netlist `*.nl.v`).

**Pass criteria:** `Checker.YosysSynthChecks` reports 0 errors; every SRAM
instance appears in the netlist as `sram_1rw1r_32_256_8_sky130`.
*Observed:* 0 check problems; 8 SRAM macros (4 RAM, 4 TCM); about 480,000 µm² of
standard-cell area.

The SPI engine initially failed this step: its unused slave logic drove an output
that was undriven when the engine is a master. The outputs are now generated per
mode, so the unused slave signals are no longer elaborated for the master.

## Step 5 – Pre-layout timing

```sh
make -C asic pre_pnr RUN_TAG=bringup
```

Checks the SDC and macro instances, then runs STA on the synthesized netlist
(wire load ignored). **Results:** `12-openroad-staprepnr/`.

**Pass criteria:** no unconstrained or failing paths at the nominal corner.
Timing at this point is optimistic. *Observed:* completed; constraints are
bring-up placeholders (`constraints/auriga.sdc`).

## Step 6 – Floorplan and macro placement

```sh
make -C asic floorplan RUN_TAG=bringup      # through Odb.ManualMacroPlacement
```

Creates the 2300 × 2300 µm die and the 260–2040 µm core, then places the eight
SRAM macros at the coordinates in `config.json` → `MACROS`. Macro instance names
must match the synthesized netlist hierarchy
(`u_chip.u_soc.u_memory.u_main_ram.gen_ram.u_array.gen_bank[N].u_macro`, and
`…u_tcm.u_tcm.gen_ram…`). A mismatch silently leaves macros unplaced, so check
the log line.

**Results:** `13-openroad-floorplan/`, `18-odb-manualmacroplacement/`.

**Pass criteria:** `Successfully placed 8 instances.` in
`odb-manualmacroplacement.log`; macros inside the core and not overlapping
(each is 376.48 × 446.235 µm; the configured pitch leaves 73.5 µm between
columns and 154 µm between rows). *Observed:* 8 of 8 placed.

## Step 7 – Pad ring

```sh
make -C asic padring RUN_TAG=bringup
```

Places the Sky130 EF I/O cells, corners and bus-slice fillers according to
`PAD_NORTH/EAST/SOUTH/WEST`. `scripts/padring/pad_cfg.tcl` customizes the
LibreLane script:

1. **Rotation.** The cells have their core-side signal pins at local `y = 0`
   and the bond pad at the far end. OpenROAD's default row orientation puts
   `y = 0` at the die edge, i.e. upside down. The Sky130 PDK's LibreLane pad
   library requests `R180` for rows and corners; this LibreLane release ignores
   those variables, so the hook passes
   `-rotation_horizontal/-vertical/-corner R180` to `make_io_sites`.
2. **Supply mapping.** Corners and fillers get the same domain mapping as the RTL
   pad cells (`VCCD/VCCHIB → VPWR`, `VSSD → VGND`, `VDDIO/VDDIO_Q/VSWITCH →
   vddio`, `VSSIO/VSSIO_Q → vssio`, `VDDA → vdda`, `VSSA → vssa`).
3. **Guard.** After abutment the hook checks every corner/filler supply pin and
   stops the stage if one is missing or on the wrong net.

**Results:** `17-openroad-padring/` (`openroad-padring.log`, DEF/ODB).

**Pass criteria:** no `PAD-0002` (touching pins on different nets) and no
"Pad-ring supply mapping is invalid" error. Spot-check orientations in the DEF:
the corners should be `N` (north-east), `FN` (north-west), `FS` (south-east) and
`S` (south-west), and the bus slices should start 6.035 µm outward of the
corner's inner edge (the corner is 204 µm tall, a slice 197.965 µm).
*Observed:* passes with the rotation; without it the corner `VSSIO` pin touched a
`VCCHIB` pin on `VPWR`.

*Not yet verified:* ESD, package bond map, and the multi-domain ring have not been
qualified; this is only a physical bring-up of the ring.

## Step 8 – Power distribution network

```sh
make -C asic pdn RUN_TAG=bringup
```

`pdn_cfg.tcl` delegates to LibreLane's Sky130 PDN: core ring (met4/met5)
connected to the VCCD/VSSD pads, standard-cell followpin rails (met1), met4/met5
stripes, and a macro grid over each SRAM. Only the core supply
(`VPWR`/`VGND`) is distributed in the core; the I/O and analog rails
(`vddio`, `vssio`, `vdda`, `vssa`) exist only in the pad ring, where the bus
slices carry them by abutment.

**Results:** `22-openroad-generatepdn/` (`openroad-generatepdn.log`,
`VPWR-grid-errors.rpt`, `VGND-grid-errors.rpt`), `29-checker-powergridviolations/`.

**Pass criteria (what a clean result looks like):** `PSM-0040 All shapes on net
... are connected` for `VPWR` and `VGND`.

**Observed — and why the check is waived.** OpenROAD PSM reports millions of
unconnected shapes and the flow records
`Checker.PowerGridViolations` as a deferred error. The cause is understood but
the PDN is **not** independently proven:

- PSM walks the grid from one start node and flags everything not reachable. The
  OpenRAM SRAM LEF exposes `vdd`/`gnd` as tens of thousands of separate met3
  rectangles in total (about 3,500 of them reported unconnected across the eight
  macros), which PSM can never join. A minimal stripes-plus-ring grid without
  macros and pads **does** pass PSM; adding the macros makes it fail.
- With the pad ring upside down the core grid was also genuinely cut off from the
  pads. That cause is fixed by the rotation in Step 7.
- Because PSM cannot validate this design, `config.json` sets
  `ERROR_ON_PDN_VIOLATIONS: false`. **LVS is then the only proof of power
  connectivity** (Step 15). Remove the waiver if the PDK provides a macro view
  with connected power pins.

## Step 9 – Placement

```sh
make -C asic placement RUN_TAG=bringup
```

Cuts rows around the macros, inserts tap and endcap cells, runs global placement
(with and without I/O), timing repair, and detailed placement.

**Results:** `19-openroad-cutrows/`, `20-…tapendcap…`, `27-openroad-globalplacement/`,
`33-openroad-detailedplacement/`.

**Pass criteria:** legal placement (no overlap), utilization sensible.
*Observed:* completed; about 57,000 standard cells.

## Step 10 – Clock tree

```sh
make -C asic cts RUN_TAG=bringup
```

Builds the clock tree for `clk_pad_io` and repairs timing afterwards.
**Results:** `34-openroad-cts/`, `36-…resizertimingpostcts/`.

**Pass criteria:** clock skew within the budget; no new setup/hold failures.
*Observed:* completed; skew and slack were not reviewed against a target.

## Step 11 – Global routing

```sh
make -C asic global_route RUN_TAG=bringup
```

**Results:** `38-openroad-globalrouting/`.

**Pass criteria:** no `GRT-0116` overflow error. *Observed:* completed without an
overflow error.

## Step 12 – Antenna checks and repair

Runs as part of the full flow (`OpenROAD.CheckAntennas`, `Odb.DiodesOnPorts`,
`OpenROAD.RepairAntennas`).

**Pass criteria:** no antenna violations remain after repair.
*Observed:* the first check found 245 net / 326 pin violations. Detailed routing
runs the repair in a loop (`repair_antennas` with `sky130_fd_sc_hd__diode_2`, then
re-routes). After iteration 1, 56 net / 91 pin violations remained, and
`GRT-0243 Unable to repair antennas on net with diodes` was logged. The step then
stopped with an unexpected error in iteration 2 before writing its results, so no
final antenna result exists. Re-run it, check available memory (peak resident
memory was 6 GiB) and read `openroad-detailedrouting.log` for the cause.

## Step 13 – Detailed routing

```sh
make -C asic detailed_route RUN_TAG=bringup
```

**Results:** `43-openroad-detailedrouting/` (`openroad-detailedrouting.log`,
`auriga_asic_wrapper.drc`).

**Pass criteria:** the router ends with 0 violations and `Checker.TrDRC` passes.

**Observed.** The first routing pass ended with 25 violations; after the antenna
repair re-route the last pass had 48 (metal spacing and shorts on met4/met5), and
the step then stopped with an error (see Step 12). The violations are located inside
the SRAM footprints. The cause: the SRAM
LEF has no met4 obstruction, so signals were routed over the macro on the same
layers as the macro's PDN stripes. All SRAM signal pins lie within 0.4 µm of the
macro boundary, so the interior can be blocked.

**Fix in place, not yet confirmed by a run.** `prepare_config.py` adds
`ROUTING_OBSTRUCTIONS` on met4 and met5 over every macro, inset 3 µm from its
boundary. They follow the placements in `config.json`, so moving a macro moves its
obstruction. Re-run from `Odb.AddRoutingObstructions` and expect the `.drc` file to
be empty. The router also prints `DRT-0418/0419` for SRAM pins it cannot place on
the track grid (0.3 µm square pins off the 0.68/0.92 µm grids); if violations
remain, inspect those nets first.

## Step 14 – Parasitics, timing and IR drop

```sh
make -C asic timing RUN_TAG=bringup      # alias post_route_timing
```

`timing` stops at `OpenROAD.STAPostPNR`, which runs after `OpenROAD.RCX` has
extracted nominal/min/max parasitics. (An earlier `timing` target stopped at the
first `OpenROAD.STAMidPNR`, which runs *before* routing.) The full flow also runs
`OpenROAD.IRDropReport`.

**Results:** `*-openroad-rcx/`, `*-openroad-stapostpnr/` (per-corner reports),
`*-openroad-irdropreport/`.

**Pass criteria:** setup and hold WNS ≥ 0 at all nine corners
(`nom/min/max × tt/ss/ff`), no max-slew/max-cap violations, IR drop within budget.
Macro libraries exist only for TT/SS/FF at 25 °C, so the macro timing is
approximate at other corners.
*Not yet verified* – this step was not reached on a clean database.

## Step 15 – Stream-out, DRC, XOR, LVS

```sh
make -C asic signoff RUN_TAG=bringup
```

Runs everything above plus:

| Check | Meaning of a pass |
|---|---|
| Magic and KLayout stream-out | both GDS files written |
| `KLayout.XOR` + checker | Magic and KLayout GDS identical |
| Magic and KLayout DRC + checkers | 0 violations |
| `Netgen.LVS` + checker | layout netlist equals the powered netlist |
| setup/hold/slew/cap checkers | none |

**LVS is mandatory here** because the PDN check is waived (Step 8). It confirms
that the core ring reaches the VCCD/VSSD pads, that the macro power pins are tied
to the grid, and that no supply nets are shorted. The pad cells are compared using
`sky130_ef_io.cdl` (set by the PDK pad library as `PAD_CDLS`).

**Pass criteria:** every checker above passes, then `Flow complete.` with no
deferred errors other than the documented PDN waiver.
*Not yet verified* – not reached.

## Step 16 – Review and archive

Before calling a run a release candidate, record and keep:

- [ ] Design commit (`git -C auriga rev-parse HEAD`) and this repository's commit.
- [ ] `runs/<RUN_TAG>/` complete (config, `resolved.json`, logs, `final/`).
- [ ] LibreLane, OpenROAD and PDK versions (`/usr/local/share/pdk/sky130A/SOURCES`).
- [ ] The ROM image used (`BOOT_ROM_INIT_FILE`), or "none".
- [ ] Final DRC/LVS/XOR/antenna/timing reports, zero violations each.
- [ ] Every waiver with its reason (currently only `ERROR_ON_PDN_VIOLATIONS`).
- [ ] Separate sign-offs not covered by this flow: CDC/RDC, package bond map, ESD,
      power integrity, foundry rules.

## Resuming and re-running

Keep `RUN_TAG` fixed to continue the same run directory:

```sh
make -C asic resume RUN_TAG=bringup FROM_STEP=Odb.AddRoutingObstructions TO_STEP=Checker.TrDRC
make -C asic stage  RUN_TAG=bringup TO_STEP=OpenROAD.GlobalRouting
```

Every flow target re-runs `check-config` and regenerates `runs/<RUN_TAG>/config.json`
from `config.json`, so configuration edits apply when you resume. Edits that change
earlier steps (macro positions, pad list, PDN) require re-running from that step or
starting a new tag. To bake a firmware image into the ROM:

```sh
make -C asic rtl2gds BOOT_ROM_INIT_FILE=auriga/sw/simple/hello_world_ld.mem
```

Timing reference: on a shared 8-core machine the flow reached detailed routing in
about 35 minutes, and detailed routing alone took about 50 minutes.

## Problems found and their causes

| Symptom | Cause | Fix |
|---|---|---|
| `Yosys check errors found` | SPI engine's slave-only signals undriven in master mode | outputs generated per `MASTER_MODE` in `spi.sv` |
| Macros not placed | instance names in `config.json` did not match the netlist hierarchy | names updated to `u_chip.u_soc.u_memory…gen_ram.u_array…` |
| `ODB-0176 undefined layer (m1)` | LEF alias `LAYER  m1 ;` (two spaces) missed by the normalizer | whitespace-tolerant regex in `prepare_config.py` |
| `PAD-0002` touching pins | cells rotated 180° from their intended orientation | R180 via `make_io_sites` |
| Core grid cut off from pads | same inversion: rails faced the die edge, away from the core ring | same fix |
| PSM millions of violations | OpenRAM `vdd`/`gnd` pins are fragmented; PSM cannot join them | waiver plus mandatory LVS |
| `DRT` shorts on met4/met5 | signals routed over macros against the macro PDN | macro interior routing obstructions |
| `LibreLane or Docker was not found` | `command -v` exit code 127 tested as `1` | test the command output instead |
| `post_route_timing` ran pre-route | stopped at the first `STAMidPNR` | stops at `OpenROAD.STAPostPNR` |
| LEF from a different PDK revision | LEF chosen by directory mtime | single `PDK_ROOT` for LEF and LibreLane |
| Shell scripts fail on Windows checkouts | CRLF line endings from `core.autocrlf` | check out shell scripts with LF |

See [`README.md`](../README.md) for the configuration reference and the design
assumptions (SDC placeholders, ROM image, memory scope).
