// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 arkhan91
//
// Sky130 implementation of the Auriga clock gate: the library's latch-based integrated
// clock-gating cell with scan enable. It replaces the behavioral auriga_clock_gate of
// hw/system (listed there in system_sim.f, which the ASIC filelist leaves out) and keeps
// its interface: the enable is taken while the clock is low, so a gated clock never has a
// short pulse. OpenSTA checks the enable's timing from the cell's liberty model.
module auriga_clock_gate (
    input  logic clk_i,
    input  logic en_i,
    input  logic test_en_i,
    output logic clk_o
);
    // The cell's power pins are connected by the power network, not in RTL.
    /* verilator lint_off PINMISSING */
    (* keep *) sky130_fd_sc_hd__sdlclkp_4 u_icg (
        .CLK(clk_i),
        .GATE(en_i),
        .SCE(test_en_i),
        .GCLK(clk_o)
    );
    /* verilator lint_on PINMISSING */
endmodule : auriga_clock_gate
