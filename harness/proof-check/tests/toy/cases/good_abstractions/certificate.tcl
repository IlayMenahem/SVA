lemma le9 {q <= 4'd9} {} {} {Hp 60}
lemma le15 {q <= 4'd15} {} {counter q} {Hp 60}
target never12 {le9} {stopat q} {Hp 60}
target k_stable {} {iva q} {Hp 60}
witness never5 {} {Ht 60}
witness reach9 {en} {Ht 60}
