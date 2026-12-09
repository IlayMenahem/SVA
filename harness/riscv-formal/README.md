# riscv-formal: unbounded JasperGold harness per core

`gen_harness.py` turns the stock riscv-formal checks of one core into JasperGold instances, one per
generated `.sby` plus the core's hand-written testbenches. Cores: NERV, Ibex, PicoRV32, Toooba. Property
groups are numbered as in `data/riscv-formal-hard-checks.md`; groups not applicable to a core are not
generated.

Inputs: YosysHQ/riscv-formal @c992aa61, lowRISC/ibex @4dd3932a (CHERIoT-merged snapshot), YosysHQ/picorv32
@ef203c2b (`picorv32.v` only), CTSRD-CHERI/Toooba @190774cf (Verilog built by `cores/toooba/build_verilog.sh`).

## Files

- `gen_harness.py --core <core> --rvf-src <riscv-formal checkout> --out <dir>`: (re)writes `<dir>` with
  `common.tcl`, the core's files, `instances/<name>/` and `instances.json` (group, checker, rigid
  signals, target kind, top module). Needs Python >= 3.9 (genchecks.py).
- `common.tcl`: analyze, elaborate, clock, reset, rigid constants, `rvf_targets`. It needs no
  library and is also the benchmark setup of `harness/proof-check`, which accepts a proof only
  when it uses no assumption besides the ones this file and the analyzed sources make.
- `cores/<core>/checks.cfg`: genchecks configuration. `cores/<core>/core.tcl`: `rvf_core_incdirs` and
  `rvf_analyze_core`. Ibex also has `wrapper.sv` and `ibex.f`.

## Using one instance

```tcl
source $::env(JGU_LIB)
set ::env(RVF_HARNESS)  <remote dir of the core's generated harness>
set ::env(RVF_SRC_ROOT) <remote dir with riscv-formal/, ibex/, picorv32/>
source $::env(RVF_HARNESS)/instances/reg_ch0/setup.tcl
prove -property [rvf_targets]
```

`setup.tcl` never calls `prove` and sets no engines or limits. `rvf_targets` returns the instance's
stock asserts; for `cover` and `csrc_hpm_*` (no assertion) the checker's covers.

## Semantics

- **Unbounded.** `mode prove` makes genchecks define `RISCV_FORMAL_UNBOUNDED`: `check` (and `trig`) are
  free inputs and each assertion must hold in every cycle after reset in which `check` is high.
- **Bounded checks.** `liveness`, `unique`, `hang`, `csrc_any` and `csrc_inc` run in riscv-formal's default
  bounded form (`BOUNDED_CHECKS` in `gen_harness.py` drops `RISCV_FORMAL_UNBOUNDED` from their
  `defines.sv`; `"bounded": true` in `instances.json`): `trig` and `check` are high only at the `[depth]`
  cycles, as their checkers expect. A proof of one of them is a proof for that window only.
- **Reset.** `clock`/`reset` with Jasper's reset analysis, instead of the YOSYS-only
  `assume (reset == $initstate)`. Registers without reset start free, as with yosys `prep -nordff`.
  `initial` blocks and declaration initializers are ignored by Jasper.
- **Anyconst.** `rvformal_rand_const_reg` is an undriven reg outside YOSYS (free every cycle); each one is
  held rigid by an assume named `jgu_rigid_<signal>`. `rvformal_rand_reg` stays free every cycle.
- **Reset copies of an anyconst.** An anyconst is X during Jasper's reset analysis, so a checker register
  that the checker's reset branch loads from it would start as its own free value. `setup.tcl` lists
  these registers (`rvf_reset_copies`, from `RESET_COPIES` in `gen_harness.py`; only `bus_dmem`'s
  `dmem_shadow` and `bus_shadow`), and `common.tcl` assumes each equal to its anyconst in the first
  post-reset cycle (`cycle == 1`), the state yosys starts from.
- **No order wrap.** `reg`, `causal`, `causal_io`, `causal_mem` and `pc_bwd` (`ORDER_WRAP_CHECKS` in
  `gen_harness.py`) are false in the unbounded form only because the 64-bit `rvfi_order` wraps after
  2^64 retirements: an instruction retired later then has a smaller order (shown by Jasper traces on
  NERV with the counter narrowed to 4 bits). Their instances list their channels in
  `rvf_no_order_wrap`, and `common.tcl` assumes that no instruction retires with `rvfi_order` 2^64-1
  on any of them. No bounded check reaches that order.
- **No blackboxing** (`elaborate -disable_auto_bbox`): multipliers and dividers are kept.
- **No `YOSYS` define.** One compilation unit per instance; Ibex's RTL is analyzed before it with
  `+define+RVFI +define+SYNTHESIS`.

## Deviations from stock riscv-formal

The checks, their assertions and assumptions are the stock ones (YosysHQ/riscv-formal @c992aa61, a fresh
clone). The harness differs only where Jasper or the generator requires it, plus the no-wrap premise:

1. `rvfi_hang_check.sv` and `rvfi_fault_check.sv` are patched copies (Jasper parser; logic unchanged).
2. Hand-written testbenches (`imem`, `dmem`, `complete`) take `reset` as an input instead of an
   initial-value register. PicoRV32's `complete.sv` also loses a trailing port comma.
3. Added `[depth]` entries so genchecks emits every applicable check (e.g. `ill`, `hang`, `causal_mem`,
   `causal_io` for PicoRV32); `mode prove` in `[options]` selects the unbounded form.
4. The reset-copy assumption for `bus_dmem` (see Semantics). It constrains only checker state that
   yosys initializes the same way, not the core or its inputs.
5. `hang` gets the core's stock fairness define (`NERV_FAIRNESS`, `PICORV32_FAIRNESS`), as stock does for
   `liveness`; Ibex's wrapper has its own (`IBEX_FAIRNESS`, below).
6. The no-order-wrap premise of `reg`, `causal`, `causal_io`, `causal_mem` and `pc_bwd` (see Semantics).
   It constrains only RVFI outputs, and only after 2^64-1 retirements.

## Cores

**NERV** (`cores/nerv`): NERV's stock `checks.cfg` with the additions above: `liveness`, `hang`,
`causal_mem`, `causal_io`, `fault` and the `bus_dmem_io_*` checks, which the stock file does not run.
`hang` gets `NERV_FAIRNESS` like the stock `liveness` (`[defines hang]`); without it `stall` may stay
high forever. `liveness` (1/5/20) and `hang` (1/20) have windows long enough for a load under
fairness stalls. Same 107 instances as the 2026-11-26 NERV campaign harness.

**PicoRV32** (`cores/picorv32`): stock `checks.cfg` and wrapper (including `RISCV_FORMAL_ALTOPS`, which
replaces M results by riscv-formal's alternative operations). Group 6 is the stock
`csrw`, `csrc_inc` and `csrc_upcnt` on `mcycle` and `minstret`, which PicoRV32 reports for reads of
`cycle`/`instret`. Group 16 is not generated: the stock `csr_ill` checks (U-mode writes) cannot fail, since
PicoRV32 always reports `rvfi_mode` = 3. Nor is `fault` (group 15): PicoRV32 has no memory-fault input and
its RVFI has no `rvfi_mem_fault`.
`imem`, `dmem` and `complete` come from the stock testbenches in `cores/picorv32`. `hang` gets
`PICORV32_FAIRNESS` like the stock `liveness`.

**Ibex** (`cores/ibex/wrapper.sv`): `ibex_top` defaults (rv32imc, RV32MFast) with `RV32ZC = RV32Zca` and
`MHPMCounterNum = 1`, CHERIoT off. Free memory responses, bus errors and interrupts under the OBI protocol
(no grant without a request, no response without an outstanding request); debug requests tied off.
The wrapper adds what Ibex's RVFI lacks:
- CSR outputs from the CSR file when the instruction leaves ID/EX (wdata = rdata for a trapping instruction) (mcycle, minstret, mhpmcounter3/4,
  mhpmevent3, mscratch);
- `rvfi_mem_fault*` (fetch error, or the LSU exception of the instruction);
- RVFI bus channels (bus 0 instruction port, bus 1 data port), for the bus checks;
- an adapter: `rvfi_insn` is 0 for a fetch-error instruction, and memory masks are 0 unless the
  instruction is a non-trapping load or store (Ibex reports nonzero masks otherwise). For the bus checks
  (`RISCV_FORMAL_ALIGNED_MEM`) memory fields are word aligned.
- `IBEX_FAIRNESS` (liveness and hang): a request waits at most 2 cycles for its grant and an outstanding
  request at most 2 cycles for its response, like the stock NERV and PicoRV32 fairness defines.

Ibex's `checks.cfg` is ours (riscv-formal has none). Its bounded windows are longer than NERV's because Ibex
retires its first instruction at cycle 5 at the earliest and a division takes about 37 cycles: `unique`
1/10/20, `liveness` 1/10/60, `hang` 1/60, `csrc_any` and `csrc_inc` 1/15.

Not generated for Ibex: `complete`, `imem`, `dmem` (riscv-formal has no Ibex testbench for them) and
`csrc_const`.

**Toooba** (`cores/toooba/wrapper.sv`): CTSRD-CHERI/Toooba, the only Toooba with RVFI. Its builds are all
CHERI (RV64ACDFIMSUxCHERI, capability instructions legal); checked against riscv-formal's rv64imc model,
`nret 2` (superscalar width 2, CORE_SMALL, CACHE_TEST). The DUT is the bsc-generated `mkProc`, unchanged
(including the two 2048-entry FIFOs of the RVFI-DII bridge, 2.8M of its 3.0M flop bits; elaboration takes
about 1 min and 10 GB). RVFI is Toooba's RVFI-DII trace mapped field by field to riscv-formal channels,
except the source operands: Toooba's trace leaves `rs1`/`rs2` data unspecified (`?` in `genRVFI`,
`CommitStage.bsv`; 0xAAAA... in the Verilog) and reports `insn[19:15]`/`insn[24:20]` as their addresses,
also for compressed instructions. The wrapper decodes the source registers (compressed ones by quadrant and
funct3) and takes their values from a shadow of x1..x31 built from Toooba's own reported writes (reset to 0
like Toooba's register file; channel 1 sees channel 0's write of the same cycle). An insn check therefore
compares Toooba's reported result, next PC and memory access with the ISA applied to the register state
given by Toooba's earlier reported writes; `reg` (group 3) holds by construction and is not generated.
Instructions are injected through RVFI-DII with free parcels. Memory and MMIO AXI4 ports see a subordinate
with free timing, data and response codes that answers in request order; interrupt requests are free.
RVFI-DII has no CSR, privilege-mode or memory-fault fields, so groups 6, 15 and 16 are not generated (3 as
above; 8, 12 and 18 are not applicable); `rvfi_mode`/`rvfi_ixl` are constants that no generated check reads. Not
generated: `complete`, `imem`, `dmem` (no Toooba testbench).

`build_verilog.sh` pins the Toooba commit and its submodules; with bsc 2026.07.1 it needs
`blueaxi4-bsc2026.patch` (duplicated local functions in BlueAXI4) and `-incoherent-instance-matches` for
`Dict.bsv`, neither of which changes the hardware.

## Known falsifications with the stock checks

From the 2026-12-02 baseline and the 2026-12-03 smoke runs of the bounded checks. They come from the
cores, their RVFI or the stock checkers, not from Jasper's engines:

- `liveness` (NERV): NERV takes an interrupt whenever `irq & mie` is nonzero, ignoring `mstatus.MIE`, so an
  interrupt input pulsed every cycle re-enters the handler without retiring an instruction.
- `liveness` (Ibex): a WFI at the `trig` cycle; Ibex sleeps until an interrupt, which the free interrupt
  inputs need never raise.
- `csrc_any` (Ibex, `_assert_2`): a `csrrw mscratch` that traps in U-mode, which the checker records as
  executed (it does not read `rvfi_trap`).
- `csrc_inc` (Ibex): a write that lowers the counter, then cycles in which nothing retires; the checker
  clears `csr_written` in every cycle without `check`, so the later read looks like a decrease.
- `csrc_upcnt` (Ibex): `mcountinhibit` stops `mcycle`/`minstret`.
- `bus_dmem`, `bus_dmem_io_order`, `bus_dmem_io_read_fault`, `bus_dmem_io_write_fault` (Ibex): a misaligned
  access that crosses a word is two OBI transactions. The word-aligned RVFI form drops the bytes of the
  second word, and the checkers assume one transaction per access.
- `pc_fwd` (Ibex): Ibex records `pc_wdata` of a trapping instruction as the next sequential PC and sets
  `rvfi_intr` only for interrupts (also found in the 2026-10-14 Ibex campaign).
- `insn_div` (Ibex): the spec's `$signed(rs1) / $signed(rs2)` is an operand of a `?:` with unsigned
  operands, so it is an unsigned division under the LRM (Jasper follows it); Ibex's result is correct.
  `insn_rem` has the same form.
- `complete` (PicoRV32): a retired FENCE is outside the rv32ic ISA model the stock testbench uses.
- `insn_c_add_ch0`, `insn_c_addi_ch0` (Toooba): compressed HINTs, which the rv64ic model executes:
  Toooba traps on `c.add x0, x1` and reports no register write for `c.addi x31, 0`.

The NERV `bus_dmem` counterexample of the 2026-12-02 baseline came from the harness (now the reset-copy
assumption); with it there is no counterexample up to depth 17 (120 s). `unique` and `hang` (all cores),
NERV `csrc_any`, NERV and PicoRV32 `csrc_inc`, and PicoRV32 `liveness` hold in their bounded windows.
