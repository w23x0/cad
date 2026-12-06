"""``cad-mcp``: stdio MCP server with one persistent build123d (OCCT) session.

Tools: run_script, measure, check_spec, snapshot, export, reset. The session
lives in a worker subprocess, so a kernel crash costs the session, not the
server; the next call starts a fresh one.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer

from .check import SpecError, load_spec, validate_spec

OUT_ROOT = Path(os.environ.get("CAD_OUT") or Path.cwd() / "out")

INSTRUCTIONS = """\
build123d (OCCT) session for parts made by JLCPCB 3D printing / CNC.

1. run_script(code): Python with `from build123d import *`; assign the final
   shape to `result` (a list of shapes = an assembly). Variables persist.
2. measure(): volume, bbox, centroid, solids, faces, edges, validity.
3. check_spec(spec | spec_path): deterministic gates (valid B-rep, no sheets or
   open shells, zero interference between solids, watertight STL) plus
   optional spec keys expected_solids, bbox_mm, min_wall_mm,
   allow_interference_mm3. A `check(shape)` function defined in the session
   is run as a custom hook. Statuses: pass/fail/warn/not_run; geometry passing
   is not proof the physical part fits.
4. snapshot(view) for a hidden-line PNG you can look at; export(path) for
   STEP/STL/... Relative paths resolve under $CAD_OUT (default ./out).
Units: millimetres, degrees, Z up.
"""

mcp = MCPServer(name="cad", instructions=INSTRUCTIONS)


class Session:
    def __init__(self) -> None:
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "cad_tool._worker"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            bufsize=1,
            env=dict(os.environ, PYTHONUNBUFFERED="1"),
        )
        self.seq = 0

    def alive(self) -> bool:
        return self.proc.poll() is None

    def call(self, op: str, **kwargs: Any) -> dict[str, Any]:
        assert self.proc.stdin is not None and self.proc.stdout is not None
        self.seq += 1
        self.proc.stdin.write(json.dumps({"id": self.seq, "op": op, **kwargs}) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            return {"ok": False, "error": "session process exited; the next call starts a new one"}
        return json.loads(line)

    def close(self) -> None:
        if self.proc.stdin:
            self.proc.stdin.close()
        self.proc.terminate()


_session: Session | None = None
_lock = threading.Lock()


def _call(op: str, **kwargs: Any) -> dict[str, Any]:
    global _session
    with _lock:
        if _session is None or not _session.alive():
            _session = Session()
        resp = _session.call(op, **kwargs)
    resp.pop("id", None)
    return resp


def _target(path: str, default: str) -> Path:
    p = Path(path).expanduser() if path else OUT_ROOT / default
    return p if p.is_absolute() else OUT_ROOT / p


@mcp.tool()
def run_script(code: str) -> dict[str, Any]:
    """Run build123d Python in the persistent session; set `result` to the shape.

    Returns captured stdout and metrics of the picked shape (or null).
    """
    return _call("exec", code=code)


@mcp.tool()
def measure() -> dict[str, Any]:
    """Metrics of the current shape: volume_mm3, bbox_mm, bbox_min/max_mm,
    centroid_mm, solids, faces, edges, valid."""
    return _call("measure")


@mcp.tool()
def check_spec(spec: dict[str, Any] | None = None, spec_path: str = "") -> dict[str, Any]:
    """Run the deterministic checks on the current shape.

    `spec` (inline object) or `spec_path` (JSON file) may set expected_solids,
    bbox_mm ({target, tol} and/or {min, max}), min_wall_mm (number or
    {value, severity, samples}) and allow_interference_mm3.
    """
    try:
        parsed = load_spec(spec_path) if spec_path else validate_spec(spec)
    except (SpecError, OSError) as exc:
        return {"ok": False, "error": f"bad spec: {exc}"}
    return _call("check", spec=parsed)


@mcp.tool()
def snapshot(path: str = "", view: str = "sheet") -> dict[str, Any]:
    """Hidden-line PNG (plus SVG) of the current shape.

    Views: sheet, iso, front, back, left, right, top, bottom.
    """
    return _call("snapshot", path=str(_target(path, f"snapshot_{view}.png")), view=view)


@mcp.tool()
def export(path: str = "", format: str = "") -> dict[str, Any]:
    """Export the current shape (step, stl, brep, gltf, obj, svg, dxf, png).

    Format defaults to the path suffix.
    """
    fmt = (format or Path(path or "model.step").suffix.lstrip(".") or "step").lower()
    return _call("export", path=str(_target(path, f"model.{fmt}")), format=fmt)


@mcp.tool()
def reset() -> dict[str, Any]:
    """Drop all session variables and the current shape."""
    return _call("reset")


def main() -> None:
    try:
        mcp.run("stdio")
    finally:
        if _session is not None:
            _session.close()


if __name__ == "__main__":
    main()
