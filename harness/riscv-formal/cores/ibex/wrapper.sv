// riscv-formal wrapper for Ibex (lowRISC/ibex @4dd3932a, CHERIoT-merged snapshot).
//
// Configuration: ibex_top defaults (rv32imc with RV32MFast, no PMP, no icache, no
// writeback stage) except RV32ZC = RV32Zca, because Zcb/Zcmp are outside the riscv-formal
// ISA model, and MHPMCounterNum = 1, so mhpmcounter3/mhpmevent3 exist and mhpmcounter4 reads 0.
// CHERIoT mode is off.
//
// Environment: memory responses (gnt, rvalid, rdata, err) and interrupts are free inputs,
// restricted only by the OBI protocol (no grant without a request, no response without an
// outstanding granted request). Debug requests are tied off.
// With IBEX_FAIRNESS (liveness and hang) grants and responses come within 2 cycles.
//
// RVFI CSR outputs (Ibex has none) are taken from the CSR file in the cycle the instruction
// leaves ID/EX (rvfi_id_done, the enable of Ibex's RVFI stage): rdata is the CSR value, wdata
// the value a non-trapping CSR write instruction writes, otherwise rdata; masks are all ones.
//
// RVFI bus observers (RISCV_FORMAL_BUS): bus 0 observes the OBI instruction port, bus 1 the
// OBI data port. A transfer is reported in its response cycle with the address, byte enables
// and write data captured at its grant.
//
// RVFI adapter. Ibex's RVFI deviates from riscv-formal conventions in two ways, both fixed
// here for every check: an instruction whose fetch faulted reports the raw bus data as
// rvfi_insn (reported as 0 here), and non-memory or trapping instructions report nonzero
// memory masks (zero here unless the instruction is a non-trapping load or store).
// With RISCV_FORMAL_ALIGNED_MEM (defined for the bus checks only) the memory fields are
// re-encoded in the word-aligned form the bus checks expect; otherwise they keep Ibex's
// byte address with LSB-justified masks and data, as the instruction checks expect.
// RVFI memory-fault outputs (RISCV_FORMAL_MEM_FAULT): rvfi_mem_fault marks an instruction whose
// fetch faulted or whose load/store got a bus error; the fault masks are those of the access.

`ifdef RISCV_FORMAL_BUS
module rvfi_obi_observer #(
	parameter INSN = 0
) (
	input         clock,
	input         reset,
	input         req,
	input         gnt,
	input         rvalid,
	input         err,
	input         we,
	input  [ 3:0] be,
	input  [31:0] addr,
	input  [31:0] wdata,
	input  [31:0] rdata,
	output [ 1:0] outstanding

	`RVFI_BUS_CHANNEL_OUTPUTS
);
	reg [ 1:0] count;
	reg [68:0] head, tail;

	wire        push = req && gnt;
	wire        pop = rvalid;
	wire [68:0] request = {we, be, addr, wdata};

	assign outstanding = count;

	always @(posedge clock) begin
		if (reset) begin
			count <= 0;
		end else begin
			case ({push, pop})
				2'b10: begin
					if (count == 0) head <= request; else tail <= request;
					count <= count + 1;
				end
				2'b01: begin
					head <= tail;
					count <= count - 1;
				end
				2'b11: begin
					if (count == 1) begin
						head <= request;
					end else begin
						head <= tail;
						tail <= request;
					end
				end
				default: ;
			endcase
		end
	end

	wire        head_we    = head[68];
	wire [ 3:0] head_be    = head[67:64];
	wire [31:0] head_addr  = head[63:32];
	wire [31:0] head_wdata = head[31:0];

	assign rvfi_bus_valid = !reset && rvalid;
	assign rvfi_bus_insn  = INSN;
	assign rvfi_bus_data  = !INSN;
	assign rvfi_bus_fault = err;
	assign rvfi_bus_addr  = head_addr;
	assign rvfi_bus_rmask = head_we ? 4'b0000 : head_be;
	assign rvfi_bus_wmask = head_we ? head_be : 4'b0000;
	assign rvfi_bus_rdata = rdata;
	assign rvfi_bus_wdata = head_wdata;
endmodule
`endif

module rvfi_wrapper (
	input clock,
	input reset,
	`RVFI_OUTPUTS
	`RVFI_BUS_OUTPUTS
);
	import ibex_pkg::*;

	// Free environment inputs (undriven wires are free inputs in Jasper).
	(* keep *) wire        instr_gnt, instr_rvalid, instr_err;
	(* keep *) wire [31:0] instr_rdata;
	(* keep *) wire        data_gnt, data_rvalid, data_err;
	(* keep *) wire [31:0] data_rdata;
	(* keep *) wire        irq_software, irq_timer, irq_external, irq_nm;
	(* keep *) wire [14:0] irq_fast;

	wire        instr_req, data_req, data_we;
	wire [31:0] instr_addr, data_addr, data_wdata;
	wire [ 3:0] data_be;

	wire        ibex_rvfi_valid;
	wire [63:0] ibex_rvfi_order;
	wire [31:0] ibex_rvfi_insn;
	wire        ibex_rvfi_trap;
	wire        ibex_rvfi_halt;
	wire        ibex_rvfi_intr;
	wire [ 1:0] ibex_rvfi_mode;
	wire [ 1:0] ibex_rvfi_ixl;
	wire [ 4:0] ibex_rvfi_rs1_addr;
	wire [ 4:0] ibex_rvfi_rs2_addr;
	wire [31:0] ibex_rvfi_rs1_rdata;
	wire [31:0] ibex_rvfi_rs2_rdata;
	wire [ 4:0] ibex_rvfi_rd_addr;
	wire [31:0] ibex_rvfi_rd_wdata;
	wire [31:0] ibex_rvfi_pc_rdata;
	wire [31:0] ibex_rvfi_pc_wdata;
	wire [31:0] ibex_rvfi_mem_addr;
	wire [ 3:0] ibex_rvfi_mem_rmask;
	wire [ 3:0] ibex_rvfi_mem_wmask;
	wire [31:0] ibex_rvfi_mem_rdata;
	wire [31:0] ibex_rvfi_mem_wdata;

	ibex_top #(
		.RV32ZC         (RV32Zca),
		.MHPMCounterNum (1)
	) uut (
		.clk_i                  (clock),
		.rst_ni                 (!reset),
		.test_en_i              (1'b0),
		.ram_cfg_icache_tag_i   ('0),
		.ram_cfg_icache_tag_o   (),
		.ram_cfg_icache_data_i  ('0),
		.ram_cfg_icache_data_o  (),
		.cheriot_enable_i       (IbexMuBiOff),
		.hart_id_i              (32'h0),
		.boot_addr_i            (32'h0),
		.trvk_heap_base_addr_i  (32'h0),

		.instr_req_o            (instr_req),
		.instr_gnt_i            (instr_gnt),
		.instr_rvalid_i         (instr_rvalid),
		.instr_addr_o           (instr_addr),
		.instr_rdata_i          (instr_rdata),
		.instr_rdata_intg_i     (7'h0),
		.instr_err_i            (instr_err),

		.data_req_o             (data_req),
		.data_gnt_i             (data_gnt),
		.data_rvalid_i          (data_rvalid),
		.data_we_o              (data_we),
		.data_be_o              (data_be),
		.data_addr_o            (data_addr),
		.data_wdata_o           (data_wdata),
		.data_wdata_intg_o      (),
		.data_tag_o             (),
		.data_rdata_i           (data_rdata),
		.data_rdata_intg_i      (7'h0),
		.data_tag_i             (1'b0),
		.data_err_i             (data_err),

		.trvk_revbm_req_o       (),
		.trvk_revbm_gnt_i       (1'b0),
		.trvk_revbm_rvalid_i    (1'b0),
		.trvk_revbm_addr_o      (),
		.trvk_revbm_rdata_i     (32'h0),
		.trvk_revbm_rdata_intg_i(7'h0),
		.trvk_revbm_err_i       (1'b0),

		.irq_software_i         (irq_software),
		.irq_timer_i            (irq_timer),
		.irq_external_i         (irq_external),
		.irq_fast_i             (irq_fast),
		.irq_nm_i               (irq_nm),

		.scramble_key_valid_i   (1'b0),
		.scramble_key_i         ('0),
		.scramble_nonce_i       ('0),
		.scramble_req_o         (),

		.debug_req_i            (1'b0),
		.crash_dump_o           (),
		.double_fault_seen_o    (),

		.rvfi_valid             (ibex_rvfi_valid),
		.rvfi_order             (ibex_rvfi_order),
		.rvfi_insn              (ibex_rvfi_insn),
		.rvfi_trap              (ibex_rvfi_trap),
		.rvfi_halt              (ibex_rvfi_halt),
		.rvfi_intr              (ibex_rvfi_intr),
		.rvfi_mode              (ibex_rvfi_mode),
		.rvfi_ixl               (ibex_rvfi_ixl),
		.rvfi_rs1_addr          (ibex_rvfi_rs1_addr),
		.rvfi_rs2_addr          (ibex_rvfi_rs2_addr),
		.rvfi_rs3_addr          (),
		.rvfi_rs1_rdata         (ibex_rvfi_rs1_rdata),
		.rvfi_rs2_rdata         (ibex_rvfi_rs2_rdata),
		.rvfi_rs3_rdata         (),
		.rvfi_rs1_rcap          (),
		.rvfi_rs2_rcap          (),
		.rvfi_rd_wcap           (),
		.rvfi_rd_addr           (ibex_rvfi_rd_addr),
		.rvfi_rd_wdata          (ibex_rvfi_rd_wdata),
		.rvfi_pc_rdata          (ibex_rvfi_pc_rdata),
		.rvfi_pc_wdata          (ibex_rvfi_pc_wdata),
		.rvfi_mem_addr          (ibex_rvfi_mem_addr),
		.rvfi_mem_rmask         (ibex_rvfi_mem_rmask),
		.rvfi_mem_wmask         (ibex_rvfi_mem_wmask),
		.rvfi_mem_rdata         (ibex_rvfi_mem_rdata),
		.rvfi_mem_wdata         (ibex_rvfi_mem_wdata),
		.rvfi_mem_is_cap        (),
		.rvfi_mem_rcap          (),
		.rvfi_mem_wcap          (),
		.rvfi_ext_pre_mip       (),
		.rvfi_ext_post_mip      (),
		.rvfi_ext_nmi           (),
		.rvfi_ext_nmi_int       (),
		.rvfi_ext_debug_req     (),
		.rvfi_ext_debug_mode    (),
		.rvfi_ext_rf_wr_suppress(),
		.rvfi_ext_mcycle        (),
		.rvfi_ext_mhpmcounters  (),
		.rvfi_ext_mhpmcountersh (),
		.rvfi_ext_ic_scr_key_valid(),
		.rvfi_ext_irq_valid     (),
		.rvfi_ext_expanded_insn_valid(),
		.rvfi_ext_expanded_insn (),
		.rvfi_ext_expanded_insn_last(),

		.fetch_enable_i         (IbexMuBiOn),
		.mcounteren_writable_i  (IbexMuBiOn),
		.alert_minor_o          (),
		.alert_major_internal_o (),
		.alert_major_bus_o      (),
		.core_sleep_o           (),
		.scan_rst_ni            (1'b1),
		.lockstep_cmp_en_o      (),
		.data_req_shadow_o      (),
		.data_we_shadow_o       (),
		.data_be_shadow_o       (),
		.data_addr_shadow_o     (),
		.data_wdata_shadow_o    (),
		.data_wdata_intg_shadow_o(),
		.instr_req_shadow_o     (),
		.instr_addr_shadow_o    ()
	);

	assign rvfi_valid     = ibex_rvfi_valid;
	assign rvfi_order     = ibex_rvfi_order;
	assign rvfi_trap      = ibex_rvfi_trap;
	assign rvfi_halt      = ibex_rvfi_halt;
	assign rvfi_intr      = ibex_rvfi_intr;
	assign rvfi_mode      = ibex_rvfi_mode;
	assign rvfi_ixl       = ibex_rvfi_ixl;
	assign rvfi_rs1_addr  = ibex_rvfi_rs1_addr;
	assign rvfi_rs2_addr  = ibex_rvfi_rs2_addr;
	assign rvfi_rs1_rdata = ibex_rvfi_rs1_rdata;
	assign rvfi_rs2_rdata = ibex_rvfi_rs2_rdata;
	assign rvfi_rd_addr   = ibex_rvfi_rd_addr;
	assign rvfi_rd_wdata  = ibex_rvfi_rd_wdata;
	assign rvfi_pc_rdata  = ibex_rvfi_pc_rdata;
	assign rvfi_pc_wdata  = ibex_rvfi_pc_wdata;

	wire id_done = uut.u_ibex_core.rvfi_id_done;

	// RVFI adapter (see the header): fetch-error instructions and memory masks.
	reg fetch_err;
	always @(posedge clock) begin
		if (reset)
			fetch_err <= 1'b0;
		else if (id_done)
			fetch_err <= uut.u_ibex_core.instr_fetch_err;
	end

	wire [31:0] insn = ibex_rvfi_insn;
	wire is_compressed = insn[1:0] != 2'b11;
	wire is_mem32 = !is_compressed && (insn[6:0] == 7'b0000011 || insn[6:0] == 7'b0100011);
	wire is_mem16 = is_compressed && (insn[1:0] == 2'b00 || insn[1:0] == 2'b10) &&
	                (insn[15:13] == 3'b010 || insn[15:13] == 3'b110);
	wire mem_ok = (is_mem32 || is_mem16) && !ibex_rvfi_trap;

	assign rvfi_insn = fetch_err ? 32'h0 : ibex_rvfi_insn;

	wire [3:0] mem_rmask;
	wire [3:0] mem_wmask;
`ifdef RISCV_FORMAL_ALIGNED_MEM
	wire [1:0] offset = ibex_rvfi_mem_addr[1:0];
	wire [7:0] rmask_shifted = {4'b0, ibex_rvfi_mem_rmask} << offset;
	wire [7:0] wmask_shifted = {4'b0, ibex_rvfi_mem_wmask} << offset;

	assign mem_rmask      = rmask_shifted[3:0];
	assign mem_wmask      = wmask_shifted[3:0];
	assign rvfi_mem_addr  = {ibex_rvfi_mem_addr[31:2], 2'b00};
	assign rvfi_mem_rdata = ibex_rvfi_mem_rdata << {offset, 3'b000};
	assign rvfi_mem_wdata = ibex_rvfi_mem_wdata << {offset, 3'b000};
`else
	assign mem_rmask      = ibex_rvfi_mem_rmask;
	assign mem_wmask      = ibex_rvfi_mem_wmask;
	assign rvfi_mem_addr  = ibex_rvfi_mem_addr;
	assign rvfi_mem_rdata = ibex_rvfi_mem_rdata;
	assign rvfi_mem_wdata = ibex_rvfi_mem_wdata;
`endif
	assign rvfi_mem_rmask = mem_ok ? mem_rmask : 4'b0;
	assign rvfi_mem_wmask = mem_ok ? mem_wmask : 4'b0;

`ifdef RISCV_FORMAL_MEM_FAULT
	// Memory faults: a fetch error (masks zero) or a load/store bus error, which Ibex takes as
	// the LSU exception of the instruction leaving ID/EX (masks of the faulting access).
	reg lsu_fault;
	always @(posedge clock) begin
		if (reset)
			lsu_fault <= 1'b0;
		else if (id_done)
			lsu_fault <= uut.u_ibex_core.id_stage_i.controller_i.exc_req_lsu;
	end

	assign rvfi_mem_fault       = fetch_err || lsu_fault;
	assign rvfi_mem_fault_rmask = lsu_fault ? mem_rmask : 4'b0;
	assign rvfi_mem_fault_wmask = lsu_fault ? mem_wmask : 4'b0;
`endif

	// ---------------------------------------------------------------- OBI environment
	reg [1:0] instr_outstanding, data_outstanding;
	always @(posedge clock) begin
		if (reset) begin
			instr_outstanding <= 0;
			data_outstanding <= 0;
		end else begin
			instr_outstanding <= instr_outstanding + (instr_req && instr_gnt) - instr_rvalid;
			data_outstanding <= data_outstanding + (data_req && data_gnt) - data_rvalid;
		end
	end

	env_instr_gnt:    assume property (@(posedge clock) !instr_req |-> !instr_gnt);
	env_instr_rvalid: assume property (@(posedge clock) instr_outstanding == 0 |-> !instr_rvalid);
	env_data_gnt:     assume property (@(posedge clock) !data_req |-> !data_gnt);
	env_data_rvalid:  assume property (@(posedge clock) data_outstanding == 0 |-> !data_rvalid);

`ifdef IBEX_FAIRNESS
	// Bounded memory latency, for liveness and hang only (like the stock NERV_FAIRNESS and
	// PICORV32_FAIRNESS): a request waits at most 2 cycles for its grant, and an outstanding
	// request at most 2 cycles for its response.
	wire instr_gnt_waiting    = instr_req && !instr_gnt;
	wire instr_rvalid_waiting = instr_outstanding != 0 && !instr_rvalid;
	wire data_gnt_waiting     = data_req && !data_gnt;
	wire data_rvalid_waiting  = data_outstanding != 0 && !data_rvalid;
	reg [1:0] instr_gnt_wait, instr_rvalid_wait, data_gnt_wait, data_rvalid_wait;
	always @(posedge clock) begin
		if (reset) begin
			instr_gnt_wait <= 0;
			instr_rvalid_wait <= 0;
			data_gnt_wait <= 0;
			data_rvalid_wait <= 0;
		end else begin
			instr_gnt_wait <= {instr_gnt_wait[0], instr_gnt_waiting};
			instr_rvalid_wait <= {instr_rvalid_wait[0], instr_rvalid_waiting};
			data_gnt_wait <= {data_gnt_wait[0], data_gnt_waiting};
			data_rvalid_wait <= {data_rvalid_wait[0], data_rvalid_waiting};
		end
	end

	env_fair_instr_gnt: assume property (@(posedge clock) disable iff (reset)
		&instr_gnt_wait |-> !instr_gnt_waiting);
	env_fair_instr_rvalid: assume property (@(posedge clock) disable iff (reset)
		&instr_rvalid_wait |-> !instr_rvalid_waiting);
	env_fair_data_gnt: assume property (@(posedge clock) disable iff (reset)
		&data_gnt_wait |-> !data_gnt_waiting);
	env_fair_data_rvalid: assume property (@(posedge clock) disable iff (reset)
		&data_rvalid_wait |-> !data_rvalid_waiting);
`endif

`ifdef RISCV_FORMAL_BUS
	wire [1:0] instr_bus_outstanding, data_bus_outstanding;

	rvfi_obi_observer #(.INSN(1)) observer_instr (
		.clock(clock), .reset(reset),
		.req(instr_req), .gnt(instr_gnt), .rvalid(instr_rvalid), .err(instr_err),
		.we(1'b0), .be(4'b1111), .addr(instr_addr), .wdata(32'h0), .rdata(instr_rdata),
		.outstanding(instr_bus_outstanding)
		`RVFI_BUS_CHANNEL_CONN(0)
	);

	rvfi_obi_observer #(.INSN(0)) observer_data (
		.clock(clock), .reset(reset),
		.req(data_req), .gnt(data_gnt), .rvalid(data_rvalid), .err(data_err),
		.we(data_we), .be(data_be), .addr(data_addr), .wdata(data_wdata), .rdata(data_rdata),
		.outstanding(data_bus_outstanding)
		`RVFI_BUS_CHANNEL_CONN(1)
	);
`endif

	// ---------------------------------------------------------------- RVFI CSR taps
	wire [11:0] csr_addr = uut.u_ibex_core.cs_registers_i.csr_addr_i;
	wire        csr_wr   = uut.u_ibex_core.cs_registers_i.csr_op_en_i &&
	                       (uut.u_ibex_core.cs_registers_i.csr_op_i inside {CSR_OP_WRITE, CSR_OP_SET, CSR_OP_CLEAR}) &&
	                       !uut.u_ibex_core.rvfi_trap_id;
	wire [31:0] csr_wval = uut.u_ibex_core.cs_registers_i.csr_wdata_int;

`define RVFI_CSR64(NAME, TAP, A, AH) \
	reg [63:0] csr_``NAME``_rdata_q, csr_``NAME``_wdata_q; \
	wire [63:0] csr_``NAME``_tap = TAP; \
	always @(posedge clock) begin \
		if (reset) begin \
			csr_``NAME``_rdata_q <= 0; \
			csr_``NAME``_wdata_q <= 0; \
		end else if (id_done) begin \
			csr_``NAME``_rdata_q <= csr_``NAME``_tap; \
			csr_``NAME``_wdata_q <= (csr_wr && csr_addr == A)  ? {csr_``NAME``_tap[63:32], csr_wval} : \
			                        (csr_wr && csr_addr == AH) ? {csr_wval, csr_``NAME``_tap[31:0]} : \
			                        csr_``NAME``_tap; \
		end \
	end \
	assign rvfi_csr_``NAME``_rmask = 64'hFFFF_FFFF_FFFF_FFFF; \
	assign rvfi_csr_``NAME``_wmask = 64'hFFFF_FFFF_FFFF_FFFF; \
	assign rvfi_csr_``NAME``_rdata = csr_``NAME``_rdata_q; \
	assign rvfi_csr_``NAME``_wdata = csr_``NAME``_wdata_q;

`define RVFI_CSR32(NAME, TAP, A) \
	reg [31:0] csr_``NAME``_rdata_q, csr_``NAME``_wdata_q; \
	wire [31:0] csr_``NAME``_tap = TAP; \
	always @(posedge clock) begin \
		if (reset) begin \
			csr_``NAME``_rdata_q <= 0; \
			csr_``NAME``_wdata_q <= 0; \
		end else if (id_done) begin \
			csr_``NAME``_rdata_q <= csr_``NAME``_tap; \
			csr_``NAME``_wdata_q <= (csr_wr && csr_addr == A) ? csr_wval : csr_``NAME``_tap; \
		end \
	end \
	assign rvfi_csr_``NAME``_rmask = 32'hFFFF_FFFF; \
	assign rvfi_csr_``NAME``_wmask = 32'hFFFF_FFFF; \
	assign rvfi_csr_``NAME``_rdata = csr_``NAME``_rdata_q; \
	assign rvfi_csr_``NAME``_wdata = csr_``NAME``_wdata_q;

`ifdef RISCV_FORMAL_CSR_MCYCLE
	`RVFI_CSR64(mcycle, uut.u_ibex_core.cs_registers_i.mhpmcounter[0], 12'hB00, 12'hB80)
`endif
`ifdef RISCV_FORMAL_CSR_MINSTRET
	`RVFI_CSR64(minstret, uut.u_ibex_core.cs_registers_i.mhpmcounter[2], 12'hB02, 12'hB82)
`endif
`ifdef RISCV_FORMAL_CSR_MHPMCOUNTER3
	`RVFI_CSR64(mhpmcounter3, uut.u_ibex_core.cs_registers_i.mhpmcounter[3], 12'hB03, 12'hB83)
`endif
`ifdef RISCV_FORMAL_CSR_MHPMCOUNTER4
	`RVFI_CSR64(mhpmcounter4, uut.u_ibex_core.cs_registers_i.mhpmcounter[4], 12'hB04, 12'hB84)
`endif
`ifdef RISCV_FORMAL_CSR_MHPMEVENT3
	`RVFI_CSR32(mhpmevent3, uut.u_ibex_core.cs_registers_i.mhpmevent[3], 12'h323)
`endif
`ifdef RISCV_FORMAL_CSR_MSCRATCH
	`RVFI_CSR32(mscratch, uut.u_ibex_core.cs_registers_i.mscratch_q, 12'h340)
`endif
endmodule
