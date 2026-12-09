# self_check.tcl: run check.tcl from a `jgu run` session, against a copy of the benchmark tree
# on the host. For agents checking a certificate before they hand it in; the result that
# counts is the one run_check.sh gets later on a dedicated host.
#
#   jgu run --run check-001 --timeout 3600 --tcl proof-check/self_check.tcl \
#       --sync proof-check --sync certs/ex15 --env BENCHMARK=llm_hard/benchmark \
#       --env SETUP=harness/proof-check/setup_lrgmin.tcl --env CERT=certs/ex15 \
#       --env CHECK_BENCH=data/custom/lrgmin-hard/ex15_ebmc.sv
#
#   BENCHMARK  directory of the benchmark tree, relative to the home directory on the host
#   SETUP      benchmark setup script, a path in the tree
#   CERT       directory of the certificate, as synced
#
# The verdict is fetched as jgu-runs/<run>/out/verdict.txt.

set benchmark $::env(HOME)/$::env(BENCHMARK)
set ::env(CHECK_ROOT) $benchmark
set ::env(CHECK_SETUP) $benchmark/$::env(SETUP)
set ::env(CHECK_CERT) [pwd]/$::env(CERT)/certificate.tcl
set ::env(RVF_HARNESS) $benchmark/rvf/harness
set ::env(RVF_SRC_ROOT) $benchmark/rvf/src
set checker [pwd]/proof-check/check.tcl

file mkdir out
cd out
source $checker
