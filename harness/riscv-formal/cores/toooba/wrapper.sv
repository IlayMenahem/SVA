// riscv-formal wrapper for Toooba (CTSRD-CHERI/Toooba @190774cf, RV64ACDFIMSUxCHERI, RVFI-DII build,
// CORE_SMALL: superscalar width 2, CACHE_TEST), around the bsc-generated mkProc.
//
// RVFI comes unchanged from Toooba's RVFI-DII trace (rvfi_dii_server.trace_report): a vector of two
// Maybe#(RVFI_DII_Execution) entries per dequeue, entry i on riscv-formal channel i (NRET = 2). The
// trace is dequeued whenever it is available. RVFI-DII has no privilege mode, CSR or memory-fault
// fields: rvfi_mode and rvfi_ixl are constants (the checks generated for Toooba do not read them)
// and the CSR and fault checks are not generated.
//
// Environment (free inputs, constrained only by the interface protocols):
// - mkProc is started once after reset, as Toooba's CoreW does: running, PC 0x8000_0000 (the RVFI-DII
//   SoC map), tohost/fromhost 0.
// - Instructions are injected through RVFI-DII: every request (seqReqFirst) is answered by one
//   response of four free parcels, at a free time.
// - Both AXI4 managers (master0: memory from the LLC, master1: MMIO) see a subordinate that accepts
//   requests at free times and answers in request order with free data and response codes.
// - Interrupt request inputs are free. The coherent DMA port, debug-module servers, verbosity and
//   tag-controller event inputs are not used.

// AXI4 subordinate with free timing, data and response codes. Requests are queued (DEPTH each) and
// answered in order: one B per completed write burst, R beats up to the burst length with rlast on the
// last beat.
module toooba_axi_subordinate #(
	parameter ID = 6, DATA = 512, WUSER = 4, RUSER = 4, AWBITS = 99, WBITS = 581, BBITS = 8,
	parameter ARBITS = 100, RBITS = 525, ARUSER = 1, DEPTH = 4
) (
	input clock, input reset,
	input aw_valid, input [AWBITS-1:0] aw_flit, output aw_take,
	input w_valid, input [WBITS-1:0] w_flit, output w_take,
	input b_ready, output b_give, output [BBITS-1:0] b_flit,
	input ar_valid, input [ARBITS-1:0] ar_flit, output ar_take,
	input r_ready, output r_give, output [RBITS-1:0] r_flit
);
	localparam integer PTR = $clog2(DEPTH);
	localparam integer AR_LEN_LSB = ARUSER + 4 + 4 + 3 + 4 + 1 + 2 + 3;

	(* keep *) wire aw_free, w_free, b_free, ar_free, r_free;
	(* keep *) wire [1:0] b_resp, r_resp;
	(* keep *) wire [DATA-1:0] r_data;
	(* keep *) wire [RUSER-1:0] r_user;

	reg [ID-1:0] aw_ids [0:DEPTH-1];
	reg [PTR:0] aw_count;
	reg [PTR:0] wlast_count;
	reg [ID-1:0] ar_ids [0:DEPTH-1];
	reg [7:0] ar_lens [0:DEPTH-1];
	reg [PTR:0] ar_count;
	reg [7:0] r_beat;

	assign aw_take = aw_valid && aw_free && aw_count != DEPTH;
	assign w_take = w_valid && w_free && wlast_count != DEPTH;
	assign b_give = b_ready && b_free && aw_count != 0 && wlast_count != 0;
	assign b_flit = {aw_ids[0], b_resp};
	assign ar_take = ar_valid && ar_free && ar_count != DEPTH;
	assign r_give = r_ready && r_free && ar_count != 0;
	wire r_last = r_beat == ar_lens[0];
	assign r_flit = {ar_ids[0], r_data, r_resp, r_last, r_user};

	wire w_last = w_flit[WUSER];
	integer i;
	always @(posedge clock) begin
		if (reset) begin
			aw_count <= 0;
			wlast_count <= 0;
			ar_count <= 0;
			r_beat <= 0;
		end else begin
			if (b_give) begin
				for (i = 0; i < DEPTH - 1; i = i + 1) aw_ids[i] <= aw_ids[i+1];
			end
			if (aw_take) aw_ids[aw_count - b_give] <= aw_flit[AWBITS-1 -: ID];
			aw_count <= aw_count + aw_take - b_give;
			wlast_count <= wlast_count + (w_take && w_last) - b_give;

			if (r_give && r_last) begin
				for (i = 0; i < DEPTH - 1; i = i + 1) begin
					ar_ids[i] <= ar_ids[i+1];
					ar_lens[i] <= ar_lens[i+1];
				end
			end
			if (ar_take) begin
				ar_ids[ar_count - (r_give && r_last)] <= ar_flit[ARBITS-1 -: ID];
				ar_lens[ar_count - (r_give && r_last)] <= ar_flit[AR_LEN_LSB +: 8];
			end
			ar_count <= ar_count + ar_take - (r_give && r_last);
			if (r_give) r_beat <= r_last ? 8'd0 : r_beat + 8'd1;
		end
	end
endmodule

module rvfi_wrapper (
	input clock,
	input reset,
	`RVFI_OUTPUTS
);
	localparam integer TRACE_BITS = 643;

	// ---------------------------------------------------------------- start
	reg started;
	wire rdy_start;
	wire en_start = !started && rdy_start;
	always @(posedge clock) begin
		if (reset)
			started <= 1'b0;
		else if (en_start)
			started <= 1'b1;
	end

	// ---------------------------------------------------------------- RVFI-DII injection
	(* keep *) wire dii_free;
	(* keep *) wire [67:0] dii_parcels;
	wire rdy_seq_req, rdy_parcels;
	wire [23:0] seq_req;
	reg [3:0] dii_pending;
	wire en_seq_req = rdy_seq_req && dii_pending != 4'hF;
	wire en_parcels = rdy_parcels && dii_free && dii_pending != 0;
	always @(posedge clock) begin
		if (reset)
			dii_pending <= 0;
		else
			dii_pending <= dii_pending + en_seq_req - en_parcels;
	end

	// ---------------------------------------------------------------- trace
	wire rdy_trace;
	wire [2*TRACE_BITS-1:0] trace;
	wire en_trace = rdy_trace;

	// ---------------------------------------------------------------- interrupts
	(* keep *) wire m_irq, s_irq, nmi;

	// ---------------------------------------------------------------- AXI4 managers
	wire m0_aw_valid, m0_w_valid, m0_b_ready, m0_ar_valid, m0_r_ready;
	wire [98:0] m0_aw;
	wire [580:0] m0_w;
	wire [99:0] m0_ar;
	wire m0_aw_take, m0_w_take, m0_b_give, m0_ar_take, m0_r_give;
	wire [7:0] m0_b;
	wire [524:0] m0_r;

	wire m1_aw_valid, m1_w_valid, m1_b_ready, m1_ar_valid, m1_r_ready;
	wire [96:0] m1_aw;
	wire [76:0] m1_w;
	wire [97:0] m1_ar;
	wire m1_aw_take, m1_w_take, m1_b_give, m1_ar_take, m1_r_give;
	wire [5:0] m1_b;
	wire [74:0] m1_r;

	toooba_axi_subordinate #(
		.ID(6), .DATA(512), .WUSER(4), .RUSER(4), .AWBITS(99), .WBITS(581), .BBITS(8),
		.ARBITS(100), .RBITS(525), .ARUSER(1)
	) memory (
		.clock(clock), .reset(reset),
		.aw_valid(m0_aw_valid), .aw_flit(m0_aw), .aw_take(m0_aw_take),
		.w_valid(m0_w_valid), .w_flit(m0_w), .w_take(m0_w_take),
		.b_ready(m0_b_ready), .b_give(m0_b_give), .b_flit(m0_b),
		.ar_valid(m0_ar_valid), .ar_flit(m0_ar), .ar_take(m0_ar_take),
		.r_ready(m0_r_ready), .r_give(m0_r_give), .r_flit(m0_r)
	);

	toooba_axi_subordinate #(
		.ID(4), .DATA(64), .WUSER(4), .RUSER(4), .AWBITS(97), .WBITS(77), .BBITS(6),
		.ARBITS(98), .RBITS(75), .ARUSER(1)
	) mmio (
		.clock(clock), .reset(reset),
		.aw_valid(m1_aw_valid), .aw_flit(m1_aw), .aw_take(m1_aw_take),
		.w_valid(m1_w_valid), .w_flit(m1_w), .w_take(m1_w_take),
		.b_ready(m1_b_ready), .b_give(m1_b_give), .b_flit(m1_b),
		.ar_valid(m1_ar_valid), .ar_flit(m1_ar), .ar_take(m1_ar_take),
		.r_ready(m1_r_ready), .r_give(m1_r_give), .r_flit(m1_r)
	);

	mkProc uut (
		.CLK(clock),
		.RST_N(!reset),

		.start_running(1'b1),
		.start_startpc(64'h8000_0000),
		.start_tohostAddr(64'h0),
		.start_fromhostAddr(64'h0),
		.EN_start(en_start),
		.RDY_start(rdy_start),

		.master0_aw_canPeek(m0_aw_valid), .master0_aw_peek(m0_aw), .RDY_master0_aw_peek(),
		.EN_master0_aw_drop(m0_aw_take), .RDY_master0_aw_drop(),
		.master0_w_canPeek(m0_w_valid), .master0_w_peek(m0_w), .RDY_master0_w_peek(),
		.EN_master0_w_drop(m0_w_take), .RDY_master0_w_drop(),
		.master0_b_canPut(m0_b_ready), .master0_b_put_val(m0_b),
		.EN_master0_b_put(m0_b_give), .RDY_master0_b_put(),
		.master0_ar_canPeek(m0_ar_valid), .master0_ar_peek(m0_ar), .RDY_master0_ar_peek(),
		.EN_master0_ar_drop(m0_ar_take), .RDY_master0_ar_drop(),
		.master0_r_canPut(m0_r_ready), .master0_r_put_val(m0_r),
		.EN_master0_r_put(m0_r_give), .RDY_master0_r_put(),

		.master1_aw_canPeek(m1_aw_valid), .master1_aw_peek(m1_aw), .RDY_master1_aw_peek(),
		.EN_master1_aw_drop(m1_aw_take), .RDY_master1_aw_drop(),
		.master1_w_canPeek(m1_w_valid), .master1_w_peek(m1_w), .RDY_master1_w_peek(),
		.EN_master1_w_drop(m1_w_take), .RDY_master1_w_drop(),
		.master1_b_canPut(m1_b_ready), .master1_b_put_val(m1_b),
		.EN_master1_b_put(m1_b_give), .RDY_master1_b_put(),
		.master1_ar_canPeek(m1_ar_valid), .master1_ar_peek(m1_ar), .RDY_master1_ar_peek(),
		.EN_master1_ar_drop(m1_ar_take), .RDY_master1_ar_drop(),
		.master1_r_canPut(m1_r_ready), .master1_r_put_val(m1_r),
		.EN_master1_r_put(m1_r_give), .RDY_master1_r_put(),

		.m_external_interrupt_req_set_not_clear(m_irq),
		.s_external_interrupt_req_set_not_clear(s_irq),
		.non_maskable_interrupt_req_set_not_clear(nmi),

		.set_verbosity_verbosity(4'd0),
		.EN_set_verbosity(1'b0),
		.RDY_set_verbosity(),

		.io_coherent_mem_server_aw_canPut(),
		.io_coherent_mem_server_aw_put_val(99'd0),
		.EN_io_coherent_mem_server_aw_put(1'b0),
		.RDY_io_coherent_mem_server_aw_put(),
		.io_coherent_mem_server_w_canPut(),
		.io_coherent_mem_server_w_put_val(73'd0),
		.EN_io_coherent_mem_server_w_put(1'b0),
		.RDY_io_coherent_mem_server_w_put(),
		.io_coherent_mem_server_b_canPeek(),
		.io_coherent_mem_server_b_peek(),
		.RDY_io_coherent_mem_server_b_peek(),
		.EN_io_coherent_mem_server_b_drop(1'b0),
		.RDY_io_coherent_mem_server_b_drop(),
		.io_coherent_mem_server_ar_canPut(),
		.io_coherent_mem_server_ar_put_val(99'd0),
		.EN_io_coherent_mem_server_ar_put(1'b0),
		.RDY_io_coherent_mem_server_ar_put(),
		.io_coherent_mem_server_r_canPeek(),
		.io_coherent_mem_server_r_peek(),
		.RDY_io_coherent_mem_server_r_peek(),
		.EN_io_coherent_mem_server_r_drop(1'b0),
		.RDY_io_coherent_mem_server_r_drop(),

		.EN_rvfi_dii_server_seqReqFirst_get(en_seq_req),
		.rvfi_dii_server_seqReqFirst_get(seq_req),
		.RDY_rvfi_dii_server_seqReqFirst_get(rdy_seq_req),
		.rvfi_dii_server_parcelResps_put(dii_parcels),
		.EN_rvfi_dii_server_parcelResps_put(en_parcels),
		.RDY_rvfi_dii_server_parcelResps_put(rdy_parcels),
		.EN_rvfi_dii_server_trace_report_get(en_trace),
		.rvfi_dii_server_trace_report_get(trace),
		.RDY_rvfi_dii_server_trace_report_get(rdy_trace),

		.events_tgc_events(56'd0),
		.EN_events_tgc(1'b0),
		.RDY_events_tgc()
	);

	// ---------------------------------------------------------------- RVFI from the trace
	// Each entry: {valid, RVFI_DII_Execution}, fields MSB first: order 64, trap, halt, intr, insn 32,
	// rs1_addr 5, rs2_addr 5, rs1_data 64, rs2_data 64, pc_rdata 64, pc_wdata 64, mem_wdata 64,
	// rd_addr 5, rd_wdata 64, mem_addr 64, mem_rmask 8, mem_wmask 8, mem_rdata 64.
	genvar ch;
	generate for (ch = 0; ch < 2; ch = ch + 1) begin : channel
		wire [TRACE_BITS-1:0] e = trace[ch*TRACE_BITS +: TRACE_BITS];
		assign rvfi_valid[ch]               = en_trace && e[642];
		assign rvfi_order[ch*64 +: 64]      = e[641:578];
		assign rvfi_trap[ch]                = e[577];
		assign rvfi_halt[ch]                = e[576];
		assign rvfi_intr[ch]                = e[575];
		assign rvfi_insn[ch*32 +: 32]       = e[574:543];
		assign rvfi_rs1_addr[ch*5 +: 5]     = e[542:538];
		assign rvfi_rs2_addr[ch*5 +: 5]     = e[537:533];
		assign rvfi_rs1_rdata[ch*64 +: 64]  = e[532:469];
		assign rvfi_rs2_rdata[ch*64 +: 64]  = e[468:405];
		assign rvfi_pc_rdata[ch*64 +: 64]   = e[404:341];
		assign rvfi_pc_wdata[ch*64 +: 64]   = e[340:277];
		assign rvfi_mem_wdata[ch*64 +: 64]  = e[276:213];
		assign rvfi_rd_addr[ch*5 +: 5]      = e[212:208];
		assign rvfi_rd_wdata[ch*64 +: 64]   = e[207:144];
		assign rvfi_mem_addr[ch*64 +: 64]   = e[143:80];
		assign rvfi_mem_rmask[ch*8 +: 8]    = e[79:72];
		assign rvfi_mem_wmask[ch*8 +: 8]    = e[71:64];
		assign rvfi_mem_rdata[ch*64 +: 64]  = e[63:0];
		assign rvfi_mode[ch*2 +: 2]         = 2'd3;
		assign rvfi_ixl[ch*2 +: 2]          = 2'd2;
	end endgenerate
endmodule
