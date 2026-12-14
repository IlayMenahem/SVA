aux {aux_observer.sv}
lemma h_ins {wrapper.uut.u_ibex_core.instr_valid_id && wrapper.uut.u_ibex_core.id_stage_i.id_fsm_q == 1'b1 |-> $past(wrapper.uut.u_ibex_core.instr_valid_id) && $stable(wrapper.uut.u_ibex_core.instr_rdata_id)} {} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{N} 300}
lemma h_rf {wrapper.uut.u_ibex_core.instr_valid_id && wrapper.uut.u_ibex_core.id_stage_i.id_fsm_q == 1'b1 && (wrapper.uut.u_ibex_core.id_stage_i.mult_en_dec || wrapper.uut.u_ibex_core.id_stage_i.div_en_dec) |-> !$past(wrapper.uut.u_ibex_core.rf_we_wb)} {} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{N} 300}
lemma tr_c1 {g01_aux_i.tr_m_1 == g01_aux_i.tr_r_1} {} {} {{N} 300}
lemma ts_c1 {g01_aux_i.ts_n_1 == g01_aux_i.ts_r_1} {} {} {{N} 300}
lemma h_raddr {wrapper.uut.u_ibex_core.instr_valid_id && wrapper.uut.u_ibex_core.id_stage_i.id_fsm_q == 1'b1 && (wrapper.uut.u_ibex_core.id_stage_i.mult_en_dec || wrapper.uut.u_ibex_core.id_stage_i.div_en_dec) |-> $stable(wrapper.uut.u_ibex_core.rf_raddr_a) && $stable(wrapper.uut.u_ibex_core.rf_raddr_b)} {h_ins} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{N} 300}
lemma h_ren {wrapper.uut.u_ibex_core.instr_valid_id && wrapper.uut.u_ibex_core.id_stage_i.id_fsm_q == 1'b1 && (wrapper.uut.u_ibex_core.id_stage_i.mult_en_dec || wrapper.uut.u_ibex_core.id_stage_i.div_en_dec) |-> $past(wrapper.uut.u_ibex_core.rf_ren_a && wrapper.uut.u_ibex_core.rf_ren_b) && $past(wrapper.uut.u_ibex_core.instr_valid_id)} {h_ins} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{N} 300}
lemma h_prevm {wrapper.uut.u_ibex_core.instr_valid_id && wrapper.uut.u_ibex_core.id_stage_i.id_fsm_q == 1'b1 && (wrapper.uut.u_ibex_core.id_stage_i.mult_en_dec || wrapper.uut.u_ibex_core.id_stage_i.div_en_dec) |-> $past(wrapper.uut.u_ibex_core.id_stage_i.mult_en_dec || wrapper.uut.u_ibex_core.id_stage_i.div_en_dec) && ($past(wrapper.uut.u_ibex_core.id_stage_i.id_fsm_q == 1'b1) || $past(wrapper.uut.u_ibex_core.instr_first_cycle_id))} {h_ins} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{Hp} 300}
lemma tr_c2 {g01_aux_i.tr_m_2 == g01_aux_i.tr_r_2} {tr_c1} {} {{N} 300}
lemma ts_c2 {g01_aux_i.ts_n_2 == g01_aux_i.ts_r_2} {ts_c1} {} {{Hp} 300}
lemma h_opst {wrapper.uut.u_ibex_core.instr_valid_id && wrapper.uut.u_ibex_core.id_stage_i.id_fsm_q == 1'b1 && (wrapper.uut.u_ibex_core.id_stage_i.mult_en_dec || wrapper.uut.u_ibex_core.id_stage_i.div_en_dec) |-> $stable(wrapper.uut.u_ibex_core.multdiv_operand_a_ex) && $stable(wrapper.uut.u_ibex_core.multdiv_operand_b_ex)} {h_raddr h_rf} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{Hp} 300}
lemma tr_c3 {g01_aux_i.tr_m_3 == g01_aux_i.tr_r_3} {tr_c2} {} {{Hp} 300}
lemma ts_c3 {g01_aux_i.ts_n_3 == g01_aux_i.ts_r_3} {ts_c2} {} {{Hp} 300}
lemma k_stab {wrapper.uut.u_ibex_core.instr_valid_id && wrapper.uut.u_ibex_core.id_stage_i.id_fsm_q == 1'b1 && (wrapper.uut.u_ibex_core.id_stage_i.mult_en_dec || wrapper.uut.u_ibex_core.id_stage_i.div_en_dec) |-> wrapper.uut.u_ibex_core.multdiv_operand_a_ex == wrapper.uut.u_ibex_core.rvfi_rs1_data_q && wrapper.uut.u_ibex_core.multdiv_operand_b_ex == wrapper.uut.u_ibex_core.rvfi_rs2_data_q} {h_opst h_prevm h_ren} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{Hp} 300}
lemma tr_c4 {g01_aux_i.tr_m_4 == g01_aux_i.tr_r_4} {tr_c3} {} {{Hp} 300}
lemma ts_c4 {g01_aux_i.ts_n_4 == g01_aux_i.ts_r_4} {ts_c3} {} {{Hp} 300}
lemma tr_c5 {g01_aux_i.tr_m_5 == g01_aux_i.tr_r_5} {tr_c4} {} {{Hp} 300}
lemma ts_c5 {g01_aux_i.ts_n_5 == g01_aux_i.ts_r_5} {ts_c4} {} {{Hp} 300}
lemma v_ops {g01_aux_i.tv |-> g01_aux_i.dX_3 == g01_aux_i.sx3 && g01_aux_i.dY_3 == g01_aux_i.sy3 && g01_aux_i.dX_2 == g01_aux_i.sx2 && g01_aux_i.dY_2 == g01_aux_i.sy2 && g01_aux_i.dX_1 == g01_aux_i.sx1 && g01_aux_i.dY_1 == g01_aux_i.sy1 && g01_aux_i.dS_1 == 2'd2 && g01_aux_i.dO_1 == 2'd0} {k_stab} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{N} 300}
lemma tr_c6 {g01_aux_i.tr_m_6 == g01_aux_i.tr_r_6} {tr_c5} {} {{Hp} 300}
lemma ts_c6 {g01_aux_i.ts_n_6 == g01_aux_i.ts_r_6} {ts_c5} {} {{Hp} 300}
lemma v_res {g01_aux_i.tv |-> g01_aux_i.trw == (g01_aux_i.trd == 5'd0 ? 32'h0 : {g01_aux_i.dM_1[15:0], g01_aux_i.dM_3[15:0]}) && g01_aux_i.dA_2 == {18'b0, g01_aux_i.dM_3[31:16]} && g01_aux_i.dA_1 == {18'b0, g01_aux_i.dM_2[15:0]} && g01_aux_i.dA_3 == 34'h0} {} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{N} 300}
lemma b3_1 {g01_aux_i.tv |-> g01_aux_i.p3_1 == g01_aux_i.q3_1} {v_ops} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{Hp} 300}
lemma b1_1 {g01_aux_i.tv |-> g01_aux_i.p1_1 == g01_aux_i.q1_1} {v_ops} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{Hp} 300}
lemma tr_c7 {g01_aux_i.tr_m_7 == g01_aux_i.tr_r_7} {tr_c6} {} {{Hp} 300}
lemma ts_c7 {g01_aux_i.ts_n_7 == g01_aux_i.ts_r_7} {ts_c6} {} {{Hp} 300}
lemma b3_2 {g01_aux_i.tv |-> g01_aux_i.p3_2 == g01_aux_i.q3_2} {b3_1 v_ops} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{Hp} 300}
lemma b1_2 {g01_aux_i.tv |-> g01_aux_i.p1_2 == g01_aux_i.q1_2} {b1_1 v_ops} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{Hp} 300}
lemma tr_c8 {g01_aux_i.tr_m_8 == g01_aux_i.tr_r_8} {tr_c7} {} {{Hp} 300}
lemma ts_c8 {g01_aux_i.ts_n_8 == g01_aux_i.ts_r_8} {ts_c7} {} {{Hp} 300}
lemma b3_3 {g01_aux_i.tv |-> g01_aux_i.p3_3 == g01_aux_i.q3_3} {b3_2 v_ops} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{Hp} 300}
lemma b1_3 {g01_aux_i.tv |-> g01_aux_i.p1_3 == g01_aux_i.q1_3} {b1_2 v_ops} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{Hp} 300}
lemma tr_c9 {g01_aux_i.tr_m_9 == g01_aux_i.tr_r_9} {tr_c8} {} {{Hp} 300}
lemma ts_c9 {g01_aux_i.ts_n_9 == g01_aux_i.ts_r_9} {ts_c8} {} {{Hp} 300}
lemma b3_4 {g01_aux_i.tv |-> g01_aux_i.p3_4 == g01_aux_i.q3_4} {b3_3 v_ops} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{Hp} 300}
lemma b1_4 {g01_aux_i.tv |-> g01_aux_i.p1_4 == g01_aux_i.q1_4} {b1_3 v_ops} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{Hp} 300}
lemma tr_c10 {g01_aux_i.tr_m_10 == g01_aux_i.tr_r_10} {tr_c9} {} {{Hp} 300}
lemma ts_c10 {g01_aux_i.ts_n_10 == g01_aux_i.ts_r_10} {ts_c9} {} {{Hp} 300}
lemma b3_5 {g01_aux_i.tv |-> g01_aux_i.p3_5 == g01_aux_i.q3_5} {b3_4 v_ops} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{Hp} 300}
lemma b1_5 {g01_aux_i.tv |-> g01_aux_i.p1_5 == g01_aux_i.q1_5} {b1_4 v_ops} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{Hp} 300}
lemma tr_c11 {g01_aux_i.tr_m_11 == g01_aux_i.tr_r_11} {tr_c10} {} {{Hp} 300}
lemma ts_c11 {g01_aux_i.ts_n_11 == g01_aux_i.ts_r_11} {ts_c10} {} {{Hp} 300}
lemma b3_6 {g01_aux_i.tv |-> g01_aux_i.p3_6 == g01_aux_i.q3_6} {b3_5 v_ops} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{Hp} 300}
lemma b1_6 {g01_aux_i.tv |-> g01_aux_i.p1_6 == g01_aux_i.q1_6} {b1_5 v_ops} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{Hp} 300}
lemma tr_c12 {g01_aux_i.tr_m_12 == g01_aux_i.tr_r_12} {tr_c11} {} {{Hp} 300}
lemma ts_c12 {g01_aux_i.ts_n_12 == g01_aux_i.ts_r_12} {ts_c11} {} {{Hp} 300}
lemma b3_7 {g01_aux_i.tv |-> g01_aux_i.p3_7 == g01_aux_i.q3_7} {b3_6 v_ops} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{Hp} 300}
lemma b1_7 {g01_aux_i.tv |-> g01_aux_i.p1_7 == g01_aux_i.q1_7} {b1_6 v_ops} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{Hp} 300}
lemma tr_c13 {g01_aux_i.tr_m_13 == g01_aux_i.tr_r_13} {tr_c12} {} {{Hp} 300}
lemma ts_c13 {g01_aux_i.ts_n_13 == g01_aux_i.ts_r_13} {ts_c12} {} {{Hp} 300}
lemma b3_8 {g01_aux_i.tv |-> g01_aux_i.p3_8 == g01_aux_i.q3_8} {b3_7 v_ops} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{Hp} 300}
lemma b1_8 {g01_aux_i.tv |-> g01_aux_i.p1_8 == g01_aux_i.q1_8} {b1_7 v_ops} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{Hp} 300}
lemma tr_c14 {g01_aux_i.tr_m_14 == g01_aux_i.tr_r_14} {tr_c13} {} {{Hp} 300}
lemma ts_c14 {g01_aux_i.ts_n_14 == g01_aux_i.ts_r_14} {ts_c13} {} {{Hp} 300}
lemma b3_9 {g01_aux_i.tv |-> g01_aux_i.p3_9 == g01_aux_i.q3_9} {b3_8 v_ops} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{Hp} 300}
lemma b1_9 {g01_aux_i.tv |-> g01_aux_i.p1_9 == g01_aux_i.q1_9} {b1_8 v_ops} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{Hp} 300}
lemma tr_c15 {g01_aux_i.tr_m_15 == g01_aux_i.tr_r_15} {tr_c14} {} {{Hp} 300}
lemma ts_c15 {g01_aux_i.ts_n_15 == g01_aux_i.ts_r_15} {ts_c14} {} {{Hp} 300}
lemma b3_10 {g01_aux_i.tv |-> g01_aux_i.p3_10 == g01_aux_i.q3_10} {b3_9 v_ops} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{Hp} 300}
lemma b1_10 {g01_aux_i.tv |-> g01_aux_i.p1_10 == g01_aux_i.q1_10} {b1_9 v_ops} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{Hp} 300}
lemma tr_c16 {g01_aux_i.tr_m_16 == g01_aux_i.tr_r_16} {tr_c15} {} {{Hp} 300}
lemma ts_c16 {g01_aux_i.ts_n_16 == g01_aux_i.ts_r_16} {ts_c15} {} {{Hp} 300}
lemma b3_11 {g01_aux_i.tv |-> g01_aux_i.p3_11 == g01_aux_i.q3_11} {b3_10 v_ops} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{Hp} 300}
lemma b1_11 {g01_aux_i.tv |-> g01_aux_i.p1_11 == g01_aux_i.q1_11} {b1_10 v_ops} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{Hp} 300}
lemma tr_c17 {g01_aux_i.tr_m_17 == g01_aux_i.tr_r_17} {tr_c16} {} {{Hp} 300}
lemma ts_c17 {g01_aux_i.ts_n_17 == g01_aux_i.ts_r_17} {ts_c16} {} {{Hp} 300}
lemma b3_12 {g01_aux_i.tv |-> g01_aux_i.p3_12 == g01_aux_i.q3_12} {b3_11 v_ops} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{Hp} 300}
lemma b1_12 {g01_aux_i.tv |-> g01_aux_i.p1_12 == g01_aux_i.q1_12} {b1_11 v_ops} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{Hp} 300}
lemma TR {wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed == g01_aux_i.tr_rhs} {tr_c17} {} {{Hp} 300}
lemma ts_c18 {g01_aux_i.ts_n_18 == g01_aux_i.ts_r_18} {ts_c17} {} {{Hp} 300}
lemma b3_13 {g01_aux_i.tv |-> g01_aux_i.p3_13 == g01_aux_i.q3_13} {b3_12 v_ops} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{Hp} 300}
lemma b1_13 {g01_aux_i.tv |-> g01_aux_i.p1_13 == g01_aux_i.q1_13} {b1_12 v_ops} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{Hp} 300}
lemma ts_c19 {g01_aux_i.ts_n_19 == g01_aux_i.ts_r_19} {ts_c18} {} {{Hp} 300}
lemma rt1 {g01_aux_i.dM_1 == g01_aux_i.rt_1} {TR} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{N} 300}
lemma b3_14 {g01_aux_i.tv |-> g01_aux_i.p3_14 == g01_aux_i.q3_14} {b3_13 v_ops} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{Hp} 300}
lemma b1_14 {g01_aux_i.tv |-> g01_aux_i.p1_14 == g01_aux_i.q1_14} {b1_13 v_ops} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{Hp} 300}
lemma ts_c20 {g01_aux_i.ts_n_20 == g01_aux_i.ts_r_20} {ts_c19} {} {{Hp} 300}
lemma rt2 {g01_aux_i.dM_2 == g01_aux_i.rt_2} {rt1} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{N} 300}
lemma b3_15 {g01_aux_i.tv |-> g01_aux_i.p3_15 == g01_aux_i.q3_15} {b3_14 v_ops} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{Hp} 300}
lemma b1_15 {g01_aux_i.tv |-> g01_aux_i.p1_15 == g01_aux_i.q1_15} {b1_14 v_ops} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{Hp} 300}
lemma ts_c21 {g01_aux_i.ts_n_21 == g01_aux_i.ts_r_21} {ts_c20} {} {{Hp} 300}
lemma rt3 {g01_aux_i.dM_3 == g01_aux_i.rt_3} {rt2} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{N} 300}
lemma b3_16 {g01_aux_i.tv |-> g01_aux_i.p3_16 == g01_aux_i.q3_16} {b3_15 v_ops} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{Hp} 300}
lemma b1_16 {g01_aux_i.tv |-> g01_aux_i.p1_16 == g01_aux_i.q1_16} {b1_15 v_ops} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{Hp} 300}
lemma ts_c22 {g01_aux_i.ts_n_22 == g01_aux_i.ts_r_22} {ts_c21} {} {{Hp} 300}
lemma b3_17 {g01_aux_i.tv |-> g01_aux_i.p3_17 == g01_aux_i.q3_17} {b3_16 v_ops} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{Hp} 300}
lemma b1_17 {g01_aux_i.tv |-> g01_aux_i.p1_17 == g01_aux_i.q1_17} {b1_16 v_ops} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{Hp} 300}
lemma ts_c23 {g01_aux_i.ts_n_23 == g01_aux_i.ts_r_23} {ts_c22} {} {{Hp} 300}
lemma ts_c24 {g01_aux_i.ts_n_24 == g01_aux_i.ts_r_24} {ts_c23} {} {{Hp} 300}
lemma ts_c25 {g01_aux_i.ts_n_25 == g01_aux_i.ts_r_25} {ts_c24} {} {{Hp} 300}
lemma ts_c26 {g01_aux_i.ts_n_26 == g01_aux_i.ts_r_26} {ts_c25} {} {{Hp} 300}
lemma ts_c27 {g01_aux_i.ts_n_27 == g01_aux_i.ts_r_27} {ts_c26} {} {{Hp} 300}
lemma ts_c28 {g01_aux_i.ts_n_28 == g01_aux_i.ts_r_28} {ts_c27} {} {{Hp} 300}
lemma ts_c29 {g01_aux_i.ts_n_29 == g01_aux_i.ts_r_29} {ts_c28} {} {{Hp} 300}
lemma ts_c30 {g01_aux_i.ts_n_30 == g01_aux_i.ts_r_30} {ts_c29} {} {{Hp} 300}
lemma ts_c31 {g01_aux_i.ts_n_31 == g01_aux_i.ts_r_31} {ts_c30} {} {{Hp} 300}
lemma ts_c32 {g01_aux_i.ts_n_32 == g01_aux_i.ts_r_32} {ts_c31} {} {{Hp} 300}
lemma TS {checker_inst.insn_spec.result == g01_aux_i.ts_r_32} {ts_c32} {} {{N} 300}
target rvfi_testbench.checker_inst._assert_15 {TS b1_1 b1_10 b1_11 b1_12 b1_13 b1_14 b1_15 b1_16 b1_17 b1_2 b1_3 b1_4 b1_5 b1_6 b1_7 b1_8 b1_9 b3_1 b3_10 b3_11 b3_12 b3_13 b3_14 b3_15 b3_16 b3_17 b3_2 b3_3 b3_4 b3_5 b3_6 b3_7 b3_8 b3_9 rt1 rt2 rt3 v_ops v_res} {stopat checker_inst.insn_spec.result stopat wrapper.uut.u_ibex_core.ex_block_i.gen_multdiv_fast.multdiv_i.mac_res_signed} {{Hp} 600}
target rvfi_testbench.checker_inst._assert_1 {} {} {{Hp N} 900}
target rvfi_testbench.checker_inst._assert_2 {} {} {{Hp N} 900}
target rvfi_testbench.checker_inst._assert_3 {} {} {{Hp N} 900}
target rvfi_testbench.checker_inst._assert_4 {} {} {{Hp N} 900}
target rvfi_testbench.checker_inst._assert_5 {} {} {{Hp N} 900}
target rvfi_testbench.checker_inst._assert_6 {} {} {{Hp N} 900}
target rvfi_testbench.checker_inst._assert_7 {} {} {{Hp N} 900}
target rvfi_testbench.checker_inst._assert_8 {} {} {{Hp N} 900}
target rvfi_testbench.checker_inst._assert_9 {} {} {{Hp N} 900}
target rvfi_testbench.checker_inst._assert_10 {} {} {{Hp N} 900}
target rvfi_testbench.checker_inst._assert_11 {} {} {{Hp N} 900}
target rvfi_testbench.checker_inst._assert_12 {} {} {{Hp N} 900}
target rvfi_testbench.checker_inst._assert_13 {} {} {{Hp N} 900}
target rvfi_testbench.checker_inst._assert_14 {} {} {{Hp N} 900}
target rvfi_testbench.checker_inst._assert_16 {} {} {{Hp N} 900}
target rvfi_testbench.checker_inst._assert_17 {} {} {{Hp N} 900}
target rvfi_testbench.checker_inst._assert_18 {} {} {{Hp N} 900}
target rvfi_testbench.checker_inst._assert_19 {} {} {{Hp N} 900}
target rvfi_testbench.checker_inst._assert_20 {} {} {{Hp N} 900}
target rvfi_testbench.checker_inst._assert_21 {} {} {{Hp N} 900}
target rvfi_testbench.checker_inst._assert_22 {} {} {{Hp N} 900}
target rvfi_testbench.checker_inst._assert_18_1 {} {} {{Hp N} 900}
target rvfi_testbench.checker_inst._assert_19_1 {} {} {{Hp N} 900}
target rvfi_testbench.checker_inst._assert_20_1 {} {} {{Hp N} 900}
target rvfi_testbench.checker_inst._assert_21_1 {} {} {{Hp N} 900}
target rvfi_testbench.checker_inst._assert_22_1 {} {} {{Hp N} 900}
target rvfi_testbench.checker_inst._assert_18_2 {} {} {{Hp N} 900}
target rvfi_testbench.checker_inst._assert_19_2 {} {} {{Hp N} 900}
target rvfi_testbench.checker_inst._assert_20_2 {} {} {{Hp N} 900}
target rvfi_testbench.checker_inst._assert_21_2 {} {} {{Hp N} 900}
target rvfi_testbench.checker_inst._assert_22_2 {} {} {{Hp N} 900}
target rvfi_testbench.checker_inst._assert_18_3 {} {} {{Hp N} 900}
target rvfi_testbench.checker_inst._assert_19_3 {} {} {{Hp N} 900}
target rvfi_testbench.checker_inst._assert_20_3 {} {} {{Hp N} 900}
target rvfi_testbench.checker_inst._assert_21_3 {} {} {{Hp N} 900}
target rvfi_testbench.checker_inst._assert_22_3 {} {} {{Hp N} 900}
target rvfi_testbench.checker_inst._assert_23 {} {} {{Hp N} 900}
