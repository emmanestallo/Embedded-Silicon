* EMIRTool 0.15.0, initial deck of mycell
simulator lang=spice lookup=spectre
.options POST=1
.options parhier=local
.options model_bin_closest=1

.temp 125
.tran 10n 2.5u

simulator lang=spectre
include models.list
simulator lang=spice lookup=spectre

.option xa_cmd="load_vector_file -file mycell.vec"
.option xa_cmd="set_vector_option -vec_mode hsim"
.option xa_cmd="load_ba_file -file ../verification/LPE_RUNS/mycell_20261223/mycell_rcbest_125C.pwr.spf"
*.option xa_cmd="set_powernet_option -report 1"
*.option xa_cmd="set_powernet_option -supply_node XI0.VDD"
*.option xa_cmd="set_ra_net -selectnet VDD"
*.option xa_cmd="set_ra_net_type -pwnet VDD"

.include ../verification/CDLOUT/mycell.cdl
.include I0.subckt

vvss VSS 0 dc=0
vvdd VDD 0 dc=0.9

.probe v(*)
.probe tran i(v*)
.probe tran isub(XI0.VDD)
