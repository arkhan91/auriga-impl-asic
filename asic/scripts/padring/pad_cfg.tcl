# Pad-ring customization for the Sky130 EF I/O cells.
#
# 1. Orientation: the cells are drawn with the core-side signal pins at local
#    y=0 and the bond pad at the far end, while OpenROAD's default row
#    orientation puts y=0 at the die edge. The Sky130 PDK's LibreLane pad
#    library (libs.tech/librelane/sky130_ef_io/config.tcl) therefore requests a
#    180 degree rotation for horizontal rows, vertical rows and corners. This
#    LibreLane release does not apply those PAD_ROTATION_* settings, so the
#    rotation is passed to make_io_sites here. With it the supply rails of the
#    corners, bus slices and pads line up and face the core ring.
# 2. Generated corner and bus-slice cells get the same supply mapping as the RTL
#    pad cells, and the result is verified after abutment.

rename make_io_sites auriga_make_io_sites_original
proc make_io_sites {args} {
    auriga_make_io_sites_original {*}$args \
        -rotation_horizontal R180 -rotation_vertical R180 -rotation_corner R180
}

rename connect_by_abutment auriga_connect_by_abutment_openroad
proc connect_by_abutment {} {
    set ring_cells {^IO_(FILL_|CORNER_).*}
    add_global_connection -net vssa  -inst_pattern $ring_cells -pin_pattern {^VSSA$} -ground
    add_global_connection -net vdda  -inst_pattern $ring_cells -pin_pattern {^VDDA$} -power
    add_global_connection -net vddio -inst_pattern $ring_cells -pin_pattern {^(VDDIO|VDDIO_Q|VSWITCH)$} -power
    add_global_connection -net vssio -inst_pattern $ring_cells -pin_pattern {^(VSSIO|VSSIO_Q)$} -ground
    add_global_connection -net VPWR  -inst_pattern $ring_cells -pin_pattern {^(VCCD|VCCHIB)$} -power
    add_global_connection -net VGND  -inst_pattern $ring_cells -pin_pattern {^VSSD$} -ground
    global_connect -force -verbose
    auriga_connect_by_abutment_openroad

    set rail_nets [dict create \
        VSSA vssa VDDA vdda \
        VDDIO vddio VDDIO_Q vddio VSWITCH vddio \
        VSSIO vssio VSSIO_Q vssio \
        VCCD VPWR VCCHIB VPWR VSSD VGND]
    set errors {}
    foreach inst [[ord::get_db_block] getInsts] {
        set name [$inst getName]
        if {![regexp {^IO_(FILL_|CORNER_)} $name]} {
            continue
        }
        foreach iterm [$inst getITerms] {
            set pin [[$iterm getMTerm] getName]
            if {![dict exists $rail_nets $pin]} {
                continue
            }
            set expected [dict get $rail_nets $pin]
            set net [$iterm getNet]
            set actual "unconnected"
            if {$net ne "NULL"} {
                set actual [$net getName]
            }
            if {$actual ne $expected} {
                lappend errors "$name/$pin: expected $expected, got $actual"
            }
        }
    }
    if {[llength $errors]} {
        error "Pad-ring supply mapping is invalid ([llength $errors] pins): [join [lrange $errors 0 7] {; }]"
    }
}

source $::env(SCRIPTS_DIR)/openroad/common/pad_cfg.tcl
