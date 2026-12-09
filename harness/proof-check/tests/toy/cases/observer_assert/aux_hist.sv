module aux_hist (input logic clk, input logic [3:0] q);
    logic [3:0] prev;
    always_ff @(posedge clk) prev <= q;
    extra: assert property (@(posedge clk) q <= 9);
endmodule
bind counter aux_hist hist (.clk(clk), .q(q));
