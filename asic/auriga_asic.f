# ASIC filelist for the Auriga chip: the technology-independent design plus the
# Sky130 implementation files. Paths are relative to this file. This list is the
# source of truth for VERILOG_FILES in config.json (make sync-filelist updates it,
# make check-config verifies it).
#
# The design never mentions a technology. The Sky130 SRAM macros, clock-gating cell and
# I/O pad cells enter only through the three files at the end: the RAM array and the
# clock gate replace the behavioral ones (hw/memory/memory_sim.f and
# hw/system/system_sim.f are deliberately not listed) and the pad ring wraps auriga_chip.
-F ../auriga/hw/interconnects/tilelink/tilelink.f
-F ../auriga/hw/core/core.f
-F ../auriga/hw/debug/jtag/jtag.f
-F ../auriga/hw/memory/memory.f
-F ../auriga/hw/dma/dma.f
-F ../auriga/hw/peripherals/peripherals.f
-F ../auriga/hw/system/system.f
-F ../auriga/hw/auriga/auriga.f
rtl/auriga_ram_array_sky130.sv
rtl/auriga_clock_gate_sky130.sv
rtl/auriga_asic_wrapper.sv
