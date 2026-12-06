"""Append-only engineering state log (``engineering-log.jsonl``).

One UTF-8 JSON object per line, addressed by 1-based line number, shared with
the sibling repo ``w23x0/partspec`` (same line format, no shared code). Only
objective facts and pointers: ``decision`` -> ``order`` -> ``observation``.

Line format written by this module: compact JSON (``separators=(",", ":")``,
``ensure_ascii=False``), keys in the order ``ts, domain, kind`` followed by the
kind's fields in the order of HANDOVER.md §3.2, optional fields omitted when
absent, ``ts`` as UTC ``YYYY-MM-DDTHH:MM:SSZ``, one ``\\n`` per line.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DEFAULT_NAME = "engineering-log.jsonl"
DOMAINS = ("cad", "pcb")
KINDS = ("decision", "order", "observation")
BASIS = (
    "spec",
    "datasheet_quote",
    "calculation",
    "simulation",
    "measurement",
    "model_claim_only",
)
ORIGINS = ("human_proposed", "agent_proposed_human_approved")
PROCESSES = ("3dp_fdm", "3dp_sla", "3dp_sls", "cnc", "pcb_smt", "pcb_bare")
FIELDS = {
    "decision": ("commit", "artifacts", "fact", "basis", "origin", "source_ref"),
    "order": ("vendor", "process", "decision_line", "order_ref", "units", "params"),
    "observation": ("target_line", "unit", "measured", "rework", "evidence"),
}
REQUIRED = {
    "decision": ("commit", "artifacts", "fact", "basis"),
    "order": ("vendor", "process", "decision_line", "order_ref", "units", "params"),
    "observation": ("target_line", "unit", "measured"),
}
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


class LogError(ValueError):
    """An event would make the log invalid; nothing was written."""


def now_ts() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path: str | os.PathLike[str]) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def serialize(event: dict[str, Any]) -> str:
    kind = event.get("kind")
    order = ["ts", "domain", "kind", *FIELDS.get(kind, ())] if isinstance(kind, str) else []
    ordered = {k: event[k] for k in order if k in event}
    ordered.update({k: v for k, v in event.items() if k not in ordered})
    return json.dumps(ordered, ensure_ascii=False, separators=(",", ":"))


# --------------------------------------------------------------- validation


def _str(ev: dict[str, Any], key: str, errs: list[str]) -> None:
    if key in ev and (not isinstance(ev[key], str) or not ev[key].strip()):
        errs.append(f"{key}: expected a non-empty string")


def _line_ref(ev: dict[str, Any], key: str, lineno: int, errs: list[str]) -> int | None:
    ref = ev.get(key)
    if isinstance(ref, bool) or not isinstance(ref, int):
        errs.append(f"{key}: expected an integer line number, got {ref!r}")
        return None
    if not 1 <= ref < lineno:
        errs.append(f"{key}: {ref} is not an earlier line (valid: 1..{lineno - 1})")
        return None
    return ref


def validate_event(
    ev: Any,
    lineno: int,
    events: dict[int, dict[str, Any] | None],
    base_dir: Path | None = None,
) -> list[str]:
    """Errors for the event on ``lineno``; ``events`` maps earlier lines to parsed
    events (None for unparseable lines). ``base_dir`` enables artifact hash checks."""
    if not isinstance(ev, dict):
        return ["line is not a JSON object"]
    errs: list[str] = []
    ts = ev.get("ts")
    try:
        if not isinstance(ts, str) or datetime.fromisoformat(ts).tzinfo is None:
            raise ValueError
    except ValueError:
        errs.append(f"ts: expected an ISO-8601 time with timezone, got {ts!r}")
    if ev.get("domain") not in DOMAINS:
        errs.append(f"domain: expected one of {list(DOMAINS)}, got {ev.get('domain')!r}")
    kind = ev.get("kind")
    if kind not in KINDS:
        errs.append(f"kind: expected one of {list(KINDS)}, got {kind!r}")
        return errs
    missing = [k for k in REQUIRED[kind] if k not in ev]
    if missing:
        errs.append(f"missing required field(s) {missing} for kind {kind!r}")

    if kind == "decision":
        _str(ev, "commit", errs)
        _str(ev, "fact", errs)
        if "basis" in ev and ev["basis"] not in BASIS:
            errs.append(f"basis: expected one of {list(BASIS)}, got {ev['basis']!r}")
        if "origin" in ev and ev["origin"] not in ORIGINS:
            errs.append(f"origin: expected one of {list(ORIGINS)}, got {ev['origin']!r}")
        if "source_ref" in ev and not isinstance(ev["source_ref"], (dict, str)):
            errs.append("source_ref: expected an object (or a citation string)")
        arts = ev.get("artifacts", [])
        if not isinstance(arts, list):
            errs.append("artifacts: expected a list")
            arts = []
        for n, art in enumerate(arts):
            path, digest = (art.get("path"), art.get("sha256")) if isinstance(art, dict) else (0, 0)
            if not isinstance(path, str) or not path or os.path.isabs(path):
                errs.append(f"artifacts[{n}].path: expected a relative path, got {path!r}")
                continue
            if not isinstance(digest, str) or not _SHA256.match(digest):
                errs.append(f"artifacts[{n}].sha256: expected 64 lowercase hex chars")
                continue
            if base_dir is not None:
                target = base_dir / path
                if not target.is_file():
                    errs.append(f"artifacts[{n}]: {path} is missing")
                elif sha256_file(target) != digest:
                    errs.append(f"artifacts[{n}]: {path} sha256 differs from the logged value")

    elif kind == "order":
        _str(ev, "vendor", errs)
        _str(ev, "order_ref", errs)
        if "process" in ev and ev["process"] not in PROCESSES:
            errs.append(f"process: expected one of {list(PROCESSES)}, got {ev['process']!r}")
        units = ev.get("units")
        if "units" in ev and (
            not isinstance(units, list)
            or not units
            or not all(isinstance(u, str) and u.strip() for u in units)
            or len(set(units)) != len(units)
        ):
            errs.append("units: expected a non-empty list of unique non-empty strings")
        if "params" in ev and not isinstance(ev["params"], dict):
            errs.append("params: expected an object")
        if "decision_line" in ev:
            ref = _line_ref(ev, "decision_line", lineno, errs)
            if ref is not None:
                target = events.get(ref)
                if target is None:
                    errs.append(f"decision_line: line {ref} is not a valid event")
                elif target.get("kind") != "decision":
                    errs.append(f"decision_line: line {ref} is a {target.get('kind')!r} event")

    else:  # observation
        _str(ev, "unit", errs)
        if "measured" in ev and (not isinstance(ev["measured"], dict) or not ev["measured"]):
            errs.append("measured: expected a non-empty object")
        if "rework" in ev:
            _str(ev, "rework", errs)
        ev_list = ev.get("evidence")
        if "evidence" in ev and (
            not isinstance(ev_list, list) or not all(isinstance(e, str) and e for e in ev_list)
        ):
            errs.append("evidence: expected a list of paths")
        if "target_line" in ev:
            ref = _line_ref(ev, "target_line", lineno, errs)
            if ref is not None:
                target = events.get(ref)
                if target is None:
                    errs.append(f"target_line: line {ref} is not a valid event")
                elif target.get("kind") not in ("order", "decision"):
                    errs.append(f"target_line: line {ref} is a {target.get('kind')!r} event")
                elif (
                    target.get("kind") == "order"
                    and isinstance(target.get("units"), list)
                    and ev.get("unit") not in target["units"]
                ):
                    errs.append(
                        f"unit: {ev.get('unit')!r} is not one of line {ref}'s units "
                        f"{target['units']}"
                    )
    return errs


def _scan(text: str, base_dir: Path | None) -> tuple[list[dict[str, Any]], dict[int, Any]]:
    issues: list[dict[str, Any]] = []
    events: dict[int, dict[str, Any] | None] = {}
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    elif text:
        issues.append({"line": len(lines), "message": "file does not end with a newline"})
    for lineno, raw in enumerate(lines, start=1):
        if not raw.strip():
            issues.append({"line": lineno, "message": "blank line (breaks line addressing)"})
            events[lineno] = None
            continue
        try:
            ev = json.loads(raw)
        except json.JSONDecodeError as exc:
            issues.append({"line": lineno, "message": f"invalid JSON: {exc.msg}"})
            events[lineno] = None
            continue
        errs = validate_event(ev, lineno, events, base_dir)
        issues += [{"line": lineno, "message": e} for e in errs]
        # a line with errors still counts as an event of its kind for later refs,
        # unless it is not an object at all
        events[lineno] = ev if isinstance(ev, dict) else None
    return issues, events


def verify(path: str | os.PathLike[str], check_hashes: bool = True) -> dict[str, Any]:
    p = Path(path)
    data = p.read_bytes()
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        return {
            "file": str(p),
            "sha256": hashlib.sha256(data).hexdigest(),
            "lines": None,
            "artifact_hashes": "not_run",
            "errors": [{"line": None, "message": f"not UTF-8: {exc}"}],
            "ok": False,
        }
    issues, events = _scan(text, p.parent if check_hashes else None)
    return {
        "file": str(p),
        "sha256": hashlib.sha256(data).hexdigest(),
        "lines": len(events),
        "artifact_hashes": "checked" if check_hashes else "not_run",
        "errors": issues,
        "ok": not issues,
    }


# ------------------------------------------------------------------- append


def append(path: str | os.PathLike[str], event: dict[str, Any]) -> int:
    """Validate ``event`` against the existing log and append it; return its line number.

    Raises LogError (and writes nothing) if the new event itself is invalid.
    Problems on earlier lines do not block appending; ``verify`` reports them.
    """
    p = Path(path)
    text = p.read_text(encoding="utf-8") if p.exists() else ""
    _, events = _scan(text, None)
    lineno = len(events) + 1
    errs = validate_event(event, lineno, events, p.parent)
    if errs:
        raise LogError("; ".join(errs))
    line = serialize(event) + "\n"
    with open(p, "a", encoding="utf-8", newline="\n") as fh:
        if text and not text.endswith("\n"):
            fh.write("\n")
        fh.write(line)
    return lineno


def git_commit(log_path: str | os.PathLike[str]) -> str:
    """HEAD hash if the log's git tree is clean (ignoring the log itself), else "working-tree"."""
    p = Path(log_path).resolve()
    cwd = p.parent
    try:
        head = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=cwd, capture_output=True, text=True, check=True
        ).stdout.strip()
        top = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=cwd,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        status = subprocess.run(
            ["git", "status", "--porcelain"], cwd=cwd, capture_output=True, text=True, check=True
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        return "working-tree"
    own = os.path.relpath(p, Path(top).resolve()).replace(os.sep, "/")
    dirty = [ln for ln in status.splitlines() if ln[3:].strip().strip('"') != own]
    return "working-tree" if dirty else head


def artifact_entry(
    path: str | os.PathLike[str], log_path: str | os.PathLike[str]
) -> dict[str, str]:
    """``{"path": <relative to the log's directory>, "sha256": ...}`` for a file."""
    target = Path(path).resolve()
    if not target.is_file():
        raise LogError(f"artifact not found: {path}")
    base = Path(log_path).resolve().parent
    rel = os.path.relpath(target, base).replace(os.sep, "/")
    return {"path": rel, "sha256": sha256_file(target)}


def base_event(kind: str, domain: str = "cad", ts: str | None = None) -> dict[str, Any]:
    return {"ts": ts or now_ts(), "domain": domain, "kind": kind}
