"""Load, measure, export and render build123d (OCCT) models.

A model script exposes ``result = <shape>`` (a list/tuple of shapes becomes an
assembly compound) or ``def build(): return <shape>``. It may also expose
``check(shape) -> list[dict]`` as a custom assertion hook. ``.step``/``.stp``
files load as B-rep; ``.stl`` files load as a mesh only (B-rep metrics are then
unavailable and reported as such by the checker).
"""

from __future__ import annotations

import os
import runpy
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

VIEWS: dict[str, tuple[tuple[float, float, float], tuple[float, float, float]]] = {
    "iso": ((80, -120, 70), (0, 0, 1)),
    "front": ((0, -200, 0), (0, 0, 1)),
    "back": ((0, 200, 0), (0, 0, 1)),
    "right": ((200, 0, 0), (0, 0, 1)),
    "left": ((-200, 0, 0), (0, 0, 1)),
    "top": ((0, 0, 200), (0, 1, 0)),
    "bottom": ((0, 0, -200), (0, 1, 0)),
}

EXPORT_FORMATS = ("step", "stp", "stl", "brep", "gltf", "obj", "svg", "dxf", "png")


def is_shape(obj: Any) -> bool:
    return (
        obj is not None
        and hasattr(obj, "wrapped")
        and hasattr(obj, "volume")
        and callable(getattr(obj, "solids", None))
    )


def as_shape(obj: Any) -> Any | None:
    """Return a build123d shape for ``obj`` (lists of shapes become a Compound)."""
    if is_shape(obj):
        return obj
    if isinstance(obj, (list, tuple)) and obj and all(is_shape(o) for o in obj):
        from build123d import Compound

        return Compound(list(obj))
    return None


def pick_shape(ns: dict[str, Any]) -> Any | None:
    """Pick the model shape from a script namespace: result, build(), last shape."""
    shape = as_shape(ns.get("result"))
    if shape is not None:
        return shape
    build = ns.get("build")
    if callable(build):
        shape = as_shape(build())
        if shape is not None:
            return shape
    for name in reversed(list(ns)):
        if name.startswith("_"):
            continue
        if is_shape(ns[name]):
            return ns[name]
    return None


@dataclass
class Model:
    source: str
    kind: str  # "script" | "step" | "stl"
    shape: Any | None = None
    hook: Callable[[Any], Any] | None = None
    _mesh: Any = field(default=None, repr=False)

    def mesh(self) -> Any:
        """Triangle mesh as it would be sent to the printer (exported STL)."""
        if self._mesh is None:
            import trimesh

            if self.kind == "stl":
                self._mesh = trimesh.load_mesh(self.source, force="mesh")
            else:
                with tempfile.TemporaryDirectory() as tmp:
                    stl = Path(tmp) / "model.stl"
                    export(self.shape, stl, "stl")
                    self._mesh = trimesh.load_mesh(str(stl), force="mesh")
        return self._mesh


def load_model(path: str | os.PathLike[str]) -> Model:
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"model not found: {p}")
    suffix = p.suffix.lower()
    if suffix == ".py":
        ns = runpy.run_path(str(p), run_name="__model__")
        shape = pick_shape(ns)
        if shape is None:
            raise ValueError(f"{p}: define `result` or `build()` returning a build123d shape")
        hook = ns.get("check")
        return Model(str(p), "script", shape, hook if callable(hook) else None)
    if suffix in (".step", ".stp"):
        from build123d import import_step

        return Model(str(p), "step", import_step(str(p)))
    if suffix == ".stl":
        return Model(str(p), "stl")
    raise ValueError(f"{p}: unsupported model type {suffix!r} (use .py, .step, .stp or .stl)")


def _vec(v: Any) -> list[float]:
    return [float(v.X), float(v.Y), float(v.Z)]


def metrics(shape: Any) -> dict[str, Any]:
    """B-rep metrics of a build123d shape."""
    bb = shape.bounding_box()
    return {
        "volume_mm3": float(shape.volume),
        "bbox_mm": _vec(bb.size),
        "bbox_min_mm": _vec(bb.min),
        "bbox_max_mm": _vec(bb.max),
        "centroid_mm": _vec(shape.center()),
        "solids": len(shape.solids()),
        "faces": len(shape.faces()),
        "edges": len(shape.edges()),
        "valid": bool(shape.is_valid),
    }


def mesh_metrics(mesh: Any) -> dict[str, Any]:
    lo, hi = mesh.bounds
    return {
        "volume_mm3": float(mesh.volume),
        "bbox_mm": [float(h - lo_) for lo_, h in zip(lo, hi, strict=True)],
        "bbox_min_mm": [float(x) for x in lo],
        "bbox_max_mm": [float(x) for x in hi],
        "triangles": int(len(mesh.faces)),
        "bodies": int(mesh.body_count),
    }


def model_metrics(model: Model) -> dict[str, Any]:
    if model.shape is not None:
        return metrics(model.shape)
    return mesh_metrics(model.mesh())


def _bbox_overlap(a: Any, b: Any) -> bool:
    ba, bb = a.bounding_box(), b.bounding_box()
    lo_a, hi_a, lo_b, hi_b = _vec(ba.min), _vec(ba.max), _vec(bb.min), _vec(bb.max)
    return all(lo_a[k] <= hi_b[k] and lo_b[k] <= hi_a[k] for k in range(3))


def interference(shape: Any) -> list[dict[str, Any]]:
    """Pairwise boolean-intersection volumes between the solids of ``shape``.

    Pairs whose bounding boxes do not touch are skipped (volume 0 by
    construction). Returns one entry per pair that was intersected.
    """
    solids = shape.solids()
    pairs = []
    for i in range(len(solids)):
        for j in range(i + 1, len(solids)):
            if not _bbox_overlap(solids[i], solids[j]):
                continue
            inter = solids[i] & solids[j]
            vol = 0.0 if inter is None else abs(float(inter.volume))
            pairs.append({"a": i, "b": j, "volume_mm3": vol})
    return pairs


def _projected_svg(shape: Any, path: Path, view: str) -> Path:
    from build123d import ExportSVG, LineType

    origin, up = VIEWS["iso" if view == "sheet" else view]
    svg = ExportSVG(margin=3)
    svg.add_layer("visible", line_weight=0.35)
    svg.add_layer("hidden", line_weight=0.15, line_type=LineType.DASHED)
    visible, hidden = shape.project_to_viewport(origin, viewport_up=up)
    svg.add_shape(visible, layer="visible")
    if hidden:
        svg.add_shape(hidden, layer="hidden")
    svg.write(str(path))
    return path


def snapshot(shape: Any, path: str | os.PathLike[str], view: str = "iso") -> dict[str, str]:
    """Hidden-line engineering view: writes ``<name>.svg`` and the PNG ``path``."""
    view = view.lower()
    if view != "sheet" and view not in VIEWS:
        raise ValueError(f"unknown view {view!r}; use sheet or one of {sorted(VIEWS)}")
    png = Path(path)
    png.parent.mkdir(parents=True, exist_ok=True)
    svg = _projected_svg(shape, png.with_suffix(".svg"), view)
    import cairosvg

    cairosvg.svg2png(url=str(svg), write_to=str(png), scale=3.0, background_color="white")
    return {"path": str(png), "svg": str(svg), "view": view}


def export(shape: Any, path: str | os.PathLike[str], fmt: str = "") -> dict[str, str]:
    """Export ``shape``; ``fmt`` defaults to the file suffix."""
    import build123d as bd

    target = Path(path)
    fmt = (fmt or target.suffix).lower().lstrip(".")
    if fmt not in EXPORT_FORMATS:
        raise ValueError(f"unsupported format {fmt!r}; use one of {list(EXPORT_FORMATS)}")
    target.parent.mkdir(parents=True, exist_ok=True)
    if fmt == "png":
        return snapshot(shape, target, "sheet")
    if fmt == "svg":
        _projected_svg(shape, target, "iso")
    elif fmt == "dxf":
        origin, up = VIEWS["top"]
        visible, hidden = shape.project_to_viewport(origin, viewport_up=up)
        dxf = bd.ExportDXF()
        dxf.add_layer("visible")
        dxf.add_layer("hidden", line_type=bd.LineType.DASHED)
        dxf.add_shape(visible, layer="visible")
        if hidden:
            dxf.add_shape(hidden, layer="hidden")
        dxf.write(str(target))
    else:
        writers = {
            "step": bd.export_step,
            "stp": bd.export_step,
            "stl": bd.export_stl,
            "brep": bd.export_brep,
            "gltf": bd.export_gltf,
            "obj": getattr(bd, "export_obj", None),
        }
        writer = writers[fmt]
        if writer is None:
            raise ValueError(f"this build123d version has no {fmt} exporter")
        ok = writer(shape, str(target))
        if ok is False or not target.is_file():
            raise RuntimeError(f"{fmt} export failed for {target}")
    return {"path": str(target), "format": fmt}


def export_bundle(shape: Any, out_dir: str | os.PathLike[str]) -> dict[str, str]:
    """STEP + STL + hidden-line sheet (SVG/PNG) into ``out_dir``."""
    out = Path(out_dir)
    files = {
        "step": export(shape, out / "model.step")["path"],
        "stl": export(shape, out / "model.stl")["path"],
    }
    sheet = snapshot(shape, out / "sheet.png", "sheet")
    files["sheet_svg"] = sheet["svg"]
    files["sheet_png"] = sheet["path"]
    return files
