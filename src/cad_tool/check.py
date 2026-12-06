"""Deterministic geometry checks for parts sent to JLCPCB 3D printing / CNC.

Every check item is ``{"id", "status", "expected", "actual", "message"}`` with
``status`` one of ``pass | fail | warn | not_run``. ``not_run`` always says why;
a check that could not run is never reported as ``pass``.

Default gates (no spec needed): B-rep validity, at least one solid, no free
faces / open shells / zero-volume solids, pairwise interference for 2-16
solids, STL watertightness and degenerate triangles. ``spec.json`` adds
``expected_solids``, ``bbox_mm``, ``min_wall_mm`` and
``allow_interference_mm3``. A model script may expose
``check(shape) -> list[dict]`` whose items are merged into the report.
"""

from __future__ import annotations

import json
import os
import traceback
from pathlib import Path
from typing import Any

from . import geometry
from .geometry import Model

STATUSES = ("pass", "fail", "warn", "not_run")
INTERFERENCE_TOL_MM3 = 1e-6
MAX_INTERFERENCE_SOLIDS = 16
ZERO_VOLUME_MM3 = 1e-9
WALL_SAMPLES = 4000
WALL_SEED = 0
SPEC_KEYS = ("expected_solids", "bbox_mm", "min_wall_mm", "allow_interference_mm3")


class SpecError(ValueError):
    """The spec file is malformed (unknown key, wrong type, bad value)."""


def item(
    id: str, status: str, expected: Any = None, actual: Any = None, message: str = ""
) -> dict[str, Any]:
    assert status in STATUSES, status
    return {"id": id, "status": status, "expected": expected, "actual": actual, "message": message}


# --------------------------------------------------------------------- spec


def _num(value: Any, where: str, *, minimum: float | None = None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SpecError(f"{where}: expected a number, got {value!r}")
    if minimum is not None and value < minimum:
        raise SpecError(f"{where}: must be >= {minimum}, got {value}")
    return float(value)


def _triple(value: Any, where: str, *, allow_null: bool = False) -> list[float | None]:
    if not isinstance(value, list) or len(value) != 3:
        raise SpecError(f"{where}: expected a list of 3 numbers, got {value!r}")
    out: list[float | None] = []
    for k, v in enumerate(value):
        if v is None and allow_null:
            out.append(None)
        else:
            out.append(_num(v, f"{where}[{k}]"))
    return out


def validate_spec(spec: Any) -> dict[str, Any]:
    """Return a normalised copy of ``spec`` or raise SpecError."""
    if spec is None:
        return {}
    if not isinstance(spec, dict):
        raise SpecError("spec must be a JSON object")
    unknown = sorted(set(spec) - set(SPEC_KEYS) - {"description"})
    if unknown:
        raise SpecError(f"unknown spec keys {unknown}; allowed: {list(SPEC_KEYS)}")
    out: dict[str, Any] = {}
    if "expected_solids" in spec:
        n = spec["expected_solids"]
        if isinstance(n, bool) or not isinstance(n, int) or n < 1:
            raise SpecError(f"expected_solids: expected an integer >= 1, got {n!r}")
        out["expected_solids"] = n
    if "bbox_mm" in spec:
        bb = spec["bbox_mm"]
        if not isinstance(bb, dict) or not bb:
            raise SpecError("bbox_mm: expected an object with target/tol or min/max")
        extra = sorted(set(bb) - {"target", "tol", "min", "max"})
        if extra:
            raise SpecError(f"bbox_mm: unknown keys {extra}")
        norm: dict[str, Any] = {}
        if "target" in bb:
            norm["target"] = _triple(bb["target"], "bbox_mm.target", allow_null=True)
            tol = bb.get("tol", 0.1)
            if isinstance(tol, list):
                norm["tol"] = [_num(t, "bbox_mm.tol", minimum=0) for t in _triple(tol, "tol")]
            else:
                norm["tol"] = [_num(tol, "bbox_mm.tol", minimum=0)] * 3
        elif "tol" in bb:
            raise SpecError("bbox_mm.tol needs bbox_mm.target")
        for key in ("min", "max"):
            if key in bb:
                norm[key] = _triple(bb[key], f"bbox_mm.{key}", allow_null=True)
        out["bbox_mm"] = norm
    if "min_wall_mm" in spec:
        mw = spec["min_wall_mm"]
        if not isinstance(mw, dict):
            mw = {"value": mw}
        extra = sorted(set(mw) - {"value", "severity", "samples"})
        if extra:
            raise SpecError(f"min_wall_mm: unknown keys {extra}")
        severity = mw.get("severity", "fail")
        if severity not in ("fail", "warn"):
            raise SpecError("min_wall_mm.severity must be 'fail' or 'warn'")
        samples = mw.get("samples", WALL_SAMPLES)
        if isinstance(samples, bool) or not isinstance(samples, int) or samples < 100:
            raise SpecError("min_wall_mm.samples must be an integer >= 100")
        out["min_wall_mm"] = {
            "value": _num(mw.get("value"), "min_wall_mm.value", minimum=0),
            "severity": severity,
            "samples": samples,
        }
    if "allow_interference_mm3" in spec:
        out["allow_interference_mm3"] = _num(
            spec["allow_interference_mm3"], "allow_interference_mm3", minimum=0
        )
    return out


def load_spec(path: str | os.PathLike[str] | None) -> dict[str, Any]:
    if path is None:
        return {}
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SpecError(f"{path}: invalid JSON: {exc}") from exc
    return validate_spec(raw)


# -------------------------------------------------------------------- gates


def _brep_gates(shape: Any) -> list[dict[str, Any]]:
    valid = bool(shape.is_valid)
    solids = shape.solids()
    items = [
        item("topology.valid", "pass" if valid else "fail", True, valid, "BRepCheck validity"),
        item(
            "topology.solids",
            "pass" if solids else "fail",
            ">= 1",
            len(solids),
            "" if solids else "no closed solid in the model",
        ),
    ]
    free_faces = max(0, len(shape.faces()) - sum(len(s.faces()) for s in solids))
    open_solids = [i for i, s in enumerate(solids) if not s.is_manifold]
    thin = [i for i, s in enumerate(solids) if abs(float(s.volume)) < ZERO_VOLUME_MM3]
    problems = []
    if free_faces:
        problems.append(f"{free_faces} face(s) not part of any solid (sheet/shell geometry)")
    if open_solids:
        problems.append(f"solid(s) {open_solids} have open (non-manifold) shells")
    if thin:
        problems.append(f"solid(s) {thin} have ~zero volume")
    items.append(
        item(
            "topology.degenerate",
            "fail" if problems else "pass",
            {"free_faces": 0, "open_solids": [], "zero_volume_solids": []},
            {"free_faces": free_faces, "open_solids": open_solids, "zero_volume_solids": thin},
            "; ".join(problems),
        )
    )
    return items


def _interference_gate(shape: Any, allowed: float) -> tuple[dict[str, Any], list[Any]]:
    n = len(shape.solids())
    if n < 2:
        return item(
            "assembly.interference",
            "not_run",
            message=f"{n} solid(s): pairwise interference needs at least 2",
        ), []
    if n > MAX_INTERFERENCE_SOLIDS:
        return item(
            "assembly.interference",
            "not_run",
            message=f"{n} solids exceeds the {MAX_INTERFERENCE_SOLIDS}-solid limit",
        ), []
    pairs = geometry.interference(shape)
    limit = max(allowed, INTERFERENCE_TOL_MM3)
    bad = [p for p in pairs if p["volume_mm3"] > limit]
    worst = max((p["volume_mm3"] for p in pairs), default=0.0)
    msg = (
        "overlapping solid pairs: "
        + ", ".join(f"{p['a']}&{p['b']}={p['volume_mm3']:.6g} mm3" for p in bad)
        if bad
        else f"{n} solids, {len(pairs)} pair(s) with touching bounding boxes intersected"
    )
    return item(
        "assembly.interference",
        "fail" if bad else "pass",
        f"<= {limit:g} mm3 per pair",
        worst,
        msg,
    ), pairs


def _mesh_gates(model: Model) -> tuple[list[dict[str, Any]], Any]:
    try:
        mesh = model.mesh()
    except Exception as exc:  # export or load failed: report, never swallow
        msg = f"STL export/load failed: {type(exc).__name__}: {exc}"
        return [item("mesh.watertight", "fail", True, None, msg)], None
    watertight = bool(mesh.is_watertight)
    degenerate = int(len(mesh.faces) - int(mesh.nondegenerate_faces().sum()))
    return [
        item(
            "mesh.watertight",
            "pass" if watertight else "fail",
            True,
            watertight,
            f"{len(mesh.faces)} triangles, winding consistent: {bool(mesh.is_winding_consistent)}",
        ),
        item(
            "mesh.degenerate_faces",
            "pass" if degenerate == 0 else "fail",
            0,
            degenerate,
            "zero-area triangles in the exported STL" if degenerate else "",
        ),
    ], mesh


# --------------------------------------------------------------- spec checks


def _bbox_check(size: list[float], bb: dict[str, Any]) -> dict[str, Any]:
    failures = []
    axes = "XYZ"
    if "target" in bb:
        for k in range(3):
            t = bb["target"][k]
            if t is not None and abs(size[k] - t) > bb["tol"][k]:
                failures.append(f"{axes[k]}={size[k]:.4f} not within {t}±{bb['tol'][k]}")
    for k in range(3):
        lo = bb.get("min", [None] * 3)[k]
        hi = bb.get("max", [None] * 3)[k]
        if lo is not None and size[k] < lo:
            failures.append(f"{axes[k]}={size[k]:.4f} < min {lo}")
        if hi is not None and size[k] > hi:
            failures.append(f"{axes[k]}={size[k]:.4f} > max {hi}")
    return item("spec.bbox_mm", "fail" if failures else "pass", bb, size, "; ".join(failures))


def wall_thickness_samples(mesh: Any, samples: int, seed: int = WALL_SEED) -> list[float]:
    """Local thickness by inward ray casting from sampled surface points.

    Each sample point is moved a hair inside along the inverted face normal and
    a ray is cast inward; the distance to the first hit is the local thickness.
    This is a sampled approximation, not feature recognition: walls thinner
    than the sampling density can be missed on very small faces.
    """
    import numpy as np
    import trimesh

    eps = 1e-4
    points, face_idx = trimesh.sample.sample_surface(mesh, samples, seed=seed)
    inward = -mesh.face_normals[face_idx]
    origins = points + inward * eps
    hits, ray_idx, _ = mesh.ray.intersects_location(origins, inward, multiple_hits=False)
    if len(hits) == 0:
        return []
    dist = np.linalg.norm(hits - origins[ray_idx], axis=1) + eps
    return sorted(float(d) for d in dist)


def _wall_check(mesh: Any, cfg: dict[str, Any]) -> dict[str, Any]:
    expected = f">= {cfg['value']} mm"
    if mesh is None or not mesh.is_watertight:
        return item(
            "spec.min_wall_mm",
            "not_run",
            expected,
            message="needs a watertight mesh (see mesh.watertight)",
        )
    dist = wall_thickness_samples(mesh, cfg["samples"])
    if not dist:
        return item("spec.min_wall_mm", "not_run", expected, message="no ray hits")
    actual = dist[0]
    p01 = dist[int(0.01 * (len(dist) - 1))]
    msg = (
        f"sampled approximation: {cfg['samples']} surface points (seed {WALL_SEED}), "
        f"{len(dist)} ray hits, 1st percentile {p01:.3f} mm"
    )
    status = "pass" if actual >= cfg["value"] else cfg["severity"]
    return item("spec.min_wall_mm", status, expected, round(actual, 4), msg)


def _custom_items(model: Model) -> list[dict[str, Any]]:
    if model.hook is None:
        return []
    try:
        raw = model.hook(model.shape)
    except Exception:
        tb = traceback.format_exc(limit=4)
        return [item("custom.hook", "fail", message=f"check() raised:\n{tb}")]
    if not isinstance(raw, (list, tuple)):
        return [item("custom.hook", "fail", message="check() must return a list of dicts")]
    out = []
    for n, entry in enumerate(raw):
        if not isinstance(entry, dict) or entry.get("status") not in STATUSES:
            out.append(
                item(
                    f"custom.{n}",
                    "fail",
                    message=f"malformed item {entry!r}: needs status in {list(STATUSES)}",
                )
            )
            continue
        cid = str(entry.get("id") or n)
        out.append(
            item(
                cid if cid.startswith("custom.") else f"custom.{cid}",
                entry["status"],
                entry.get("expected"),
                entry.get("actual"),
                str(entry.get("message", "")),
            )
        )
    return out


# ---------------------------------------------------------------- top level


def run_check(model: Model, spec: dict[str, Any] | None = None) -> dict[str, Any]:
    spec = validate_spec(spec)
    checks: list[dict[str, Any]] = []
    shape = model.shape
    report: dict[str, Any] = {"model": model.source, "input": model.kind}

    if shape is not None:
        report["metrics"] = geometry.metrics(shape)
        checks += _brep_gates(shape)
        inter, pairs = _interference_gate(shape, spec.get("allow_interference_mm3", 0.0))
        checks.append(inter)
        if pairs:
            report["interference"] = pairs
    else:
        reason = "mesh input (.stl): no B-rep topology available"
        for cid in ("topology.valid", "topology.solids", "topology.degenerate"):
            checks.append(item(cid, "not_run", message=reason))
        checks.append(item("assembly.interference", "not_run", message=reason))

    mesh_items, mesh = _mesh_gates(model)
    checks += mesh_items
    if shape is None and mesh is not None:
        report["metrics"] = geometry.mesh_metrics(mesh)

    metrics = report.get("metrics", {})
    if "expected_solids" in spec:
        want = spec["expected_solids"]
        if shape is not None:
            got, note = metrics["solids"], ""
        elif mesh is not None:
            got, note = int(mesh.body_count), "mesh input: counted connected mesh bodies"
        else:
            got, note = None, ""
        if got is None:
            checks.append(item("spec.expected_solids", "not_run", want, message="no geometry"))
        else:
            checks.append(
                item("spec.expected_solids", "pass" if got == want else "fail", want, got, note)
            )
    if "bbox_mm" in spec:
        if "bbox_mm" in metrics:
            checks.append(_bbox_check(metrics["bbox_mm"], spec["bbox_mm"]))
        else:
            checks.append(item("spec.bbox_mm", "not_run", spec["bbox_mm"], message="no geometry"))
    if "min_wall_mm" in spec:
        checks.append(_wall_check(mesh, spec["min_wall_mm"]))
    checks += _custom_items(model)

    summary = {s: sum(1 for c in checks if c["status"] == s) for s in STATUSES}
    report.update(checks=checks, summary=summary, ok=summary["fail"] == 0)
    return report
