# cad

A thin personal 3D engineering tool layer between a coding agent (Claude Code,
Codex, pi), the `build123d` (OCCT) kernel, and JLCPCB 3D printing / CNC.

It does three things:

1. **Run and look**: execute a build123d script, measure the solid, export
   STEP/STL, and render a hidden-line engineering view (SVG/PNG).
2. **Deterministic geometry checks**: topology gates, interference between
   solids, STL watertightness, and the spec constraints you declare (bounding
   box, minimum wall, custom hooks).
3. **`engineering-log.jsonl`**: an append-only record of decisions, JLCPCB
   orders and caliper/assembly observations, in the same line format as the
   sibling repo [`w23x0/partspec`](https://github.com/w23x0/partspec).

The former dual-kernel benchmark (SMLib + OCCT, 31 hand-computed parts, boolean
fuzzer) is archived at tag `archive/dual-kernel-2026-10`; see
[`docs/archive-kernel-notes.md`](docs/archive-kernel-notes.md).

## Install

```bash
uv venv .venv --python 3.13
uv pip install --python .venv/bin/python -e ".[dev]"
```

Entry points: `cad-tool` (CLI) and `cad-mcp` (stdio MCP server).

## Model scripts

```python
from build123d import *

case = Box(40, 30, 12) - Box(36, 26, 10).moved(Location((0, 0, 1)))
result = case                 # or: def build(): return case
# result = [case, board]      # a list of shapes is an assembly


def check(shape):             # optional custom assertions
    return [{"id": "hole_pitch", "status": "pass", "expected": 24.0, "actual": 24.0}]
```

`.step`/`.stp` files load as B-rep. `.stl` files load as a mesh only: the B-rep
checks then report `not_run`.

## CLI

```bash
cad-tool measure  part.py                     # volume, bbox, centroid, solids, faces, edges, valid
cad-tool check    part.py --spec spec.json    # JSON report; exit 0 ok / 1 fail / 2 input error
cad-tool export   part.py out/                # model.step, model.stl, sheet.svg, sheet.png
cad-tool export   part.py --file part.stl     # one file: step stp stl brep gltf obj svg dxf png
cad-tool snapshot part.py view.png --view iso # sheet | iso | front | back | left | right | top | bottom
```

### `check`

Every item is `{"id", "status", "expected", "actual", "message"}` with status
`pass | fail | warn | not_run`. The report is `ok` when nothing failed.

Always run, no spec needed:

| id | fails when |
|---|---|
| `topology.valid` | the B-rep is invalid |
| `topology.solids` | there is no solid |
| `topology.degenerate` | faces outside any solid (sheets), open shells, ~zero-volume solids |
| `assembly.interference` | any pair of solids intersects by more than 1e-6 mm³ (2–16 solids; otherwise `not_run`) |
| `mesh.watertight` | the exported STL is not watertight |
| `mesh.degenerate_faces` | the exported STL has zero-area triangles |

Optional `spec.json` (unknown keys are an error):

```json
{
  "expected_solids": 1,
  "bbox_mm": {"target": [89.6, 58.0, 6.0], "tol": 0.1, "max": [250, 250, 250]},
  "min_wall_mm": {"value": 1.2, "severity": "fail", "samples": 4000},
  "allow_interference_mm3": 0.0
}
```

- `bbox_mm`: `target` with `tol` (number or per axis) and/or `min`/`max`; `null`
  skips an axis.
- `min_wall_mm`: number or object. Inward ray casting from sampled surface
  points of the exported STL (seeded, deterministic). It is a sampled
  approximation, not feature recognition, and needs a watertight mesh.
- Passing geometry checks does not prove the printed part fits; caliper and
  assembly results belong in the engineering log.

## MCP server

```json
{
  "mcpServers": {
    "cad": {
      "command": "/path/to/cad/.venv/bin/cad-mcp",
      "env": {"CAD_OUT": "/path/to/output"}
    }
  }
}
```

Tools: `run_script(code)`, `measure()`, `check_spec(spec | spec_path)`,
`snapshot(path, view)`, `export(path, format)`, `reset()`. The session is
persistent (variables survive between calls) and runs in a worker subprocess,
so a kernel crash only resets the session. A `check(shape)` function defined in
the session is used as the custom hook. Relative paths resolve under `$CAD_OUT`
(default `./out`).

## `engineering-log.jsonl`

One JSON object per line, addressed by 1-based line number, append-only.
Objective facts and pointers only, no summaries or evaluations.

```bash
cad-tool log add-decision --fact "外壳壁厚取 1.6mm" --basis spec --artifact out/case.step
cad-tool log add-order --process 3dp_fdm --decision-line 1 --order-ref JLC-2412 \
    --unit case-v1-#1 --unit case-v1-#2 --param material=PLA --param layer_mm=0.2
cad-tool log add-obs --target-line 2 --unit case-v1-#1 \
    --measured inner_width_mm=54.15 --measured pcb_fits=true --rework "锉平卡扣 0.2mm"
cad-tool log verify            # add --file PATH for another log, --no-hashes to skip sha256
```

```jsonl
{"ts":"2026-12-06T14:19:50Z","domain":"cad","kind":"decision","commit":"working-tree","artifacts":[{"path":"out/case.step","sha256":"8173…"}],"fact":"外壳壁厚取 1.6mm","basis":"spec"}
{"ts":"2026-12-06T14:20:02Z","domain":"cad","kind":"order","vendor":"jlcpcb","process":"3dp_fdm","decision_line":1,"order_ref":"JLC-2412","units":["case-v1-#1","case-v1-#2"],"params":{"material":"PLA","layer_mm":0.2}}
{"ts":"2026-12-09T10:05:11Z","domain":"cad","kind":"observation","target_line":2,"unit":"case-v1-#1","measured":{"inner_width_mm":54.15,"pcb_fits":true},"rework":"锉平卡扣 0.2mm"}
```

| kind | required | optional |
|---|---|---|
| all | `ts` (ISO-8601 with timezone), `domain` (`cad`/`pcb`), `kind` | |
| `decision` | `commit` (hash or `working-tree`), `artifacts` (`[{path, sha256}]`, paths relative to the log), `fact`, `basis` (`spec` `datasheet_quote` `calculation` `simulation` `measurement` `model_claim_only`) | `origin` (`human_proposed` `agent_proposed_human_approved`), `source_ref` |
| `order` | `vendor`, `process` (`3dp_fdm` `3dp_sla` `3dp_sls` `cnc` `pcb_smt` `pcb_bare`), `decision_line`, `order_ref`, `units`, `params` | |
| `observation` | `target_line` (an earlier order or decision), `unit`, `measured` | `rework`, `evidence` |

`append` refuses an event that would be invalid (bad enum, missing field, a
line reference that is not an earlier line of the right kind, a unit not in the
target order). `verify` also reports corrupt JSON, blank lines, a missing final
newline and artifacts whose sha256 changed, and prints the log's own sha256.
Without `--commit`, the commit is the git HEAD when the tree is clean (the log
file itself ignored), otherwise `working-tree`.

## Development

```bash
.venv/bin/ruff check .
.venv/bin/python -m pytest
```

Test fixtures in `tests/fixtures/`: a case with holes and a custom hook, a
clearance fit, an overlapping pair, a zero-thickness sheet, a 0.6 mm fin.

## License

MIT. Dependencies keep their own licenses: build123d (Apache-2.0), OCCT
(LGPL-2.1 with exception), trimesh (MIT).
