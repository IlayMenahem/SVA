# Hardest riscv-formal Checks

## Properties

1. `insn_mul*`, `insn_div*`, `insn_rem*`
2. `liveness`
3. `reg`
4. `causal`, `causal_mem`, `causal_io`
5. `pc_fwd`, `pc_bwd`
6. `csrw`, `csrc_any`, `csrc_hpm`, `csrc_inc`, `csrc_zero`, `csrc_upcnt`
7. `unique`
8. `bus_imem`, `bus_dmem`, `bus_imem_fault`, `bus_dmem_fault`
9. `complete`, `ill`
10. `insn_*` base integer (RV32I: arithmetic, branches, jumps, loads, stores)
11. `insn_c_*` (compressed)
12. `insn_*` bitmanip (Zba, Zbb, Zbc, Zbs, Zbkb, Zbkc, Zbkx)
13. `hang`
14. `cover`
15. `fault`
16. `csr_ill`, `csrc_const`
17. `imem`, `dmem`
18. `bus_dmem_io_read`, `bus_dmem_io_write`, `bus_dmem_io_read_fault`, `bus_dmem_io_write_fault`, `bus_dmem_io_order`

## Cores

Cores to check the properties on. All have native RVFI and a wrapper.

| Core | ISA | Wrapper | CSR checks (6, 16) | Bus checks (8, 18) |
|---|---|---|---|---|
| NERV (single cycle) | rv32ib | riscv-formal `cores/nerv` | yes (no `csrc_zero`) | yes |
| Ibex (pipeline) | rv32imc | harness from the 10-14 campaign | yes (no `csrc_const`) | yes |
| PicoRV32 (multicycle) | rv32imc | riscv-formal `cores/picorv32` | partial (6 only: `csrw`, `csrc_inc`, `csrc_upcnt` on `mcycle` and `minstret`) | no |

## Not applicable properties

Numbers refer to the Properties list above.

| Core | Not applicable | Reason |
|---|---|---|
| NERV | 1, 11; 6, 9, 17 partial | no M or C extension; 6: no CSR configured for `csrc_zero`; 9, 17: riscv-formal has only the `imem` testbench for NERV (no `complete`, `dmem`) |
| Ibex | 12, 17; 9, 16 partial | configured as rv32imc, no bitmanip; 9, 17: riscv-formal has no Ibex testbench for `complete`, `imem`, `dmem`; 16: no constant CSR configured for `csrc_const` |
| PicoRV32 | 8, 18, 12, 15, 16; 6 partial | no RVFI bus port; RVFI reports only reads of `cycle`/`instret` (as `mcycle`/`minstret`), so 6 has no `csrc_zero`, `csrc_any`, `csrc_hpm`; 16: `csr_ill` asserts only in U-mode but RVFI always reports M-mode, and there is no constant CSR for `csrc_const`; no `fault` check; no bitmanip |
