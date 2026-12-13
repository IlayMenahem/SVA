// Top: ibex_ex_block (ALU + multiplier/divider) with RV32M = @RV32M@, driven the way Ibex's
// ID stage drives it when there is no writeback stage (ibex_top's default).
//
// Environment (no assumes; every input below is free):
// - One instruction at a time. When the unit is idle, or in the cycle it reports a result
//   (ex_valid_o), start_i may issue the next instruction: kind_i picks one of the eight RV32M
//   instructions, a_i/b_i are rs1/rs2 and dit_i is the data-independent-timing CSR bit. All are
//   held until ex_valid_o, as Ibex's ID stage holds a multicycle instruction.
// - mult_en/div_en and mult_sel/div_sel are high while the instruction executes, operator and
//   signed mode come from Ibex's decoder table, the ALU operator is the decoder's default for
//   these instructions (ALU_SLTU) and its operands are rs1/rs2.
// - The intermediate value registers imd_val_q are modeled as in ibex_id_stage.
// - multdiv_ready_id_i is 1, as ibex_wb_stage sets ready_wb_o without a writeback stage.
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
  input  logic [31:0] b_i,
  input  logic        dit_i
);
  import ibex_pkg::*;

  wire rst_n = ~rst;

  logic        busy;
  logic [2:0]  kind;
  logic [31:0] a, b;
  logic        dit;
  logic        ex_valid;
  logic [31:0] result;
  wire         done = busy & ex_valid;

  always_ff @(posedge clock) begin
    if (!rst_n) begin
      busy <= 1'b0;
    end else if (!busy || done) begin
      busy <= start_i;
      kind <= kind_i;
      a    <= a_i;
      b    <= b_i;
      dit  <= dit_i;
    end
  end

  md_op_e     operator;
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

  logic [33:0] imd_val_q[2];
  logic [33:0] imd_val_d[2];
  logic [1:0]  imd_val_we;
  for (genvar i = 0; i < 2; i++) begin : g_imd_val
    always_ff @(posedge clock or negedge rst_n) begin
      if (!rst_n) begin
        imd_val_q[i] <= '0;
      end else if (imd_val_we[i]) begin
        imd_val_q[i] <= imd_val_d[i];
      end
    end
  end

  ibex_ex_block #(
    .RV32M          (@RV32M@),
    .RV32B          (RV32BNone),
    .BranchTargetALU(1'b0)
  ) ex_block_i (
    .clk_i                (clock),
    .rst_ni               (rst_n),
    .alu_operator_i       (ALU_SLTU),
    .alu_operand_a_i      (a),
    .alu_operand_b_i      (b),
    .bt_a_operand_i       (32'h0),
    .bt_b_operand_i       (32'h0),
    .multdiv_operator_i   (operator),
    .mult_en_i            (is_mult),
    .div_en_i             (is_div),
    .mult_sel_i           (is_mult),
    .div_sel_i            (is_div),
    .multdiv_signed_mode_i(signed_mode),
    .multdiv_operand_a_i  (a),
    .multdiv_operand_b_i  (b),
    .multdiv_ready_id_i   (1'b1),
    .data_ind_timing_i    (dit),
    .imd_val_we_o         (imd_val_we),
    .imd_val_d_o          (imd_val_d),
    .imd_val_q_i          (imd_val_q),
    .alu_adder_result_ex_o(),
    .result_ex_o          (result),
    .branch_target_o      (),
    .branch_decision_o    (),
    .ex_valid_o           (ex_valid)
  );

  property prop;
    @(posedge clock) done && kind == 3'd0 |-> result == a * b;
  endproperty
endmodule
