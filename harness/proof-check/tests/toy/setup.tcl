# Benchmark setup of the toy counter: one assume (k is rigid), three assert targets
# (never12 and k_stable hold, never5 has a counterexample) and one cover target.
analyze -sv12 $::env(CHECK_ROOT)/harness/proof-check/tests/toy/counter.sv
foreach file $check_aux { analyze -sv12 $file }
elaborate -top counter -disable_auto_bbox
clock clk
reset rst
assume -name k_rigid {##1 $stable(k)}
assert -name never12 {q != 4'd12}
assert -name never5 {q != 4'd5}
assert -name k_stable {##1 $stable(k)}
cover -name reach9 {q == 4'd9}

set check_targets [get_property_list -include {type {assert cover}}]
set check_protected {clk rst}
