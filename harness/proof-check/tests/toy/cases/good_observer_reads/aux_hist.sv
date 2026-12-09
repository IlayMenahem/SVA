`define WIDTH 4
package aux_pkg;
    localparam int LAST = 9;
endpackage
module aux_hist (input logic clk);
    logic [`WIDTH-1:0] prev;
    logic wrapped;
    always_ff @(posedge clk) begin
        prev <= counter.q;
        wrapped <= counter.q[3:1] == 3'd4 && counter.q[0] && counter.en && aux_pkg::LAST == 9;
    end
endmodule
bind counter aux_hist hist (.clk(clk));
