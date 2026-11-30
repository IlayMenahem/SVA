// Synchronous first-word-fall-through FIFO with a data-integrity assertion.
//
// Parameters: DEPTH is the number of entries (at least 2), WIDTH the data width in bits.
// Ports: wr_en/rd_en are ignored while full/empty; rd_data shows the oldest entry.
// track_en is a free verification input: it lets the checker pick which write to follow.
// The assertion a_data_integrity states that the followed entry leaves with the data written.
module fifo #(
    parameter DEPTH = 8,
    parameter WIDTH = 8
) (
    input  logic             clk,
    input  logic             rst_n,
    input  logic             wr_en,
    input  logic [WIDTH-1:0] wr_data,
    input  logic             rd_en,
    output logic [WIDTH-1:0] rd_data,
    output logic             full,
    output logic             empty,
    input  logic             track_en
);

  localparam PTR_W = $clog2(DEPTH);
  localparam COUNT_W = $clog2(DEPTH + 1);
  localparam logic [PTR_W-1:0] LAST_PTR = PTR_W'(DEPTH - 1);
  localparam logic [COUNT_W-1:0] FULL_COUNT = COUNT_W'(DEPTH);

  logic [WIDTH-1:0] mem[DEPTH];
  logic [PTR_W-1:0] wr_ptr = '0;
  logic [PTR_W-1:0] rd_ptr = '0;
  logic [COUNT_W-1:0] count = '0;

  logic push;
  logic pop;

  assign full = count == FULL_COUNT;
  assign empty = count == '0;
  assign push = wr_en && !full;
  assign pop = rd_en && !empty;
  assign rd_data = mem[rd_ptr];

  function automatic logic [PTR_W-1:0] next_ptr(input logic [PTR_W-1:0] ptr);
    return ptr == LAST_PTR ? '0 : ptr + 1'b1;
  endfunction

  always_ff @(posedge clk) begin
    if (push) mem[wr_ptr] <= wr_data;
  end

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      wr_ptr <= '0;
      rd_ptr <= '0;
      count  <= '0;
    end else begin
      if (push) wr_ptr <= next_ptr(wr_ptr);
      if (pop) rd_ptr <= next_ptr(rd_ptr);
      count <= count + COUNT_W'(push) - COUNT_W'(pop);
    end
  end

  logic tracking = 1'b0;
  logic [WIDTH-1:0] tracked_data;
  logic [COUNT_W-1:0] tracked_ahead;
  logic track_start;
  logic tracked_pop;

  assign track_start = track_en && push && !tracking;
  assign tracked_pop = tracking && pop && tracked_ahead == '0;

  always_ff @(posedge clk) begin
    if (!rst_n) begin
      tracking <= 1'b0;
    end else if (track_start) begin
      tracking      <= 1'b1;
      tracked_data  <= wr_data;
      tracked_ahead <= count - COUNT_W'(pop);
    end else if (tracked_pop) begin
      tracking <= 1'b0;
    end else if (tracking && pop) begin
      tracked_ahead <= tracked_ahead - 1'b1;
    end
  end

  a_data_integrity :
  assert property (@(posedge clk) disable iff (!rst_n) tracked_pop |-> rd_data == tracked_data);

endmodule
