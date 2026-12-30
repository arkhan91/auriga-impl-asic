# Auriga physical design guide: RTL to GDS, stage by stage

This guide takes the Auriga SoC from SystemVerilog to a GDSII layout in the
SkyWater 130 nm process (SKY130A) and explains **why** each step exists, so it
can be used to learn physical design as well as to run the flow. Every stage can
be run on its own.

The tools are open source and run inside one container, driven by
[LibreLane](https://librelane.readthedocs.io/) 3.0.17:

| Tool | Role |
|---|---|
| Verilator | RTL lint |
| Yosys + Slang | SystemVerilog elaboration and logic synthesis (ABC technology mapping) |
| OpenROAD | floorplan, pad ring, PDN, placement, CTS, routing, extraction, static timing (OpenSTA), IR drop |
| Magic, KLayout | GDS stream-out, DRC, XOR, fill and antenna checks |
| Netgen | layout-versus-schematic (LVS) |

Contents

1. [The big picture](#1-the-big-picture)
2. [Concepts you need](#2-concepts-you-need)
3. [Setup](#3-setup)
4. [Running the flow](#4-running-the-flow)
5. [The stages](#5-the-stages)
6. [Looking at the layout](#6-looking-at-the-layout)
7. [When a stage fails](#7-when-a-stage-fails)
8. [Results of the reference run](#8-results-of-the-reference-run)
9. [Glossary](#9-glossary)

## 1. The big picture

RTL describes *behaviour*: registers and the logic between them. A foundry needs
*geometry*: polygons on each mask layer. Physical design is the chain of
transformations between the two, each adding one kind of information and each
checked before the next.

```mermaid
flowchart TD
    RTL[RTL + SDC + PDK] --> L[1 lint]
    L --> S[2 synthesis<br/>gates]
    S --> P[3 pre_pnr<br/>timing without wires]
    P --> F[4 floorplan<br/>die, core, rows]
    F --> IO[5 padring<br/>I/O cells]
    IO --> M[6 macro_place<br/>SRAMs, tap cells]
    M --> PDN[7 pdn<br/>power grid]
    PDN --> PL[8 placement<br/>cell locations]
    PL --> C[9 cts<br/>clock tree]
    C --> GR[10 global_route<br/>routing plan]
    GR --> DR[11 detailed_route<br/>real wires]
    DR --> T[12 timing<br/>extraction, STA, IR]
    T --> SO[13 streamout<br/>GDS]
    SO --> FI[14 finishing]
    FI --> DRC[15 drc]
    DRC --> LVS[16 lvs]
    LVS --> SG[17 signoff_checks]
```

The same design is stored in different forms as it moves along:

| Form | Extension | Contains | Produced by |
|---|---|---|---|
| RTL | `.sv` | behaviour | designer |
| Netlist | `.nl.v`, `.pnl.v` | cells and connections (`pnl` adds power pins) | synthesis, then updated by every optimization |
| Database | `.odb` | netlist **and** geometry, OpenROAD's native format | floorplan onwards |
| DEF | `.def` | geometry in an exchange format | floorplan onwards |
| SDC | `.sdc` | timing intent: clocks, I/O delays, exceptions | designer, carried along |
| SPEF / SDF | `.spef`, `.sdf` | wire resistance and capacitance / cell and wire delays | extraction, STA |
| GDSII | `.gds` | mask polygons, what the foundry receives | stream-out |
| SPICE | `.spice` | transistor netlist extracted from the layout | LVS |

The **PDK** (process design kit) supplies the technology. For every cell it has
several views, and each tool reads only what it needs:

- **LIB** (Liberty): delay, power and capacitance tables per process corner,
  used by synthesis and timing.
- **LEF**: the cell outline, pin shapes and routing blockages, used by place and
  route. The *technology LEF* defines the metal layers and their rules.
- **GDS**: the full layout, used only at stream-out and verification.
- **SPICE/CDL**: transistors, used by LVS.

A missing or mismatched view is a classic source of failures; several bugs found
in this flow were exactly that (see [section 7](#7-when-a-stage-fails)).

## 2. Concepts you need

**Standard cells and rows.** Logic is built from pre-drawn cells (NAND, flip-flop,
buffer …) of equal height, placed in horizontal rows. SKY130's `hd` library has
2.72 µm tall rows; cells in adjacent rows are mirrored so they share power rails.

**Macros.** Large pre-built blocks, here eight 256 × 32 SRAMs, placed by hand or
by a macro placer before standard cells.

**Setup and hold.** A flip-flop needs its data stable shortly *before* the clock
edge (setup) and shortly *after* it (hold).

- Setup check: `launch clock + clock-to-Q + logic delay ≤ capture clock + period − setup time`.
  Too slow: raise the period or speed up the logic.
- Hold check: `launch clock + clock-to-Q + logic delay ≥ capture clock + hold time`.
  Too fast: add delay. Hold does not depend on the clock period, so a chip with
  hold violations does not work at *any* frequency.

**Slack, WS, WNS, TNS.** Slack is *required − actual* time; negative means a
violation. WS is the worst slack of the design, WNS the worst negative slack,
TNS the sum of all negative slacks, and the violation count the number of failing
endpoints. WS tells how bad the worst path is; TNS and the count tell how much
work is left.

**Corners.** Delay changes with process, voltage and temperature, and wires with
their manufacturing spread. This flow analyses nine corners: cell corners
`tt_025C_1v80` (typical), `ss_100C_1v60` (slow, checks setup) and
`ff_n40C_1v95` (fast, checks hold), each with `min`, `nom` and `max` wire RC.

**Unconstrained paths.** STA only checks paths the SDC describes and whose clock
reaches the registers. A slack of about `1e39` (reported as *unconstrained*) does
**not** mean the design is fast; it means nothing was checked. Always look for
unclocked registers and unconstrained endpoints in `checks.rpt` before believing a
clean timing report.

**Slew and load limits.** Each cell has a maximum input transition (slew) and
output capacitance. A net driving thousands of inputs is slow and violates both;
buffering fixes it.

**Utilization and congestion.** Utilization is cell area over core area. Routing
needs free space: high utilization or blocked areas cause congestion, and
congestion causes DRC violations.

**DRC, LVS, antenna, IR drop.** DRC checks the manufacturing rules (widths,
spacings, densities). LVS checks that the layout's transistor netlist equals the
intended netlist. Antenna rules limit how much metal hangs on a transistor gate
while the chip is being etched; violations are fixed with diodes or by changing
layers. IR drop is the voltage lost in the power grid's resistance; a large drop
slows cells.

## 3. Setup

**Needed**

- Linux or WSL2 (native Windows is not supported) and Docker.
- LibreLane 3.0.17 (`pipx install librelane==3.0.17`), or Docker alone: the
  Makefile falls back to `docker run` if `librelane` is not on `PATH`.
- The SKY130A PDK at `/usr/local/share/pdk` (override with `PDK_ROOT=`),
  including `sky130_fd_io` (pads) and `sky130_sram_macros`.
- The pinned design checkout: `python3 scripts/sync_design.py`.
- For simulation only: Verilator and a RISC-V GCC toolchain.

**Resources.** Plan for 8 GB of memory or more, several GB of disk per run and
hours of run time for the complete flow. WSL2 limits the VM to half of the host's
RAM by default; raise `memory=` in `%USERPROFILE%\.wslconfig` if routing is
killed. A run on a Windows drive (`/mnt/c`) is slower than on the Linux file
system.

**Check**

```sh
make -C asic check-config   # inputs, filelist, pin order, SDC clock period
make -C asic test           # host-side unit tests
make -C asic sim            # RTL smoke test of the ASIC top with behavioral pads
```

Verify the RTL *before* physical design: the back end builds exactly what the RTL
says, including its bugs.

## 4. Running the flow

All commands are run from the repository root (or drop `-C asic` inside `asic/`).

### Whole flow

```sh
make -C asic rtl2gds RUN_TAG=first
```

### One stage at a time

Give the run a name and execute the stages in order. Each one starts from the
result of the previous stage in the same run and stops at its own end, so the
result can be inspected before going on.

```sh
make -C asic lint           RUN_TAG=learn
make -C asic synthesis      RUN_TAG=learn
make -C asic pre_pnr        RUN_TAG=learn
make -C asic floorplan      RUN_TAG=learn
make -C asic padring        RUN_TAG=learn
make -C asic macro_place    RUN_TAG=learn
make -C asic pdn            RUN_TAG=learn
make -C asic placement      RUN_TAG=learn
make -C asic cts            RUN_TAG=learn
make -C asic global_route   RUN_TAG=learn
make -C asic detailed_route RUN_TAG=learn
make -C asic timing         RUN_TAG=learn
make -C asic streamout      RUN_TAG=learn
make -C asic finishing      RUN_TAG=learn
make -C asic drc            RUN_TAG=learn
make -C asic lvs            RUN_TAG=learn
make -C asic signoff_checks RUN_TAG=learn
```

`make -C asic upto STAGE=placement RUN_TAG=learn` runs everything up to a stage
in one go. `make -C asic stages` lists the stages and their LibreLane steps.

### How stages stay independent

Every LibreLane step writes its own directory `runs/<tag>/NN-<step>/` with its
configuration (`config.json`), input and output design state (`state_in.json`,
`state_out.json`), logs, reports and runtime. A stage starts from the
`state_out.json` left by the previous stage
([`scripts/flow/stages.py`](../scripts/flow/stages.py) selects it), so:

- **Re-running a stage** replaces its effect: run `cts` again and it starts from
  the placement result, not from a later one. Old step directories stay for
  comparison; new ones get higher numbers.
- **Stale results are refused.** After re-running `floorplan`, running `cts` asks
  you to run the stages in between first.
- **Branching:** `STATE=` starts one stage from any saved state, also of another
  run (paths are relative to `asic/`). To try a denser placement without touching
  the `learn` run:

  ```sh
  make -C asic placement RUN_TAG=dense OVERRIDES=PL_TARGET_DENSITY_PCT=70 \
    STATE=runs/learn/<NN>-odb-addroutingobstructions/state_out.json
  make -C asic cts RUN_TAG=dense \
    STATE=runs/dense/<NN>-openroad-detailedplacement/state_out.json
  ```

- **Single LibreLane steps:**
  `make -C asic resume RUN_TAG=learn FROM_STEP=OpenROAD.CTS TO_STEP=OpenROAD.CTS`
  starts from the state preceding `FROM_STEP`.

`config.json` is re-read by every command, so edits apply to the stages run next.
An edit that affects an earlier stage (pad list, macro positions, die size) needs
that stage re-run.

### Logs and reports

| Where | What |
|---|---|
| `runs/<tag>/logs/<time>-<stage>.log` | full console output of each command |
| `runs/<tag>/report/summary.md` | stage table, signoff checks, timing by stage and corner, area, warnings, failed steps with log excerpts |
| `runs/<tag>/report/metrics.json` | all metrics of the latest state |
| `runs/<tag>/manifest.json` | commits, PDK, tool image, ROM image and overrides of every invocation |
| `runs/<tag>/error.log`, `warning.log`, `flow.log` | LibreLane's own logs |
| `runs/<tag>/final/` | netlist, DEF, ODB, GDS … as left by the last command |

The report is printed after every flow command, also when it fails. Ask for it
at any time:

```sh
make -C asic status RUN_TAG=learn    # stage table only
make -C asic report RUN_TAG=learn    # full report
```

Without `RUN_TAG` both use the newest run.

Stage status: **done**; **violations** (ran, but a check of that stage failed);
**FAILED** (a step or checker failed); **running** (or interrupted);
**incomplete**; **out of date** (an earlier stage was re-run since); **not run**.

### Experiments

`OVERRIDES="KEY=VALUE …"` overrides `config.json` for one command, for example
`OVERRIDES=PL_TARGET_DENSITY_PCT=45`. To put firmware into the boot ROM:

```sh
make -C asic rtl2gds BOOT_ROM_INIT_FILE=auriga/sw/simple/hello_world_ld.mem
```

Without it the ROM has no defined contents and the chip cannot boot.

## 5. The stages

Each stage below gives its goal, the idea behind it, what to inspect and how to
judge it. Step directories are named `NN-<step>`; `NN` depends on the run.

### 5.1 lint

**Goal:** catch RTL problems while they are cheap: syntax, width mismatches,
inferred latches, unused or undriven signals, simulation-only timing constructs.

**Run:** `make -C asic lint RUN_TAG=learn` (steps `Verilator.Lint` …
`Checker.LintWarnings`).

**Inspect:** `*-verilator-lint/verilator-lint.log`.

**Pass:** zero errors. Warnings deserve a review: an inferred latch or an
undriven wire becomes real, wrong hardware.

### 5.2 synthesis

**Goal:** turn RTL into a netlist of SKY130 standard cells.

**Idea:** elaboration builds the hardware structure from the SystemVerilog, logic
optimization simplifies it, and *technology mapping* (ABC) covers the logic with
library cells. The strategy (`SYNTH_STRATEGY`, here `AREA 0`) trades area against
delay; `SYNTH_MUL_BOOTH` builds multipliers with Booth recoding, which made this
core's multiplier both smaller and faster. The hierarchy is flattened. SRAMs and
pad cells are **black boxes** (`macros/*_blackbox.v`): their insides are already
designed.

**Choose the microarchitecture before blaming the tools.** The SoC's default
single-cycle multiply/divide unit computes four 32-bit divisions in logic, a path
of about 80 ns at the typical corner that no synthesis option or buffering fixes.
The wrapper selects style 2 of
[`mul_div_unit`](../../auriga/hw/core/rtl/mul_div_unit.sv) (one registered
multiplier, serial divider: division takes 33 cycles), which the design's own
regression tests. LibreLane's lint cannot parse the `defparam` used for this, so
the lint step alone skips it (`LINTER_DEFINES`).

**Run:** `make -C asic synthesis RUN_TAG=learn` (or `make -C asic synth` for lint
plus synthesis).

**Inspect:** `*-yosys-synthesis/reports/stat.json` (cell count and area),
`pre_synth_chk.rpt`, `yosys-synthesis.log`, the netlist `*.nl.v`.

**Pass:** no check errors (undriven or multiply driven wires, unmapped cells);
every SRAM instance survives as `sram_1rw1r_32_256_8_sky130`. If a register
disappears, synthesis found that nothing observes it.

**Try:** `OVERRIDES='SYNTH_STRATEGY=DELAY\ 0'` in a new run and compare area and
timing.

### 5.3 pre_pnr: timing without wires

**Goal:** check the constraints and get the first timing estimate from the
netlist alone.

**Idea:** static timing analysis adds cell delays along every path and compares
them with the clock. Wires do not exist yet and high-fanout nets have no buffers,
so the numbers can look terrible. The main purpose here is to **validate the
constraints** in [`constraints/auriga.sdc`](../constraints/auriga.sdc):

- a 33.3 ns (30 MHz) clock on `clk_pad_io` and a 100 ns JTAG clock on
  `gpio_pad_io[0]`, declared asynchronous to each other;
- input and output delays that stand for the board around the chip (placeholders);
- false paths from the asynchronous reset inputs.

The clock enters through a pad cell, so STA needs the pad's timing model. The
`PAD_LIBS` entry in `config.json` supplies it.

**Run:** `make -C asic pre_pnr RUN_TAG=learn`.

**Inspect:** `*-openroad-staprepnr/summary.rpt`, and per corner `max.rpt` (setup
paths), `min.rpt` (hold paths), `checks.rpt`, `violator_list.rpt`.

**Pass:** no unclocked registers and no unexpected unconstrained endpoints (the
8 unclocked pins of this design are the SRAMs' unused, tied-off second clock).
Large negative slack through a high-fanout net is expected here.

**Read a timing path:** `max.rpt` lists the launching flip-flop, then each cell
with its fanout, load, slew and delay. One cell with hundreds of fanouts and a
large delay is a buffering problem; many small delays in a row mean the logic is
too deep for the period.

### 5.4 floorplan

**Goal:** fix the chip outline: die size, core area and the standard-cell rows.

**Idea:** the floorplan decides area cost and much of routability. The die here is
fixed at 2300 × 2300 µm (`DIE_AREA`), with the core from 260 to 2040 µm; the
margin holds the pad ring (about 200 µm) and the core power ring.

**Run:** `make -C asic floorplan RUN_TAG=learn`.

**Inspect:** `*-openroad-floorplan/openroad-floorplan.log`; die area, core area
and utilization in the report.

**Pass:** rows created; the utilization leaves room for buffers, clock tree and
routing.

**Try:** `OVERRIDES='DIE_AREA=[0,0,2500,2500] CORE_AREA=[260,260,2240,2240]'`
and compare congestion (quote each value without spaces).

### 5.5 padring

**Goal:** place the I/O cells that connect the chip to the package.

**Idea:** every signal enters through a pad cell that provides ESD protection,
level shifting and the bond pad. Supply pads bring in power; corner cells and
*bus-slice* fillers close the ring so the I/O supply rails are continuous by
abutment (touching). The order on each side comes from `PAD_NORTH`, `PAD_EAST`,
`PAD_SOUTH` and `PAD_WEST` in `config.json`.

[`scripts/padring/pad_cfg.tcl`](../scripts/padring/pad_cfg.tcl) does two things
the default flow does not:

1. **Rotation.** The Sky130 cells must be rotated 180°, otherwise the bond pad
   faces the core. The PDK requests this; this LibreLane release ignores the
   request, so the hook passes it to `make_io_sites`.
2. **Supply mapping and guard.** Corners and fillers are connected to the six
   supply domains and every supply pin is checked after abutment.

**Run:** `make -C asic padring RUN_TAG=learn`.

**Inspect:** `*-openroad-padring/openroad-padring.log` and the DEF there.

**Pass:** no `PAD-0002` (touching pins on different nets) and no "Pad-ring supply
mapping is invalid". ESD, the package bond map and the multi-domain ring still
need expert review before fabrication.

### 5.6 macro_place: SRAMs and tap cells

**Goal:** place the eight SRAMs, cut the standard-cell rows around them, and
insert tap and end-cap cells.

**Idea:** macros go first because they are large and fixed. Good macro placement
keeps pins facing the logic that uses them and leaves channels wide enough to
route. *Tap cells* connect the wells to the supplies at regular intervals to
prevent latch-up; *end caps* terminate the rows.

The instances are placed at the coordinates in `config.json` → `MACROS` (two rows
of four). Names must match the netlist hierarchy
(`u_chip.u_soc.u_memory.…u_array.gen_bank[N].u_macro`); a wrong name leaves a
macro unplaced.

**Run:** `make -C asic macro_place RUN_TAG=learn`.

**Inspect:** `*-odb-manualmacroplacement/*.log` (`Successfully placed 8
instances.`), then the cut-rows and tap-insertion logs.

**Pass:** all 8 placed inside the core without overlap (each is
376.48 × 446.24 µm).

**Try:** move a macro in `config.json`, re-run from `macro_place`, and compare
global routing congestion. `prepare_config.py` moves the macro's routing
obstruction with it.

### 5.7 pdn: power distribution network

**Goal:** build the metal grid that delivers `VPWR` and `VGND` to every cell.

**Idea:** current flows from the supply pads into a **core ring** around the core
(met4/met5), across wide **straps** (met4 vertical, met5 horizontal, about every
153 µm), down to **rails** on met1 that each cell row taps. A denser grid lowers
IR drop and electromigration but takes routing space. Only the core supply is
distributed; the I/O and analog rails stay in the pad ring.

The stage also adds routing obstructions on met4/met5 over every SRAM so that
signals do not collide with the macro's power grid.

**Run:** `make -C asic pdn RUN_TAG=learn`.

**Inspect:** `*-openroad-generatepdn/openroad-generatepdn.log`,
`VPWR-grid-errors.rpt`, `VGND-grid-errors.rpt`.

**Pass:** normally `PSM-0040 All shapes on net … are connected`. **In this design
OpenROAD's checker (PSM) cannot pass:** the OpenRAM SRAM LEF splits `vdd`/`gnd`
into thousands of small shapes, the supply net has no top-level terminal to
start from, and PSM reports millions of unconnected shapes, including healthy
rails. Two settings follow from this in `config.json`:

- `ERROR_ON_PDN_VIOLATIONS: false` waives the check;
- `RUN_IRDROP_REPORT: false` skips IR-drop analysis, which runs on the same
  checker and stops the flow. **IR drop is therefore not analyzed.**

Instead, `make -C asic check-pdn RUN_TAG=learn` joins every overlapping wire and
via of `VPWR` and `VGND` and checks that all standard-cell rails are on one
grid. It does not check the macro and pad pins: **LVS is the proof of those.**
Never waive a check without naming the replacement proof.

### 5.8 placement

**Goal:** give every standard cell a legal location.

**Idea:** in three moves.

1. *Global placement* treats cells as charges that repel each other while wires
   pull connected cells together, giving a good but overlapping solution.
2. *Design repair* (`RepairDesignPostGPL`) inserts buffers and resizes cells to
   fix fanout, slew and capacitance, using estimated wire lengths.
3. *Detailed placement* snaps cells onto rows without overlaps.

**Run:** `make -C asic placement RUN_TAG=learn`.

**Inspect:** the `*-openroad-globalplacement/`,
`*-openroad-repairdesignpostgpl/` and `*-openroad-detailedplacement/` logs; the
timing table in the report.

**Pass:** legal placement; see the utilization in the report. The timing row for
this stage is measured after global placement but **before** design repair, so it
can still look bad; the effect of the repair shows in the `cts` row.

**Try:** `OVERRIDES=PL_TARGET_DENSITY_PCT=40` (spread out) against `70` (dense).

### 5.9 cts: clock-tree synthesis

**Goal:** deliver the clock to all flip-flops with small *skew* (arrival
difference) and reasonable *insertion delay*.

**Idea:** one pad cannot drive thousands of clock pins. CTS builds a balanced tree
of clock buffers (`sky130_fd_sc_hd__clkbuf_*`). Before CTS the clock is *ideal*
(no delay); afterwards timing uses the real clock arrival, so hold violations
appear and are fixed by adding delay (`ResizerTimingPostCTS`).

**Run:** `make -C asic cts RUN_TAG=learn`.

**Inspect:** `*-openroad-cts/openroad-cts.log` (sinks, buffers, depth),
`*-openroad-resizertimingpostcts/`, `skew.max.rpt` of the following STA.

**Pass:** all registers are sinks of the tree, skew small against the period, no
hold violations.

### 5.10 global_route

**Goal:** plan the routes and check that they fit, then repair antennas.

**Idea:** the chip is divided into tiles (GCells); the router assigns each net to
tiles and layers without exact geometry, and reports *overflow* where demand
exceeds capacity. It is the last cheap point to react to congestion.
`GRT_ADJUSTMENT` (0.3) reserves part of each layer's capacity for later. Antenna
repair inserts `sky130_fd_sc_hd__diode_2` diodes on long nets.

**Run:** `make -C asic global_route RUN_TAG=learn`.

**Inspect:** `*-openroad-globalrouting/openroad-globalrouting.log` (congestion
table), `*-openroad-checkantennas/`, `*-openroad-repairantennas/`.

**Pass:** no overflow (`GRT-0116`); few antenna violations left.

### 5.11 detailed_route

**Goal:** draw every wire and via so that the design rules hold.

**Idea:** the router works region by region, then fixes violations in repeated
passes. A violation count that falls towards zero is healthy; one that stalls
points at a local problem: blocked pins, too little space, or a wrong technology
view. This is the longest and most memory-hungry stage.

**Run:** `make -C asic detailed_route RUN_TAG=learn`.

**Inspect:** `*-openroad-detailedrouting/openroad-detailedrouting.log`
(`DRT-0199` lines give violations per pass) and the `.drc` file (where each
violation is and between which nets).

**Pass:** 0 violations (`Checker.TrDRC`), no disconnected pins, antenna clean.

### 5.12 timing: fill, extraction, post-route STA and IR drop

**Goal:** measure the real chip.

**Idea:** filler cells close the gaps in the rows (keeping wells and rails
continuous). **Extraction** (RCX) computes resistance and capacitance of every
routed wire into SPEF files for `min`, `nom` and `max` interconnect. STA with
these values at all nine corners is the timing that counts. (IR-drop analysis,
which solves the power grid, is disabled here; see [pdn](#57-pdn-power-distribution-network).)

**Run:** `make -C asic timing RUN_TAG=learn`.

**Inspect:** `*-openroad-stapostpnr/summary.rpt` and the corner directories
(`max.rpt` setup paths, `min.rpt` hold paths); `*-openroad-rcx/`.

**Pass:** setup and hold slack ≥ 0 at every corner, no slew or capacitance
violations. If setup fails with worst slack `WS < 0`, the achievable period is
about `period − WS`. SRAM timing libraries exist only at 25 °C, so macro paths
are approximate at other corners.

**Read the hold result:** the "reg to reg" columns of `summary.rpt` separate
internal paths from paths that start at a pad. Hold violations only on the
latter come from the input delays in the SDC and the clock's insertion delay
through the clock pad, and are fixed with realistic board constraints or delay
cells, not in the core.

### 5.13 streamout

**Goal:** produce the GDSII mask data.

**Idea:** the placed-and-routed database holds abstract cells; stream-out merges
the full layout of every cell, pad and macro. It is done twice, with Magic and
KLayout, and the two files are compared (XOR). A difference means one tool read a
view wrongly.

**Run:** `make -C asic streamout RUN_TAG=learn`.

**Inspect:** `*-magic-streamout/`, `*-klayout-streamout/`, `*-klayout-xor/`, the
PNG rendering in `*-klayout-render/`.

**Pass:** both GDS files written; 0 XOR differences.

### 5.14 finishing

**Goal:** prepare the GDS for manufacturing: antenna check on the final
geometry, seal ring around the die, metal fill, density check.

**Idea:** chemical-mechanical polishing needs metal density within limits in every
window, so empty areas receive dummy metal (*fill*); the seal ring stops moisture
and cracks at the die edge. Seal ring, fill and density need scripts from the
PDK; their step logs say whether they ran.

**Run:** `make -C asic finishing RUN_TAG=learn`.

**Inspect:** `*-klayout-antenna/`, `*-klayout-sealring/`, `*-klayout-filler/`,
`*-klayout-density/`.

### 5.15 drc

**Goal:** check every manufacturing rule on the real geometry.

**Idea:** routing DRC only checks the router's own wires against the technology
LEF. Signoff DRC checks all layers, including the insides of cells, pads and
macros. Two rule decks (Magic, KLayout) give independent coverage.

**Run:** `make -C asic drc RUN_TAG=learn`.

**Inspect:** `*-magic-drc/reports/`, `*-klayout-drc/reports/`. Open the KLayout
report database on the GDS to see each violation.

**Pass:** 0 errors. Violations inside third-party macros must be confirmed as
waived by their vendor, not ignored.

### 5.16 lvs

**Goal:** prove the layout implements the netlist.

**Idea:** Magic extracts a transistor-level SPICE netlist from the layout; Netgen
compares it with the powered netlist (`.pnl.v`) plus the cell and macro SPICE
models. It finds shorts, opens, missing power connections and swapped pins, the
errors no other check sees.

**Run:** `make -C asic lvs RUN_TAG=learn`.

**Inspect:** `*-netgen-lvs/reports/lvs.netgen.rpt`, `*-magic-spiceextraction/`.

**Pass:** "Circuits match uniquely" with 0 errors. Mandatory here because of the
PDN waiver.

### 5.17 signoff_checks

**Goal:** fail the run if timing, slew or capacitance violations remain.

**Run:** `make -C asic signoff_checks RUN_TAG=learn`.

**Pass:** every checker quiet and `Flow complete.` with no deferred errors.

**Before calling anything a release candidate:** keep the whole run directory
with `manifest.json`, record every waiver, and do the sign-offs this flow does not
cover: CDC/RDC analysis, package bond map, ESD, power integrity, scan/DFT and
foundry precheck.

## 6. Looking at the layout

Pictures teach physical design faster than reports.

- **Image:** `streamout` renders the layout to a PNG in
  `runs/<tag>/*-klayout-render/`.
- **KLayout** opens `final/gds/*.gds`. Toggle layers to see cells, the power grid
  and routing.
- **OpenROAD GUI** shows nets, congestion and timing paths on the database of any
  stage. With an X display (WSLg provides one):

  ```sh
  cd asic
  librelane --dockerized --manual-pdk --pdk-root /usr/local/share/pdk \
    --flow OpenInOpenROAD --run-tag view --force-run-dir runs/view \
    --with-initial-state runs/learn/<NN>-openroad-cts/state_out.json \
    runs/learn/config.json
  ```

  In the GUI, *Heat Maps* shows placement density, routing congestion and IR drop;
  the timing report panel highlights a path on the die; the clock tree viewer
  draws the tree after `cts`.

## 7. When a stage fails

1. Read the report: it names the failed step and shows the end of its log.
2. Open that step directory. The `*.log` has the full tool output, `COMMANDS`
   the exact command and `state_in.json` the input files.
3. Look up the tool code (`PDN-0179`, `DRT-0416` …) above the error.
4. Fix the cause, then re-run only that stage with the same `RUN_TAG`.

Problems met while bringing up this design, as examples of typical failures:

| Symptom | Cause | Fix |
|---|---|---|
| All slacks `1e39`, 8205 unclocked registers | the PDK's pad timing libraries in `PAD_LIBS` model `gpiov2_pad`, but the RTL instantiates `gpiov2_pad_wrapped`, so the clock could not pass through its pad | `PAD_LIBS` in `config.json` names the `_wrapped` libraries |
| Yosys check errors | SPI slave-only signals undriven in master mode | outputs generated per `MASTER_MODE` in the RTL |
| Macros not placed | instance names did not match the netlist hierarchy | names updated in `config.json` |
| `ODB-0176 undefined layer (m1)` | SRAM LEF uses `m1…m4`, the technology LEF `met1…met4` | `prepare_config.py` normalizes a run-local copy of the LEF |
| `PAD-0002` touching pins, grid cut off from pads | pad cells rotated 180° | `R180` passed to `make_io_sites` |
| Millions of PSM violations | fragmented OpenRAM power pins | waiver plus mandatory LVS |
| Routing shorts on met4/met5 | signals routed over SRAMs into their power grid | routing obstructions over the macros |
| Stage targets re-ran the flow from the start | LibreLane starts at step 1 unless `--from` is given, and takes the newest state of the run | stage targets pass `--from`, `--to` and the previous stage's state |

## 8. Results of the reference run

_To be filled in from the reference run._

## 9. Glossary

| Term | Meaning |
|---|---|
| Core / die | area for logic / whole chip including pads |
| Corner | combination of process, voltage, temperature and wire RC |
| CTS | clock-tree synthesis |
| DEF / LEF | design exchange format / cell abstract format |
| DRC / LVS | design-rule check / layout versus schematic |
| ECO | small late change to a finished layout |
| Fanout | number of inputs a net drives |
| GCell | routing tile used by global routing |
| IR drop | supply voltage lost in the power grid resistance |
| PDK / SCL | process design kit / standard-cell library |
| PDN | power distribution network |
| SDC | Synopsys design constraints |
| Slack | required time minus arrival time |
| SPEF | extracted wire parasitics |
| STA | static timing analysis |
| Tap cell | cell tying the wells to the supplies |
