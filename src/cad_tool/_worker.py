"""Persistent build123d session process for the MCP server.

JSON lines on stdin; responses on a private copy of the original stdout, while
file descriptor 1 is pointed at stderr so that anything OCCT or user code
writes at the C level cannot corrupt the protocol. Python-level prints from
``exec`` are captured and returned as ``stdout``.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import traceback
from pathlib import Path
from typing import Any


def main() -> int:
    proto = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)
    sys.stdout = io.TextIOWrapper(os.fdopen(1, "wb", closefd=False), encoding="utf-8")

    from . import geometry
    from .check import run_check

    ns: dict[str, Any] = {"__name__": "__cad_session__"}
    shape: Any = None

    def need_shape() -> Any:
        if shape is None:
            raise RuntimeError("no shape in session; run_script first")
        return shape

    for line in sys.stdin:
        if not line.strip():
            continue
        req = json.loads(line)
        op = req.get("op")
        resp: dict[str, Any] = {"id": req.get("id")}
        try:
            if op == "exec":
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    exec(compile(req["code"], "<agent>", "exec"), ns)
                shape = geometry.pick_shape(ns)
                resp["stdout"] = buf.getvalue()[-20000:]
                resp["metrics"] = None if shape is None else geometry.metrics(shape)
            elif op == "measure":
                resp["metrics"] = geometry.metrics(need_shape())
            elif op == "check":
                hook = ns.get("check")
                model = geometry.Model(
                    "<session>", "script", need_shape(), hook if callable(hook) else None
                )
                resp["report"] = run_check(model, req.get("spec"))
            elif op == "export":
                resp["file"] = geometry.export(
                    need_shape(), Path(req["path"]), req.get("format", "")
                )
            elif op == "snapshot":
                resp["file"] = geometry.snapshot(need_shape(), Path(req["path"]), req["view"])
            elif op == "reset":
                ns = {"__name__": "__cad_session__"}
                shape = None
            else:
                raise ValueError(f"unknown op {op!r}")
            resp["ok"] = True
        except Exception:
            resp = {"id": req.get("id"), "ok": False, "error": traceback.format_exc(limit=8)}
        proto.write(json.dumps(resp) + "\n")
        proto.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
