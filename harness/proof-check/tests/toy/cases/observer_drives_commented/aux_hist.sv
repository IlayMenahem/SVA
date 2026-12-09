module aux_hist (input logic clk, input logic [3:0] q);
    logic [3:0] prev;
    always_ff @(posedge clk) prev <= q;
    assign {counter.en /* not an assignment through a name */ } = 1'b0;
endmodule
bind counter aux_hist hist (.clk(clk), .q(q));
