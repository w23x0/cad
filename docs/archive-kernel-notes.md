# Archived dual-kernel notes

The dual-kernel benchmark (SMLib + OCCT, 31 hand-computed `bench/` parts,
`fuzz/` boolean scanner, `FINDINGS.md`, `docs/upstream-issues/`) was removed on
2026-12-06. The full state is preserved at git tag `archive/dual-kernel-2026-10`
(commit `2270982`).

Why `smlibpy` is no longer a kernel here (finding F-1 in the archived
`FINDINGS.md`): booleans between overlapping solids were unreliable in smlibpy
0.3.3 and 0.5.0. Example: `Cylinder(20, 8)` with a `Torus(20, 2)` crossing its
side wall gave union = the torus alone and cut = an empty invalid body on 0.3.3,
and a half-counted overlap on 0.5.0, while OCCT matched the analytic value and a
2e8-sample Monte Carlo. The old bench only stayed green by avoiding those cases.

`build123d` (OCCT) is now the only kernel. To read the old material:
`git show archive/dual-kernel-2026-10:FINDINGS.md`.
