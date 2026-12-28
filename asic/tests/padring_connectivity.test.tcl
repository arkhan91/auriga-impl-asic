#!/usr/bin/env tclsh

proc connect_by_abutment {} {}
proc make_io_sites {args} { set ::io_site_args $args }
proc add_global_connection {args} {}
proc global_connect {args} {}

namespace eval ord {
    proc get_db_block {} { return block }
}
proc block {method} {
    if {$method ne "getInsts"} { error "Unexpected block method: $method" }
    return ring_inst
}
proc ring_inst {method} {
    switch -- $method {
        getName { return $::instance_name }
        getITerms { return {power_term ground_term} }
        default { error "Unexpected instance method: $method" }
    }
}
proc power_term {method} {
    switch -- $method {
        getMTerm { return power_pin }
        getNet { return $::power_net }
        default { error "Unexpected terminal method: $method" }
    }
}
proc ground_term {method} {
    switch -- $method {
        getMTerm { return ground_pin }
        getNet { return ground_net }
        default { error "Unexpected terminal method: $method" }
    }
}
proc power_pin {method} { return VCCD }
proc ground_pin {method} { return VSSIO }
proc primary_net {method} { return VPWR }
proc wrong_net {method} { return vddio }
proc ground_net {method} { return vssio }

# The LibreLane pad configuration is not needed to exercise the hook itself.
rename source tcl_source
proc source {path} {
    if {[string match */openroad/common/pad_cfg.tcl $path]} { return }
    uplevel 1 [list tcl_source $path]
}
set ::env(SCRIPTS_DIR) /test
source [file join [file dirname [info script]] .. scripts padring pad_cfg.tcl]

make_io_sites -horizontal_site H -vertical_site V -corner_site C -offset 13
foreach option {-rotation_horizontal -rotation_vertical -rotation_corner} {
    set index [lsearch -exact $io_site_args $option]
    if {$index < 0 || [lindex $io_site_args [expr {$index + 1}]] ne "R180"} {
        error "make_io_sites must pass $option R180, got: $io_site_args"
    }
}

set instance_name IO_CORNER_NORTH_WEST_INST
set power_net primary_net
connect_by_abutment

foreach {name net expected} {
    IO_CORNER_NORTH_WEST_INST NULL {expected VPWR, got unconnected}
    IO_FILL_IO_NORTH_0_0 wrong_net {expected VPWR, got vddio}
} {
    set instance_name $name
    set power_net $net
    if {![catch {connect_by_abutment} message] || [string first $expected $message] < 0} {
        error "Expected '$expected', got '$message'"
    }
}
set instance_name u_gpio_pad_00
connect_by_abutment
puts "Pad-ring connectivity checks passed"
