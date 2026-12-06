"""``cad-tool`` command line.

    cad-tool measure  MODEL
    cad-tool check    MODEL [--spec spec.json] [--report report.json]
    cad-tool export   MODEL OUT_DIR            # STEP + STL + sheet.svg/png
    cad-tool export   MODEL --file part.step   # one file, format from suffix
    cad-tool snapshot MODEL out.png [--view iso|front|...|sheet]
    cad-tool log [--file engineering-log.jsonl] add-decision|add-order|add-obs|verify

Exit codes: 0 ok, 1 a check or log verification failed, 2 usage / input error.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import __version__, englog, geometry
from .check import SpecError, load_spec, run_check


def _emit(obj: Any) -> None:
    sys.stdout.write(json.dumps(obj, indent=2, ensure_ascii=False) + "\n")


def _brep(model: geometry.Model) -> Any:
    if model.shape is None:
        raise ValueError(f"{model.source}: needs a B-rep model (.py or .step), not a mesh")
    return model.shape


def cmd_measure(args: argparse.Namespace) -> int:
    model = geometry.load_model(args.model)
    out: dict[str, Any] = {"model": model.source, "input": model.kind}
    out["metrics"] = geometry.model_metrics(model)
    if model.shape is not None and 2 <= len(model.shape.solids()) <= 16:
        pairs = geometry.interference(model.shape)
        out["interference_mm3"] = max((p["volume_mm3"] for p in pairs), default=0.0)
    _emit(out)
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    spec = load_spec(args.spec)
    report = run_check(geometry.load_model(args.model), spec)
    if args.report:
        Path(args.report).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    _emit(report)
    return 0 if report["ok"] else 1


def cmd_export(args: argparse.Namespace) -> int:
    shape = _brep(geometry.load_model(args.model))
    if args.file:
        _emit(geometry.export(shape, args.file, args.format or ""))
    elif args.out_dir:
        _emit(geometry.export_bundle(shape, args.out_dir))
    else:
        raise ValueError("give OUT_DIR or --file PATH")
    return 0


def cmd_snapshot(args: argparse.Namespace) -> int:
    _emit(geometry.snapshot(_brep(geometry.load_model(args.model)), args.png, args.view))
    return 0


def _kv(pairs: list[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for pair in pairs:
        key, sep, raw = pair.partition("=")
        if not sep or not key:
            raise ValueError(f"expected KEY=VALUE, got {pair!r}")
        try:
            out[key] = json.loads(raw)
        except json.JSONDecodeError:
            out[key] = raw
    return out


def cmd_log(args: argparse.Namespace) -> int:
    path = Path(args.file)
    if args.log_cmd == "verify":
        if not path.exists():
            raise ValueError(f"log not found: {path}")
        report = englog.verify(path, check_hashes=not args.no_hashes)
        _emit(report)
        return 0 if report["ok"] else 1

    ev = englog.base_event(
        {"add-decision": "decision", "add-order": "order", "add-obs": "observation"}[args.log_cmd],
        args.domain,
    )
    if args.log_cmd == "add-decision":
        ev["commit"] = args.commit or englog.git_commit(path)
        ev["artifacts"] = [englog.artifact_entry(a, path) for a in args.artifact]
        ev["fact"] = args.fact
        ev["basis"] = args.basis
        if args.origin:
            ev["origin"] = args.origin
        if args.source_ref:
            try:
                ev["source_ref"] = json.loads(args.source_ref)
            except json.JSONDecodeError as exc:
                raise ValueError(f"--source-ref must be JSON: {exc}") from exc
    elif args.log_cmd == "add-order":
        ev.update(
            vendor=args.vendor,
            process=args.process,
            decision_line=args.decision_line,
            order_ref=args.order_ref,
            units=args.unit,
            params=_kv(args.param),
        )
    else:
        ev.update(target_line=args.target_line, unit=args.unit, measured=_kv(args.measured))
        if args.rework:
            ev["rework"] = args.rework
        if args.evidence:
            ev["evidence"] = args.evidence
    lineno = englog.append(path, ev)
    _emit({"file": str(path), "line": lineno, "event": json.loads(englog.serialize(ev))})
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="cad-tool", description=__doc__.splitlines()[0])
    ap.add_argument("--version", action="version", version=f"cad-tool {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("measure", help="B-rep (or mesh) metrics as JSON")
    p.add_argument("model")
    p.set_defaults(fn=cmd_measure)

    p = sub.add_parser("check", help="topology/manufacturability gates + spec.json")
    p.add_argument("model", help="model script (.py), .step/.stp or .stl")
    p.add_argument("--spec", help="spec.json with expected_solids/bbox_mm/min_wall_mm/...")
    p.add_argument("--report", help="also write the JSON report to this file")
    p.set_defaults(fn=cmd_check)

    p = sub.add_parser("export", help="STEP + STL + hidden-line sheet, or one file")
    p.add_argument("model")
    p.add_argument("out_dir", nargs="?")
    p.add_argument("--file", help="export one file; format from suffix")
    p.add_argument("--format", choices=geometry.EXPORT_FORMATS)
    p.set_defaults(fn=cmd_export)

    p = sub.add_parser("snapshot", help="hidden-line PNG (+ SVG) of the model")
    p.add_argument("model")
    p.add_argument("png")
    p.add_argument("--view", default="sheet", choices=["sheet", *geometry.VIEWS])
    p.set_defaults(fn=cmd_snapshot)

    p = sub.add_parser("log", help="append to / verify engineering-log.jsonl")
    p.add_argument("--file", default=englog.DEFAULT_NAME, help="log path (default: %(default)s)")
    lsub = p.add_subparsers(dest="log_cmd", required=True)
    p.set_defaults(fn=cmd_log)

    d = lsub.add_parser("add-decision", help="a design decision with artifact hashes")
    d.add_argument("--fact", required=True, help="objective statement of what was decided")
    d.add_argument("--basis", required=True, choices=englog.BASIS)
    d.add_argument("--artifact", action="append", default=[], help="file to hash (repeat)")
    d.add_argument("--commit", help="git hash or 'working-tree' (default: detect)")
    d.add_argument("--origin", choices=englog.ORIGINS)
    d.add_argument("--source-ref", help='JSON, e.g. {"tool":"claude-code","session_id":"..."}')
    d.add_argument("--domain", default="cad", choices=englog.DOMAINS)

    o = lsub.add_parser("add-order", help="a JLCPCB manufacturing order")
    o.add_argument("--process", required=True, choices=englog.PROCESSES)
    o.add_argument("--decision-line", required=True, type=int)
    o.add_argument("--order-ref", required=True)
    o.add_argument("--unit", action="append", required=True, help="physical unit id (repeat)")
    o.add_argument("--param", action="append", default=[], help="KEY=VALUE (JSON value ok)")
    o.add_argument("--vendor", default="jlcpcb")
    o.add_argument("--domain", default="cad", choices=englog.DOMAINS)

    s = lsub.add_parser("add-obs", help="a caliper measurement or assembly observation")
    s.add_argument("--target-line", required=True, type=int)
    s.add_argument("--unit", required=True)
    s.add_argument("--measured", action="append", required=True, help="KEY=VALUE (repeat)")
    s.add_argument("--rework")
    s.add_argument("--evidence", action="append", default=[], help="relative path (repeat)")
    s.add_argument("--domain", default="cad", choices=englog.DOMAINS)

    v = lsub.add_parser("verify", help="check JSON, fields, line references, artifact hashes")
    v.add_argument("--no-hashes", action="store_true", help="skip artifact sha256 checks")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.fn(args))
    except (SpecError, englog.LogError, ValueError, FileNotFoundError) as exc:
        sys.stderr.write(f"cad-tool: error: {exc}\n")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
