# Changelog

## 0.2.0 — 2026-12-06

Pivot from the dual-kernel benchmark to a single-kernel engineering tool layer
(see `AGENTS.md`, `HANDOVER.md`). The previous state is archived at tag
`archive/dual-kernel-2026-10`.

Removed

- `fuzz/` (boolean fuzzer, report, findings), all 31 `bench/` parts,
  `FINDINGS.md`, `docs/upstream-issues/`.
- The smlibpy kernel, cross-kernel comparison, and the hard-coded
  `~/CAD/smlibpy` interpreter paths in `verify/` and `mcp/`.

Added

- Installable package `cad-tool` (`pyproject.toml`, `src/cad_tool/`) with the
  `cad-tool` CLI and the `cad-mcp` MCP server.
- `cad-tool check`: topology gates (valid B-rep, solids present, no sheets /
  open shells / zero-volume solids), pairwise interference, STL watertightness
  and degenerate triangles, plus `spec.json` (`expected_solids`, `bbox_mm`,
  `min_wall_mm`, `allow_interference_mm3`) and a `check(shape)` script hook.
- `cad-tool log`: append-only `engineering-log.jsonl` (decision / order /
  observation) with reference, enum and artifact-hash verification.
- `tests/` with build123d fixtures; CLI and MCP end-to-end tests.

Changed

- `measure`, `export`, `snapshot` kept for build123d only; the MCP session is a
  single persistent build123d worker (`run_script`, `measure`, `check_spec`,
  `snapshot`, `export`, `reset`).
- CI: one Python 3.13 environment, `ruff check` and `pytest`.
