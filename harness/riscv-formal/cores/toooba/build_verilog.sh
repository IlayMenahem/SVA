#!/bin/sh
# Build the Verilog of Toooba's mkProc (RVFI-DII, CORE_SMALL, CACHE_TEST) used by the riscv-formal harness.
#
# Usage: build_verilog.sh <work dir> <out dir>
#   <work dir>  fresh directory for the Toooba checkout and the bsc build
#   <out dir>   receives Verilog_RTL/ (generated), bsc_lib/ (bsc's Verilog primitives) and BUILD_INFO.txt;
#               upload it as $RVF_SRC_ROOT/toooba
#
# Needs: git, bsc (tested with 2026.07.1, Homebrew; BSC_LIB overrides its Verilog library dir), bluetcl, and a python3 on PATH that can `import yaml`
# (the build generates StatCounters.bsv with it).
#
# bsc 2026.07.1 rejects two things in the pinned sources, fixed without changing the hardware:
#   - BlueStuff/BlueAXI4: local functions and let-bindings used at two types (blueaxi4-bsc2026.patch
#     duplicates them);
#   - BlueStuff/BlueBasics/Dict.bsv: an incoherent instance match, compiled with
#     -incoherent-instance-matches (that file only).
set -eu

TOOOBA_COMMIT=190774cf815ded63c1eafc5a4bc4f7435db0cd3c
BUILD=builds/RV64ACDFIMSUxCHERI_Toooba_RVFI_DII_verilator
HERE=$(cd "$(dirname "$0")" && pwd)
WORK=$1
OUT=$2

python3 -c 'import yaml' || { echo "python3 on PATH needs PyYAML" >&2; exit 1; }
BSC_LIB=${BSC_LIB:-$(brew --prefix bsc)/libexec/lib/Verilog}
[ -d "$BSC_LIB" ] || { echo "bsc Verilog library not found; set BSC_LIB" >&2; exit 1; }

mkdir -p "$WORK" "$OUT"
git clone -q https://github.com/CTSRD-CHERI/Toooba.git "$WORK/Toooba"
cd "$WORK/Toooba"
git checkout -q "$TOOOBA_COMMIT"
for m in src_Verifier/BSV-RVFI-DII libs/BlueStuff libs/TagController libs/cheri-cap-lib \
         libs/RISCV_HPM_Events libs/WindCoreInterface; do
    git submodule update --init --recursive -q "$m"
done
git -C libs/BlueStuff/BlueAXI4 apply "$HERE/blueaxi4-bsc2026.patch"

cd "$BUILD"
export RISCY_HOME="$WORK/Toooba/src_Core/RISCY_OOO"
BSC_COMPILATION_FLAGS=-incoherent-instance-matches make build_dir/Dict.bo
make build_dir/Proc.bo

rm -rf "$OUT/Verilog_RTL" "$OUT/bsc_lib"
cp -r Verilog_RTL "$OUT/Verilog_RTL"
cp -r "$BSC_LIB" "$OUT/bsc_lib"
{
    echo "CTSRD-CHERI/Toooba $TOOOBA_COMMIT"
    git -C "$WORK/Toooba" submodule status --recursive | grep -v benchmarks
    echo "$(bsc -v 2>&1 | head -1)"
    echo "build: $BUILD, target build_dir/Proc.bo (mkProc), CORE_SMALL, CACHE_TEST"
    echo "patch: blueaxi4-bsc2026.patch; Dict.bsv compiled with -incoherent-instance-matches"
} > "$OUT/BUILD_INFO.txt"
