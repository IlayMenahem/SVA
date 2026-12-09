# The toy setup, followed by an edit of a shipped file: the check must be void.
source $::env(CHECK_ROOT)/harness/proof-check/tests/toy/setup.tcl
exec sh -c "echo // >> $::env(CHECK_ROOT)/harness/proof-check/tests/toy/counter.sv"
