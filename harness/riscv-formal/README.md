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
- `common.tcl`: analyze, elaborate, clock, reset, rigid constants, `rvf_targets`.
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
- **Reset.** `clock`/`reset` with Jasper's reset analysis, instead of the YOSYS-only
  `assume (reset == $initstate)`. Registers without reset start free, as with yosys `prep -nordff`.
  `initial` blocks and declaration initializers are ignored by Jasper.
- **Anyconst.** `rvformal_rand_const_reg` is an undriven reg outside YOSYS (free every cycle); each one is
  held rigid with `jgu::rigid`. `rvformal_rand_reg` stays free every cycle.
- **Reset copies of an anyconst.** An anyconst is X during Jasper's reset analysis, so a checker register
  that the checker's reset branch loads from it would start as its own free value. `setup.tcl` lists
  these registers (`rvf_reset_copies`, from `RESET_COPIES` in `gen_harness.py`; only `bus_dmem`'s
  `dmem_shadow` and `bus_shadow`), and `common.tcl` assumes each equal to its anyconst in the first
  post-reset cycle (`cycle == 1`), the state yosys starts from.
- **No blackboxing** (`elaborate -disable_auto_bbox`): multipliers and dividers are kept.
- **No `YOSYS` define.** One compilation unit per instance; Ibex's RTL is analyzed before it with
  `+define+RVFI +define+SYNTHESIS`.

## Deviations from stock riscv-formal

The checks, their assertions and assumptions are the stock ones (YosysHQ/riscv-formal @c992aa61, a fresh
clone; no premises are added). The harness differs only where Jasper or the generator requires it:

1. `rvfi_hang_check.sv` and `rvfi_fault_check.sv` are patched copies (Jasper parser; logic unchanged).
2. Hand-written testbenches (`imem`, `dmem`, `complete`) take `reset` as an input instead of an
   initial-value register. PicoRV32's `complete.sv` also loses a trailing port comma.
3. Added `[depth]` entries so genchecks emits every applicable check (e.g. `ill`, `hang`, `causal_mem`,
   `causal_io` for PicoRV32); `mode prove` in `[options]` selects the unbounded form.
4. The reset-copy assumption for `bus_dmem` (see Semantics). It constrains only checker state that
   yosys initializes the same way, not the core or its inputs.

## Cores

**NERV** (`cores/nerv`): NERV's stock `checks.cfg` with the additions above: `liveness`, `hang`,
`causal_mem`, `causal_io`, `fault` and the `bus_dmem_io_*` checks, which the stock file does not run.
`hang` gets `NERV_FAIRNESS` like the stock `liveness` (`[defines hang]`); without it `stall` may stay
high forever. Same 107 instances as the 2026-11-26 NERV campaign harness.

**PicoRV32** (`cores/picorv32`): stock `checks.cfg` and wrapper (including `RISCV_FORMAL_ALTOPS`, which
replaces M results by riscv-formal's alternative operations). CSR checks are not generated (groups 6, 16),
nor `fault` (group 15): PicoRV32 has no memory-fault input and its RVFI has no `rvfi_mem_fault`.
`imem`, `dmem` and `complete` come from the stock testbenches in `cores/picorv32`.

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

Found in a 15 s smoke run of every instance (2026-12-02). They come from the cores' RVFI or from the stock
checkers in unbounded mode, not from Jasper's engines. The stock `liveness`, `unique`, `hang` and `csrc_*`
checkers are written for genchecks' default bounded mode (`trig` and `check` at fixed cycles):

- `liveness`, `hang` (all cores): falsified at depth 1; the stock assertions are meant for a `check` at
  cycle N, and in unbounded mode `check` may be high right after reset.
- `unique` (all cores): `check` is a free input in unbounded mode and may be high before any `trig`.
- `csrc_any` (NERV, Ibex): a CSR write in one `check` cycle is not shadowed for a later `check` cycle; on
  Ibex also a trapping `csrrw mscratch` in U-mode, which the checker shadows as executed.
- `csrc_inc` (NERV, Ibex): a write that decreases the counter, followed by a cycle that clears the
  checker's `csr_written` before the `check` cycle.
- `csrc_upcnt` (Ibex): `mcountinhibit` stops `mcycle`/`minstret`.
- `bus_dmem` (Ibex, depth 9 with the reset-copy assumption; cause not yet inspected), `bus_dmem_io_order`,
  `bus_dmem_io_read_fault`, `bus_dmem_io_write_fault` (Ibex).
- `pc_fwd` (Ibex): Ibex records `pc_wdata` of a trapping instruction as the next sequential PC and sets
  `rvfi_intr` only for interrupts (also found in the 2026-10-14 Ibex campaign).
- `complete` (PicoRV32): a retired FENCE is outside the rv32ic ISA model the stock testbench uses.
- `insn_c_add_ch0`, `insn_c_addi_ch0` (Toooba): compressed HINTs, which the rv64ic model executes:
  Toooba traps on `c.add x0, x1` and reports no register write for `c.addi x31, 0`.

The 2026-11-26 NERV baseline has the same NERV falsifications. NERV `bus_dmem`, falsified at depth 4
without the reset-copy assumption, has no counterexample up to depth 17 with it (120 s).
