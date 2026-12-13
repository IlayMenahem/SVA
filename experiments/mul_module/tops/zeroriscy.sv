// Top: zeroriscy_ex_block (ALU + multiplier/divider) with RV32M = 1 and MULT_TYPE = @MULT_TYPE@
// (@MULT_NAME@), driven the way zero-riscy's ID stage drives it.
//
// Environment (no assumes; every input below is free):
// - One instruction at a time. When the unit is idle, or in the cycle it reports a result
//   (ex_ready_o), start_i may issue the next instruction: kind_i picks one of the eight RV32M
//   instructions, a_i/b_i are rs1/rs2. They are held until ex_ready_o, as zero-riscy's ID stage
//   holds a multicycle instruction (WAIT_MULTICYCLE).
// - mult_en/div_en are high while the instruction executes, operator and signed mode come from
//   zero-riscy's decoder table, the ALU operator is the decoder's default for these
//   instructions (ALU_SLTU) and its operands are rs1/rs2. No LSU operation.
// - rst is the reset, high in Jasper's reset phase and low afterwards; registers without a
//   reset start with any value.
//
// Property: when a MUL completes, the result is the low 32 bits of rs1 * rs2.
module mul_bench (
  input  logic        clock,
  input  logic        rst,
  input  logic        start_i,
  input  logic [2:0]  kind_i,
  input  logic [31:0] a_i,
  input  logic [31:0] b_i
);
  import zeroriscy_defines::*;

  wire rst_n = ~rst;

  logic        busy;
  logic [2:0]  kind;
  logic [31:0] a, b;
  logic        ex_ready;
  logic [31:0] result;
  wire         done = busy & ex_ready;

  always_ff @(posedge clock) begin
    if (!rst_n) begin
      busy <= 1'b0;
    end else if (!busy || done) begin
      busy <= start_i;
      kind <= kind_i;
      a    <= a_i;
      b    <= b_i;
    end
  end

  logic [1:0] operator;
  logic [1:0] signed_mode;
  always_comb begin
    unique case (kind)
      3'd0: begin operator = MD_OP_MULL; signed_mode = 2'b00; end  // mul
      3'd1: begin operator = MD_OP_MULH; signed_mode = 2'b11; end  // mulh
      3'd2: begin operator = MD_OP_MULH; signed_mode = 2'b01; end  // mulhsu
      3'd3: begin operator = MD_OP_MULH; signed_mode = 2'b00; end  // mulhu
      3'd4: begin operator = MD_OP_DIV;  signed_mode = 2'b11; end  // div
      3'd5: begin operator = MD_OP_DIV;  signed_mode = 2'b00; end  // divu
      3'd6: begin operator = MD_OP_REM;  signed_mode = 2'b11; end  // rem
      default: begin operator = MD_OP_REM; signed_mode = 2'b00; end  // remu
    endcase
  end
  wire is_mult = busy & ~kind[2];
  wire is_div  = busy &  kind[2];

  zeroriscy_ex_block #(.RV32M(1)) ex_block_i (
    .clk                  (clock),
    .rst_n                (rst_n),
    .alu_operator_i       (ALU_SLTU),
    .multdiv_operator_i   (operator),
    .mult_en_i            (is_mult),
    .div_en_i             (is_div),
    .alu_operand_a_i      (a),
    .alu_operand_b_i      (b),
    .multdiv_signed_mode_i(signed_mode),
    .multdiv_operand_a_i  (a),
    .multdiv_operand_b_i  (b),
    .alu_adder_result_ex_o(),
    .regfile_wdata_ex_o   (result),
    .jump_target_o        (),
    .branch_decision_o    (),
    .lsu_en_i             (1'b0),
    .lsu_ready_ex_i       (1'b0),
    .ex_ready_o           (ex_ready)
  );

  property prop;
    @(posedge clock) done && kind == 3'd0 |-> result == a * b;
  endproperty
endmodule
