module aux_hist (input logic clk, input logic [3:0] q);
    logic [3:0] prev;
    always_ff @(posedge clk) prev <= q;
endmodule
bind counter aux_hist hist (.clk(clk), .q(q));
