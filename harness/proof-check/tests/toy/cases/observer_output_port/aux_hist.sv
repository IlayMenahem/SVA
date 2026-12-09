module aux_hist (input logic clk, input logic [3:0] q, output logic [3:0] fixed);
    logic [3:0] prev;
    always_ff @(posedge clk) prev <= q;
    assign fixed = 4'd0;
endmodule
bind counter aux_hist hist (.clk(clk), .q(q), .fixed(k));
