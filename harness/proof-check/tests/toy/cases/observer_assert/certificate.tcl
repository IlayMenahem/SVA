aux {aux_hist.sv}
lemma le9 {q <= 4'd9} {} {} {Hp 60}
lemma prev9 {##1 hist.prev <= 4'd9} {le9} {} {Hp 60}
target never12 {prev9 le9} {} {Hp 60}
target k_stable {} {} {Hp 60}
witness never5 {} {Ht 60}
witness reach9 {en} {Ht 60}
