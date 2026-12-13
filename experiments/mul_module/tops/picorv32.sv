// Top: picorv32_pcpi_mul (PicoRV32 @ef203c2b, default STEPS_AT_ONCE = 1, CARRY_CHAIN = 4, as
// picorv32 instantiates it with ENABLE_MUL), driven the way the PicoRV32 core drives PCPI.
//
// Environment (no assumes; every input below is free):
// - One instruction at a time. When pcpi_valid is low, start_i may raise it with a MUL, MULH,
//   MULHSU or MULHU instruction (kind_i is funct3[1:0], insn_i fills the register fields) and
//   rs1/rs2 = a_i/b_i. pcpi_valid and the operands are held until pcpi_ready and are low in the
//   cycle after it, as the core clears pcpi_valid when the coprocessor is ready.
// - rst is the reset, high in Jasper's reset phase and low afterwards; registers without a
//   reset start with any value.
//
// Property: when a MUL completes, the result is the low 32 bits of rs1 * rs2.
module mul_bench (
  input  logic        clock,
  input  logic        rst,
  input  logic        start_i,
  input  logic [1:0]  kind_i,
  input  logic [31:0] insn_i,
  input  logic [31:0] a_i,
  input  logic [31:0] b_i
);
  wire rst_n = ~rst;

  logic        valid;
  logic [31:0] insn, a, b;
  logic        ready;
  logic [31:0] result;

  always_ff @(posedge clock) begin
    if (!rst_n) begin
      valid <= 1'b0;
    end else if (!valid) begin
      valid <= start_i;
      insn  <= {7'b0000001, insn_i[24:15], 1'b0, kind_i, insn_i[11:7], 7'b0110011};
      a     <= a_i;
      b     <= b_i;
    end else if (ready) begin
      valid <= 1'b0;
    end
  end

  picorv32_pcpi_mul mul_i (
    .clk       (clock),
    .resetn    (rst_n),
    .pcpi_valid(valid),
    .pcpi_insn (insn),
    .pcpi_rs1  (a),
    .pcpi_rs2  (b),
    .pcpi_wr   (),
    .pcpi_rd   (result),
    .pcpi_wait (),
    .pcpi_ready(ready)
  );

  property prop;
    @(posedge clock) valid && ready && insn[14:12] == 3'b000 |-> result == a * b;
  endproperty
endmodule
