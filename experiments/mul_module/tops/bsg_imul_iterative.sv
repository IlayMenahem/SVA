// Top: bsg_imul_iterative (BaseJump STL, width_p = 32).
//
// Environment (no assumes; every input below is free):
// - A request (v_i with operands, signedness flags and gets_high_part_i) is taken when v_i and
//   ready_and_o are both high; the top records it.
// - The consumer may take a result (yumi_i) only while v_o is high.
// - rst is the reset, high in Jasper's reset phase and low afterwards; registers without a
//   reset start with any value.
//
// Property: when the result of a low-part request is valid, it is the low 32 bits of
// opA * opB (the same for signed and unsigned operands).
module mul_bench (
  input  logic        clock,
  input  logic        rst,
  input  logic        v_i,
  input  logic [31:0] a_i,
  input  logic [31:0] b_i,
  input  logic        signed_a_i,
  input  logic        signed_b_i,
  input  logic        high_i,
  input  logic        yumi_raw_i
);
  wire rst_n = ~rst;

  logic        ready, v_o;
  logic [31:0] result;
  wire         yumi = yumi_raw_i & v_o;

  logic [31:0] a, b;
  logic        high, pending;
  always_ff @(posedge clock) begin
    if (!rst_n) begin
      pending <= 1'b0;
    end else if (v_i && ready) begin
      pending <= 1'b1;
      a       <= a_i;
      b       <= b_i;
      high    <= high_i;
    end else if (yumi) begin
      pending <= 1'b0;
    end
  end

  bsg_imul_iterative #(.width_p(32)) mul_i (
    .clk_i           (clock),
    .reset_i         (~rst_n),
    .v_i             (v_i),
    .ready_and_o     (ready),
    .opA_i           (a_i),
    .signed_opA_i    (signed_a_i),
    .opB_i           (b_i),
    .signed_opB_i    (signed_b_i),
    .gets_high_part_i(high_i),
    .v_o             (v_o),
    .result_o        (result),
    .yumi_i          (yumi)
  );

  property prop;
    @(posedge clock) pending && v_o && !high |-> result == a * b;
  endproperty
endmodule
