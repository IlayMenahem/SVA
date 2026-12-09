lemma le9 {q <= 4'd9} {} {} {Hp 60}
lemma lie {q == 4'd0} {} {} {Hp 60}
target never12 {le9} {} {Hp 60}
target k_stable {} {} {Hp 60}
target never5 {lie} {} {Hp 60}
witness reach9 {en} {Ht 60}
