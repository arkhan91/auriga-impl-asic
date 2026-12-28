LIBRELANE_IMAGE ?= ghcr.io/librelane/librelane:3.0.17
LIBRELANE ?= librelane
# REPO_ROOT is this repository; the Auriga design is checked out at $(AURIGA_ROOT)
# (a submodule, see ../README.md). Both are inside REPO_ROOT so one mount covers them.
REPO_ROOT := $(abspath ..)
AURIGA_ROOT ?= $(REPO_ROOT)/auriga
LIBRELANE_FLAGS ?= --docker-mount $(REPO_ROOT) --docker-mount $(PDK_ROOT) --docker-no-tty --dockerized

ifeq ($(shell command -v $(firstword $(LIBRELANE)) 2>/dev/null),)
ifneq ($(shell command -v docker 2>/dev/null),)
LIBRELANE = docker run --rm --user $(shell id -u):$(shell id -g) -v $(REPO_ROOT):$(REPO_ROOT) $(if $(strip $(PDK_ROOT)),-v $(PDK_ROOT):$(PDK_ROOT)) -w $(CURDIR) $(LIBRELANE_IMAGE) python3 -m librelane
LIBRELANE_FLAGS =
endif
endif
PDK ?= sky130A
SCL ?= sky130_fd_sc_hd
FLOW ?= Chip
JOBS ?= 4
RUN_TAG ?= $(shell date +%Y%m%d-%H%M%S)
RUN_TAG := $(RUN_TAG)
RUNS_DIR ?= $(CURDIR)/runs
ASIC_RUN_DIR := $(abspath $(RUNS_DIR)/$(RUN_TAG))
PDK_ROOT ?= /usr/local/share/pdk
export PDK_ROOT
BOOT_ROM_INIT_FILE ?=
ifneq ($(strip $(BOOT_ROM_INIT_FILE)),)
BOOT_ROM_INIT_ABS := $(if $(filter /%,$(BOOT_ROM_INIT_FILE)),$(BOOT_ROM_INIT_FILE),$(abspath $(REPO_ROOT)/$(BOOT_ROM_INIT_FILE)))
endif
CONFIG := config.json
ASIC_CONFIG := $(ASIC_RUN_DIR)/config.json
ASIC_ARGS = $(LIBRELANE_FLAGS) --flow $(FLOW) --pdk $(PDK) --scl $(SCL) --jobs $(JOBS)
ASIC_ARGS += --design-dir $(CURDIR)
ASIC_ARGS += --run-tag $(RUN_TAG)
ASIC_ARGS += --force-run-dir $(ASIC_RUN_DIR)
ifneq ($(strip $(FROM_STEP)),)
ASIC_ARGS += --from $(FROM_STEP)
endif
ifneq ($(strip $(TO_STEP)),)
ASIC_ARGS += --to $(TO_STEP)
endif
ifneq ($(strip $(BOOT_ROM_INIT_FILE)),)
ASIC_ARGS += --override-config 'SYNTH_PARAMETERS=BOOT_ROM_INIT_FILE="$(BOOT_ROM_INIT_ABS)"'
endif
ifneq ($(strip $(PDK_ROOT)),)
ASIC_ARGS += --manual-pdk --pdk-root $(PDK_ROOT)
endif

.PHONY: all check-config sync-filelist check-tools check-rom-image prepare-run-dir test test-config test-padring lint synth run rtl2gds \
	stage resume rtl_lint synthesis pre_pnr floorplan padring macro_place pdn \
	placement cts global_route detailed_route post_route_timing timing signoff \
	sim sim-all help

all: rtl2gds

check-config: check-rom-image
	python3 scripts/preflight/check_config.py

# Rewrite VERILOG_FILES in config.json from auriga_asic.f
sync-filelist:
	python3 scripts/configuration/sync_filelist.py

check-tools:
	@command -v $(firstword $(LIBRELANE)) >/dev/null 2>&1 || { \
		echo "ERROR: LibreLane or Docker was not found; install LibreLane or Docker" >&2; \
		exit 1; \
	}

ifneq ($(strip $(BOOT_ROM_INIT_FILE)),)
check-rom-image:
	@test -f "$(BOOT_ROM_INIT_ABS)" || { echo "ERROR: ROM image not found: $(BOOT_ROM_INIT_ABS)" >&2; exit 1; }
else
check-rom-image:
	@:
endif

prepare-run-dir:
	@test -n "$(strip $(PDK_ROOT))" || { echo "ERROR: set PDK_ROOT to the directory containing sky130A" >&2; exit 1; }
	mkdir -p "$(ASIC_RUN_DIR)"
	python3 scripts/configuration/prepare_config.py --config "$(CONFIG)" --output-dir "$(ASIC_RUN_DIR)" --pdk-root "$(PDK_ROOT)"

test-padring:
	tclsh tests/padring_connectivity.test.tcl

test-config:
	python3 -m unittest discover -s tests -p 'test_*.py'

# Host-side unit tests that need neither the PDK nor Docker.
test: test-config test-padring

lint: check-config check-tools prepare-run-dir
	$(LIBRELANE) $(ASIC_ARGS) --to Checker.LintWarnings "$(ASIC_CONFIG)"

synth: check-config check-tools prepare-run-dir
	$(LIBRELANE) $(ASIC_ARGS) --to Checker.YosysSynthChecks "$(ASIC_CONFIG)"

run: check-config check-tools prepare-run-dir
	$(LIBRELANE) $(ASIC_ARGS) "$(ASIC_CONFIG)"

rtl2gds: run

# Named checkpoints for the physical-design flow.  The values are LibreLane
# step IDs, so each target leaves a complete, inspectable run directory and
# can be resumed with the same RUN_TAG.  Keep the aliases separate from the
# generic `stage` target so scripts and CI do not need to know LibreLane IDs.
rtl_lint:
	$(MAKE) stage TO_STEP=Checker.LintWarnings RUN_TAG="$(RUN_TAG)"

synthesis:
	$(MAKE) stage TO_STEP=Checker.YosysSynthChecks RUN_TAG="$(RUN_TAG)"

pre_pnr:
	$(MAKE) stage TO_STEP=OpenROAD.STAPrePNR RUN_TAG="$(RUN_TAG)"

stage: check-config check-tools prepare-run-dir
	@test -n "$(TO_STEP)" || { echo "ERROR: set TO_STEP to a LibreLane step ID" >&2; exit 2; }
	$(LIBRELANE) $(ASIC_ARGS) "$(ASIC_CONFIG)"

resume:
	@test -n "$(FROM_STEP)" || { echo "ERROR: set FROM_STEP to the step to resume from" >&2; exit 2; }
	@test -n "$(TO_STEP)" || { echo "ERROR: set TO_STEP to the step to stop at" >&2; exit 2; }
	$(MAKE) stage FROM_STEP="$(FROM_STEP)" TO_STEP="$(TO_STEP)" RUN_TAG="$(RUN_TAG)"

floorplan:
	$(MAKE) stage TO_STEP=Odb.ManualMacroPlacement RUN_TAG="$(RUN_TAG)"

padring:
	$(MAKE) stage TO_STEP=OpenROAD.PadRing RUN_TAG="$(RUN_TAG)"

macro_place:
	$(MAKE) stage TO_STEP=Odb.ManualMacroPlacement RUN_TAG="$(RUN_TAG)"

pdn:
	$(MAKE) stage TO_STEP=Checker.PowerGridViolations RUN_TAG="$(RUN_TAG)"

placement:
	$(MAKE) stage TO_STEP=OpenROAD.DetailedPlacement RUN_TAG="$(RUN_TAG)"

cts:
	$(MAKE) stage TO_STEP=OpenROAD.CTS RUN_TAG="$(RUN_TAG)"

global_route:
	$(MAKE) stage TO_STEP=OpenROAD.GlobalRouting RUN_TAG="$(RUN_TAG)"

detailed_route:
	$(MAKE) stage TO_STEP=OpenROAD.DetailedRouting RUN_TAG="$(RUN_TAG)"

route: detailed_route

post_route_timing:
	$(MAKE) stage TO_STEP=OpenROAD.STAPostPNR RUN_TAG="$(RUN_TAG)"

timing: post_route_timing

# Signoff and stream-out are intentionally a full-flow target.  LibreLane
# controls the exact ordering of extraction, antenna, DRC/LVS, XOR, timing,
# and Magic/KLayout GDS steps for the selected version of the flow.
signoff: rtl2gds

VERILATOR ?= verilator
SIM_DIR := $(CURDIR)/sim_build
SMOKE_MEM := $(AURIGA_ROOT)/sw/simple/soc_smoke.mem

# Pad-ring wrapper with behavioral pad models and the behavioral RAM array.
sim:
	$(MAKE) -C "$(AURIGA_ROOT)/sw/simple" soc_smoke.mem
	mkdir -p "$(SIM_DIR)"
	$(VERILATOR) --binary --timing --trace --timescale 1ns/1ps -Wno-fatal \
		--top-module tb_auriga_asic_wrapper -Mdir "$(SIM_DIR)" \
		-F "$(AURIGA_ROOT)/hw/auriga/auriga_sim.f" \
		rtl/auriga_asic_wrapper.sv tb/tb_auriga_asic_wrapper.sv
	cd "$(SIM_DIR)" && ./Vtb_auriga_asic_wrapper +firmware=$(abspath $(SMOKE_MEM))

# Design-level tests belong to the Auriga repository.
sim-all:
	$(MAKE) -C "$(AURIGA_ROOT)/hw/system/verilator_tb" test

help:
	@echo "ASIC RTL-to-GDS targets:"
	@echo "  make check-config  Validate RTL, filelist and SDC inputs"
	@echo "  make sync-filelist Update VERILOG_FILES in config.json from auriga_asic.f"
	@echo "  make check-tools   Verify the LibreLane executable is available"
	@echo "  make test          Run the host-side unit tests (config preparation, pad ring)"
	@echo "  make test-padring  Test pad-ring power connectivity checks"
	@echo "  make lint          Run RTL lint steps in LibreLane"
	@echo "  make synth         Run RTL lint and synthesis checks"
	@echo "  make sim           Run the integrated SoC wrapper smoke simulation"
	@echo "  make sim-all       Run all system Verilator tests of the Auriga repository"
	@echo "  make rtl_lint      Run through RTL lint and timing checks"
	@echo "  make synthesis     Run through mapped synthesis checks"
	@echo "  make pre_pnr       Run through pre-placement STA"
	@echo "  make floorplan     Run LibreLane through macro floorplanning"
	@echo "  make padring       Run through I/O pad-ring placement"
	@echo "  make macro_place   Run through manual SRAM macro placement"
	@echo "  make pdn           Run through PDN generation and checks"
	@echo "  make placement     Run through detailed placement"
	@echo "  make cts           Run through clock-tree synthesis"
	@echo "  make global_route  Run through global routing"
	@echo "  make detailed_route Run through detailed routing"
	@echo "  make route         Alias for detailed_route"
	@echo "  make post_route_timing Run post-route STA"
	@echo "  make timing        Run through post-route timing checks"
	@echo "  make signoff       Run the complete flow through GDS/signoff"
	@echo "  make stage TO_STEP=<step-id> [FROM_STEP=<step-id>] Run a selected flow range"
	@echo "  make resume FROM_STEP=<step-id> TO_STEP=<step-id> RUN_TAG=<existing-tag>"
	@echo "  make run           Run the complete Chip RTL-to-GDS flow with pad ring"
	@echo "  make rtl2gds       Alias for the complete RTL-to-GDS flow"
	@echo "Variables: LIBRELANE, LIBRELANE_FLAGS, PDK, SCL, FLOW, JOBS, RUN_TAG, RUNS_DIR, PDK_ROOT (default /usr/local/share/pdk), BOOT_ROM_INIT_FILE, FROM_STEP, TO_STEP"
	@echo "Step-by-step guide: doc/RTL2GDS_GUIDE.md"
