#!/bin/sh
# run_check.sh: check a batch of certificates on a host against the files of one git tree.
#
#   sh run_check.sh <host> <tree> <batch-dir>
#
#   host       ssh host that runs Jasper
#   tree       git tree or commit; it is shipped whole, and the checker, the setup scripts and
#              every source are read from that copy
#   batch-dir  local directory with a file "jobs" and, for the job on line N of it, a
#              directory N with certificate.tcl and its observer files. A jobs line is
#              "<setup> [NAME=VALUE]...": the benchmark setup script, a path in the tree, and
#              the environment settings for it.
#
# All jobs of a batch run at the same time, so the caller bounds the load by the batch size.
# Prints the tree id and the remote work directory (kept, with run/<N>/jg.log), then for each
# job a line "CHECK <N> <setup> [NAME=VALUE]..." followed by the verdict of check.tcl, whose
# first line is "VERDICT PASS" or "VERDICT FAIL <reason>".
#
# Example:
#   echo "harness/proof-check/setup_lrgmin.tcl CHECK_BENCH=data/custom/lrgmin-hard/ex15_ebmc.sv" \
#       > batch/jobs && cp -r certs/ex15 batch/1 && sh run_check.sh vlsi-72 "$tree" batch
set -eu

REMOTE_TMP=/tmp
SSH="ssh -o BatchMode=yes -o ServerAliveInterval=30 -o ServerAliveCountMax=6"
host=$1
tree=$(git rev-parse "$2^{tree}")
batch=$3
case "$host $(tr '\n' ' ' < "$batch/jobs")" in *[!A-Za-z0-9_./=\ -]*)
    echo "run_check.sh: unsafe character in an argument" >&2
    exit 2 ;;
esac

work=$($SSH "$host" mktemp -d "$REMOTE_TMP/proof-check.XXXXXXXX")
git archive "$tree" | $SSH "$host" tar -x -C "$work"
tar --no-xattrs -c -C "$batch" . | $SSH "$host" "mkdir $work/cert && tar -x -C $work/cert"
echo "TREE $tree"
echo "WORK $host:$work"
$SSH "$host" sh "$work/harness/proof-check/remote_check.sh" "$work"
