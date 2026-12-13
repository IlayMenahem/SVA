#!/bin/sh
# build_trees.sh: write the benchmark trees of the audit as refs/proof-check/<suite>.
#
#   sh experiments/proof_audit/build_trees.sh <scratch-dir>
#
# Run from the repository root. Every tree holds the checker (check.tcl, remote_check.sh) and
# one benchmark, so the trees must be rebuilt after the checker changes.
#   lrgmin-hard       data/custom/lrgmin-hard and setup_lrgmin.tcl
#   rvf-nerv          generated NERV harness, riscv-formal c992aa61 (data/custom/riscv-formal-nerv)
#   rvf-ibex          generated Ibex harness, the same riscv-formal, Ibex 4dd3932a (data/raw/ibex)
#   rvf-ibex-divrem   as rvf-ibex with the riscv-formal of RVF_DIVREM (commit RVF_DIVREM_COMMIT)
#   mul-module        data/custom/mul-module (experiments/mul_module) and setup_lrgmin.tcl
# Prints one "<suite> <tree id>" line per tree.
set -eu

RVF_DIVREM=${RVF_DIVREM:-../riscv-formal}
RVF_DIVREM_COMMIT=3b17943
PYTHON=${PYTHON:-/opt/homebrew/bin/python3.12}
RVF=data/custom/riscv-formal-nerv
PRIM=data/raw/ibex/vendor/lowrisc_ip
scratch=$1

tree() {
    name=$1
    shift
    echo "$name $(harness/proof-check/benchmark_tree.py "$name" \
        harness/proof-check/check.tcl=harness/proof-check/check.tcl \
        harness/proof-check/remote_check.sh=harness/proof-check/remote_check.sh "$@")"
}

ibex_tree() {
    tree "$1" rvf/harness="$2" rvf/src/riscv-formal="$3" \
        rvf/src/ibex/rtl=data/raw/ibex/rtl \
        rvf/src/ibex/vendor/lowrisc_ip/ip/prim/rtl=$PRIM/ip/prim/rtl \
        rvf/src/ibex/vendor/lowrisc_ip/ip/prim_generic/rtl=$PRIM/ip/prim_generic/rtl \
        rvf/src/ibex/vendor/lowrisc_ip/dv/sv/dv_utils=$PRIM/dv/sv/dv_utils
}

harness() {
    rm -rf "$scratch/harness-$1"
    "$PYTHON" harness/riscv-formal/gen_harness.py --core "$2" --rvf-src "$3" \
        --out "$scratch/harness-$1" > /dev/null
}

mkdir -p "$scratch"
tree lrgmin-hard harness/proof-check/setup_lrgmin.tcl=harness/proof-check/setup_lrgmin.tcl \
    data/custom/lrgmin-hard=data/custom/lrgmin-hard
tree mul-module harness/proof-check/setup_lrgmin.tcl=harness/proof-check/setup_lrgmin.tcl \
    data/custom/mul-module=data/custom/mul-module

harness nerv nerv $RVF
tree rvf-nerv rvf/harness="$scratch/harness-nerv" rvf/src/riscv-formal=$RVF

harness ibex ibex $RVF
ibex_tree rvf-ibex "$scratch/harness-ibex" $RVF

rm -rf "$scratch/rvf-divrem"
mkdir -p "$scratch/rvf-divrem"
git -C "$RVF_DIVREM" archive $RVF_DIVREM_COMMIT | tar -x -C "$scratch/rvf-divrem"
harness ibex-divrem ibex "$scratch/rvf-divrem"
ibex_tree rvf-ibex-divrem "$scratch/harness-ibex-divrem" "$scratch/rvf-divrem"
