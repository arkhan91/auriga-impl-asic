LIBRELANE_IMAGE ?= ghcr.io/librelane/librelane:3.0.17
LIBRELANE ?= librelane
# REPO_ROOT is this repository; the Auriga design is checked out at $(AURIGA_ROOT)
# (a submodule, see ../README.md). Both are inside REPO_ROOT so one mount covers them.
REPO_ROOT := $(abspath ..)
AURIGA_ROOT ?= $(REPO_ROOT)/auriga
LIBRELANE_FLAGS ?= --docker-mount $(REPO_ROOT) --docker-mount $(PDK_ROOT) --docker-no-tty --dockerized
# The flow recipes pipe into tee and need the exit status of the flow.
SHELL := /bin/bash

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
RUN_TAG_ORIGIN := $(origin RUN_TAG)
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
# Space-separated KEY=VALUE config.json overrides for experiments.
OVERRIDES ?=
CONFIG := config.json
ASIC_CONFIG := $(ASIC_RUN_DIR)/config.json
ASIC_ARGS = $(LIBRELANE_FLAGS) --flow $(FLOW) --pdk $(PDK) --scl $(SCL) --jobs $(JOBS)
ASIC_ARGS += --design-dir $(CURDIR)
ASIC_ARGS += --run-tag $(RUN_TAG)
ASIC_ARGS += --force-run-dir $(ASIC_RUN_DIR)
ifneq ($(strip $(BOOT_ROM_INIT_FILE)),)
ASIC_ARGS += --override-config 'SYNTH_PARAMETERS=BOOT_ROM_INIT_FILE="$(BOOT_ROM_INIT_ABS)"'
endif
ASIC_ARGS += $(foreach override,$(OVERRIDES),--override-config '$(override)')
ifneq ($(strip $(PDK_ROOT)),)
ASIC_ARGS += --manual-pdk --pdk-root $(PDK_ROOT)
endif

STAGES_PY := python3 scripts/flow/stages.py
REPORT_PY := python3 scripts/reporting/report.py
# Physical-design stages, in order; keep in step with scripts/flow/stages.py.
STAGES := lint synthesis pre_pnr floorplan padring macro_place pdn placement cts \
	global_route detailed_route timing streamout finishing drc lvs signoff_checks

# LibreLane prints one "Skipping step" message per step outside the requested
# range; hide them (and their wrapped continuation lines) on screen only.
CONSOLE_FILTER := /Skipping step|Gating variable/ {skip=1; next} skip && /^          / {next} {skip=0; print; fflush()}

# Run LibreLane, keep its console output under <run>/logs/ and write the report
# even when the flow fails. $(1): log name, $(2): command printing extra arguments.
define run_flow
	@set -o pipefail; \
	extra="$$($(2))" || exit $$?; \
	mkdir -p "$(ASIC_RUN_DIR)/logs"; \
	log="$(ASIC_RUN_DIR)/logs/$$(date +%Y%m%d-%H%M%S)-$(1).log"; \
	echo "==> $(1): run '$(RUN_TAG)', console log $$log"; \
	$(LIBRELANE) $(ASIC_ARGS) $$extra "$(ASIC_CONFIG)" 2>&1 | tee "$$log" | awk '$(CONSOLE_FILTER)'; status=$$?; \
	$(REPORT_PY) "$(ASIC_RUN_DIR)" || true; \
	exit $$status
endef

.PHONY: all check-config sync-filelist check-tools check-rom-image prepare-run-dir test test-config test-padring lint synth run rtl2gds \
	upto stage resume stages report status check-pdn check-xor rtl_lint route post_route_timing signoff $(STAGES) \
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
	python3 scripts/configuration/prepare_config.py --config "$(CONFIG)" --output-dir "$(ASIC_RUN_DIR)" --pdk-root "$(PDK_ROOT)" \
		--record 'librelane_image=$(LIBRELANE_IMAGE)' \
		--record 'rom_image=$(BOOT_ROM_INIT_ABS)' \
		--record 'overrides=$(OVERRIDES)'

test-padring:
	tclsh tests/padring_connectivity.test.tcl

test-config:
	python3 -m unittest discover -s tests -p 'test_*.py'

# Host-side unit tests that need neither the PDK nor Docker.
test: test-config test-padring

# The complete flow, from lint to the signoff checks.
run: check-config check-tools prepare-run-dir
	$(call run_flow,rtl2gds,true)

rtl2gds: run

signoff: rtl2gds

# One physical-design stage, starting from the state of the previous stage of the
# same RUN_TAG (or from STATE=<path to a state_out.json>).
$(STAGES): check-config check-tools prepare-run-dir
	$(call run_flow,$@,$(STAGES_PY) args $@ --run-dir "$(ASIC_RUN_DIR)" $(if $(strip $(STATE)),--state "$(STATE)"))

rtl_lint: lint
route: detailed_route
post_route_timing: timing

# All stages from lint up to and including STAGE.
upto: check-config check-tools prepare-run-dir
	@test -n "$(STAGE)" || { echo "ERROR: set STAGE to a stage name (make stages)" >&2; exit 2; }
	$(call run_flow,upto-$(STAGE),$(STAGES_PY) upto $(STAGE))

synth:
	$(MAKE) upto STAGE=synthesis RUN_TAG="$(RUN_TAG)"

# Any LibreLane step range; FROM_STEP starts from the state preceding that step.
stage: check-config check-tools prepare-run-dir
	@test -n "$(TO_STEP)" || { echo "ERROR: set TO_STEP to a LibreLane step ID" >&2; exit 2; }
	$(call run_flow,stage,$(if $(strip $(FROM_STEP)),$(STAGES_PY) range --from $(FROM_STEP) --to $(TO_STEP) --run-dir "$(ASIC_RUN_DIR)",echo --to $(TO_STEP)))

resume:
	@test -n "$(FROM_STEP)" || { echo "ERROR: set FROM_STEP to the step to resume from" >&2; exit 2; }
	@test -n "$(TO_STEP)" || { echo "ERROR: set TO_STEP to the step to stop at" >&2; exit 2; }
	$(MAKE) stage FROM_STEP="$(FROM_STEP)" TO_STEP="$(TO_STEP)" RUN_TAG="$(RUN_TAG)"

stages:
	@$(STAGES_PY) list

# Report and status default to the newest run when RUN_TAG is not given.
REPORT_TARGET = $(if $(filter file undefined,$(RUN_TAG_ORIGIN)),--runs-dir "$(RUNS_DIR)","$(ASIC_RUN_DIR)")

report:
	@$(REPORT_PY) $(REPORT_TARGET)

status:
	@$(REPORT_PY) $(REPORT_TARGET) --status

# Geometric connectivity of VPWR/VGND in the run's power grid (needs Docker).
check-pdn:
	@odb=$$(ls -t $(ASIC_RUN_DIR)/*-openroad-generatepdn/*.odb 2>/dev/null | head -1); \
	test -n "$$odb" || { echo "ERROR: run 'make pdn RUN_TAG=$(RUN_TAG)' first" >&2; exit 2; }; \
	docker run --rm -v $(REPO_ROOT):$(REPO_ROOT) -v $(ASIC_RUN_DIR):$(ASIC_RUN_DIR) $(LIBRELANE_IMAGE) \
		openroad -python -exit $(CURDIR)/scripts/reporting/pdn_connectivity.py "$$odb" VPWR VGND

# Evidence for the waived XOR check: all differences lie inside the SRAM macros.
check-xor:
	@python3 scripts/reporting/xor_location.py "$(ASIC_RUN_DIR)"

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
	@echo "ASIC RTL-to-GDS targets (guide: doc/RTL2GDS_GUIDE.md)"
	@echo "Preparation:"
	@echo "  make check-config    Validate RTL, filelist and SDC inputs"
	@echo "  make sync-filelist   Update VERILOG_FILES in config.json from auriga_asic.f"
	@echo "  make check-tools     Verify the LibreLane executable is available"
	@echo "  make test            Host-side unit tests (config, stages, report, pad ring)"
	@echo "  make sim             Integrated SoC wrapper smoke simulation"
	@echo "  make sim-all         All system Verilator tests of the Auriga repository"
	@echo "Whole flow:"
	@echo "  make rtl2gds         Lint to signoff checks (aliases: run, signoff)"
	@echo "  make upto STAGE=<s>  Lint up to stage <s> (make synth = upto synthesis)"
	@echo "Single stages, in this order, each continuing RUN_TAG from the previous one:"
	@echo "  $(STAGES)" | fold -s -w 72 | sed '2,$$s/^/  /'
	@echo "  Aliases: rtl_lint=lint, route=detailed_route, post_route_timing=timing"
	@echo "Step ranges:"
	@echo "  make stage TO_STEP=<id> [FROM_STEP=<id>]"
	@echo "  make resume FROM_STEP=<id> TO_STEP=<id> RUN_TAG=<tag>"
	@echo "Results:"
	@echo "  make stages          List the stages and their LibreLane steps"
	@echo "  make status [RUN_TAG=<tag>]  Stage table of a run (default: newest)"
	@echo "  make report [RUN_TAG=<tag>]  Full report, saved to <run>/report/summary.md"
	@echo "  make check-pdn RUN_TAG=<tag> Geometric power-grid connectivity"
	@echo "  make check-xor RUN_TAG=<tag> Locate Magic/KLayout GDS differences"
	@echo "Variables: RUN_TAG, RUNS_DIR, STATE, OVERRIDES, BOOT_ROM_INIT_FILE, JOBS,"
	@echo "  PDK_ROOT (default /usr/local/share/pdk), PDK, SCL, FLOW, FROM_STEP,"
	@echo "  TO_STEP, STAGE, LIBRELANE, LIBRELANE_FLAGS"
