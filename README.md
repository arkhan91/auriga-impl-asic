# Auriga implementation

ASIC implementation flow for the [Auriga](https://github.com/arkhan91/auriga)
RISC-V SoC. The technology-independent design stays in the Auriga repository;
this repository adds only what a technology needs: pad ring, technology RAM array,
constraints, tool configuration and run outputs. The contract between the two is
[`doc/IMPLEMENTATION_INTERFACE.md`](https://github.com/arkhan91/auriga/blob/main/doc/IMPLEMENTATION_INTERFACE.md)
in the design repository.

FPGA flows live in the separate
[`auriga-impl-fpga`](https://github.com/arkhan91/auriga-impl-fpga) repository.

## License

Apache License 2.0 (see [`LICENSE`](LICENSE) and [`NOTICE`](NOTICE)), the same license as the
[design repository](https://github.com/arkhan91/auriga). Third-party PDK files, SRAM macros and
tools used by the flows keep their own licenses and are not part of this repository.

## Setup

The `auriga/` directory is a pinned checkout of the Auriga design repository.
The pin is recorded in `auriga.commit`; initialize or check it from the repository
root with:

```sh
python3 scripts/sync_design.py
python3 scripts/sync_design.py --check
```

Record the design commit with every implementation run and update the pin only
after the design's own tests pass. To pin a different design commit, check it out
in `auriga/`, then run `python3 scripts/sync_design.py --update` and commit the
updated `auriga.commit`.

## Implementation status

| Flow | Entry point | Current status |
|---|---|---|
| RTL lint | [`rtl_quality/`](rtl_quality/) | Verible baseline and Slang elaboration/synthesis checks |
| ASIC physical design | [`asic/`](asic/) | SKY130A LibreLane bring-up; PDN/routing/signoff work remains open |
| Pad-ring simulation | [`asic/`](asic/) (`make sim`) | ASIC top with behavioral pad models running the SoC smoke firmware |

These are not interchangeable acceptance levels. A passing RTL or synthesis
check does not establish FPGA timing closure or ASIC manufacturability. The flows
were moved here from the design repository (where they lived under
`implementation/`) and were not re-run after the move beyond `make -C asic
check-config`-level checks of the configuration and filelist.

## Directory map

```text
auriga-impl-asic/
├── auriga/            ignored checkout, pinned by auriga.commit
├── scripts/
│   └── sync_design.py clones and checks the pinned design commit
├── asic/              LibreLane RTL-to-GDS and SKY130A bring-up
│   ├── rtl/           pad-ring wrapper, Sky130 RAM array and clock gate (the only technology RTL)
│   ├── tb/            ASIC-top smoke testbench
│   └── auriga_asic.f  filelist: design (from auriga/) + the three files above
└── rtl_quality/       Verible lint and Slang elaboration/synthesis checks
```

## Design and implementation are separate

The design's top is [`auriga_chip`](https://github.com/arkhan91/auriga/blob/main/hw/auriga/rtl/auriga_chip.sv),
which presents the pads as vectors, with `auriga_soc` underneath it. This
repository adds:

| Flow | What it adds to the design | Filelist |
|---|---|---|
| ASIC | Pad-ring wrapper `auriga_asic_wrapper` around `auriga_chip`, and Sky130 `auriga_ram_array` and `auriga_clock_gate` replacing the behavioral ones | [`asic/auriga_asic.f`](asic/auriga_asic.f) |

## Commands

Run from the repository root:

```sh
make -C asic check-config          # inputs, filelist and SDC
make -C asic sim                   # ASIC top with behavioral pads (Verilator, RISC-V GCC)
make -C asic lint
make -C asic synth
make -C rtl_quality check-sources
make -C rtl_quality lint
make -C rtl_quality slang-check
```

RTL tests of the design itself (`make -C auriga/hw/system/verilator_tb test`) run in
the pinned design checkout. Verible reports style and parse findings; it does not prove CDC or
RDC behavior. Slang checks the elaborated/synthesized design; it is not simulation
or physical signoff. Follow [`rtl_quality/README.md`](rtl_quality/README.md) for the
exact scope and the separate CDC/RDC signoff requirements.

## ASIC

The ASIC flow targets the standalone
[`auriga_asic_wrapper`](asic/rtl/auriga_asic_wrapper.sv), which holds the pad
cells around `auriga_chip`, and is a physical-design bring-up baseline, not
implementation signoff. Before a full physical run, read
[`asic/README.md`](asic/README.md). The current open items include power-grid
diagnostics, routing congestion, post-route signoff, and package/pad
qualification.

## Memory and interrupt scope

In the ASIC flow the main RAM and TCM are built from four 256 x 32 Sky130 SRAM
macros each, through the replaceable `auriga_ram_array`; the boot ROM is logic
initialized from the boot image. The macro timing views are characterized at a
limited set of corners, and the memories still need the physical views, timing
and power review described in [`asic/README.md`](asic/README.md) before signoff. The
peripheral and DMA interrupts reach the core through the interrupt controller, the
timer interrupt directly, and a software interrupt from the system controller; the
chip ties the four external interrupt inputs low.
