// Top: bsg_mul_array (BaseJump STL), width_p = 32, unsigned, with pipeline registers after rows
// 7, 15 and 23 (pipeline_p = 31'h00808080), so a product takes 3 enabled cycles.
//
// Environment (no assumes; every input below is free):
// - v_i is the pipeline's advance enable; a_i/b_i are sampled on every cycle with v_i high.
//   The top keeps the operands of the last three such cycles.
// - rst is the reset, high in Jasper's reset phase and low afterwards; registers without a
//   reset start with any value.
//
// Property: once three operand pairs have entered, the output is the full 64-bit product of the
// pair that entered three enabled cycles ago.
module mul_bench (
  input  logic        clock,
  input  logic        rst,
  input  logic        v_i,
  input  logic [31:0] a_i,
  input  logic [31:0] b_i
);
  wire rst_n = ~rst;

  logic [63:0] o;
  logic [31:0] a1, b1, a2, b2, a3, b3;
  logic [1:0]  filled;
  always_ff @(posedge clock) begin
    if (!rst_n) begin
      filled <= 2'd0;
    end else if (v_i) begin
      a1 <= a_i;
      b1 <= b_i;
      a2 <= a1;
      b2 <= b1;
      a3 <= a2;
      b3 <= b2;
      if (filled != 2'd3) filled <= filled + 2'd1;
    end
  end

  bsg_mul_array #(.width_p(32), .pipeline_p(31'h00808080)) mul_i (
    .clk_i(clock),
    .rst_i(~rst_n),
    .v_i  (v_i),
    .a_i  (a_i),
    .b_i  (b_i),
    .o    (o)
  );

  property prop;
    @(posedge clock) filled == 2'd3 |-> o == a3 * b3;
  endproperty
endmodule
