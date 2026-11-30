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

Cores to check the properties on. All have native RVFI; all but Toooba have an existing wrapper.

| Core | ISA | Wrapper | CSR checks (6, 16) | Bus checks (8, 18) |
|---|---|---|---|---|
| NERV (single cycle) | rv32ib | riscv-formal `cores/nerv` | yes | yes |
| Ibex (pipeline) | rv32imc | harness from the 10-14 campaign | yes | yes |
| PicoRV32 (multicycle) | rv32imc | riscv-formal `cores/picorv32` | no | no |
| Toooba (OoO, branch prediction, L1 caches) | rv64gc | to write (RVFI-DII output from the CTSRD-CHERI/bluespec build, Verilog generated with bsc) | yes | no |

## Not applicable properties

Numbers refer to the Properties list above.

| Core | Not applicable | Reason |
|---|---|---|
| NERV | 1, 11 | no M or C extension |
| Ibex | 12 | configured as rv32imc, no bitmanip |
| PicoRV32 | 6, 16, 8, 18, 12 | no CSR or bus checks (see table); no bitmanip |
| Toooba | 12, 8, 18 | no bitmanip; memory goes through L1 caches, so bus accesses don't map 1:1 to instructions |

Toooba is RV64, so the RV32 properties (10, 1) use their RV64 variants (e.g. `insn_addw`).
