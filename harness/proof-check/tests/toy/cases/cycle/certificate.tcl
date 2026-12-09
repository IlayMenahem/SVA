lemma a {q <= 4'd9} {b} {} {Hp 60}
lemma b {q <= 4'd10} {a} {} {Hp 60}
target never12 {a} {} {Hp 60}
target k_stable {} {} {Hp 60}
witness never5 {} {Ht 60}
witness reach9 {en} {Ht 60}
