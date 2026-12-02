// Extra premises of the unbounded harness (see README, "Premises"). gen_harness.py binds the
// ones a check needs into rvfi_testbench; `reset` is the checker's reset.

// The check is evaluated in at most one cycle, as in the bounded flow (check at cycle N).
module rvf_check_once (input clock, input reset, input check);
	reg seen;
	always @(posedge clock) begin
		if (reset)
			seen <= 1'b0;
		else if (check)
			seen <= 1'b1;
	end

	p_check_once: assume property (@(posedge clock) disable iff (reset) seen |-> !check);
endmodule

// The check is evaluated only at or after the trigger cycle, as in the bounded flow
// (trig at cycle T, check at cycle N >= T).
module rvf_check_after_trig (input clock, input reset, input check, input trig);
	reg trig_seen;
	always @(posedge clock) begin
		if (reset)
			trig_seen <= 1'b0;
		else if (trig)
			trig_seen <= 1'b1;
	end

	p_check_after_trig: assume property (@(posedge clock) disable iff (reset) check |-> trig || trig_seen);
endmodule

// Fewer than 2^64 - 1 retirements: rvfi_order never wraps.
module rvf_order_nowrap (input clock, input [63:0] order);
	p_order_nowrap: assume property (@(posedge clock) order != 64'hFFFF_FFFF_FFFF_FFFF);
endmodule

// A write to the counter under test never decreases it.
module rvf_csr_monotonic #(parameter WIDTH = 32) (
	input clock, input reset, input write, input [WIDTH-1:0] wdata, input [WIDTH-1:0] rdata
);
	p_csr_monotonic: assume property (@(posedge clock) disable iff (reset) write |-> wdata >= rdata);
endmodule

// The low word of the counter under test never reaches all ones, so it never wraps.
module rvf_counter_nowrap #(parameter WIDTH = 32) (input clock, input [WIDTH-1:0] counter);
	p_counter_nowrap: assume property (@(posedge clock) counter != {WIDTH{1'b1}});
endmodule

// A condition the core must keep, given as an expression by the core (counter_enabled: the
// counter under test is not inhibited).
module rvf_assume_condition (input clock, input condition);
	p_condition: assume property (@(posedge clock) condition);
endmodule

// A CSR instruction on the CSR under test does not trap (the checkers shadow it as executed).
module rvf_csr_no_trap (input clock, input reset, input csr_insn, input trap);
	p_csr_no_trap: assume property (@(posedge clock) disable iff (reset) csr_insn |-> !trap);
endmodule
