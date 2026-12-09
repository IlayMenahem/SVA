module aux_hist (input logic clk, input logic [3:0] q);
    logic [3:0] prev;
    always_ff @(posedge clk) prev <= q;
endmodule
bind counter aux_hist hist (.clk(clk), .q(q));
module counter (
    input  logic       clk,
    input  logic       rst,
    input  logic       en,
    input  logic [3:0] k,
    output logic [3:0] q
);
    always_ff @(posedge clk) begin
        if (rst) begin
            q <= 4'd0;
        end else if (en) begin
            q <= (q == 4'd4) ? 4'd0 : q + 4'd1;
        end
    end
endmodule
