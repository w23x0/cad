"""End-to-end tests of the installed ``cad-tool`` entry point."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

EXE = shutil.which("cad-tool", path=str(Path(sys.executable).parent))


def run(*args, cwd=None):
    cmd = [EXE, *args] if EXE else [sys.executable, "-m", "cad_tool.cli", *args]
    return subprocess.run(cmd, capture_output=True, text=True, cwd=cwd, timeout=300)


def test_entry_point_installed():
    assert EXE, "cad-tool console script not installed next to the interpreter"


def test_measure(fixtures):
    r = run("measure", str(fixtures / "overlap_pair.py"))
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["metrics"]["solids"] == 2
    assert out["interference_mm3"] == pytest.approx(16.0, rel=1e-6)


def test_check_exit_codes_and_report(fixtures, tmp_path):
    ok = run(
        "check",
        str(fixtures / "case_with_holes.py"),
        "--spec",
        str(fixtures / "case_spec.json"),
        "--report",
        str(tmp_path / "r.json"),
    )
    assert ok.returncode == 0, ok.stderr
    assert json.loads((tmp_path / "r.json").read_text())["ok"] is True
    bad = run("check", str(fixtures / "overlap_pair.py"))
    assert bad.returncode == 1
    assert json.loads(bad.stdout)["summary"]["fail"] == 1


def test_check_bad_spec_is_usage_error(fixtures, tmp_path):
    spec = tmp_path / "spec.json"
    spec.write_text('{"volume_mm3": 1}')
    r = run("check", str(fixtures / "case_with_holes.py"), "--spec", str(spec))
    assert r.returncode == 2 and "unknown spec keys" in r.stderr


def test_export_bundle_and_single_file(fixtures, tmp_path):
    r = run("export", str(fixtures / "fit_pair.py"), str(tmp_path / "out"))
    assert r.returncode == 0, r.stderr
    for name in ("model.step", "model.stl", "sheet.svg", "sheet.png"):
        assert (tmp_path / "out" / name).stat().st_size > 100
    r = run("export", str(fixtures / "fit_pair.py"), "--file", str(tmp_path / "x.brep"))
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "x.brep").is_file()


def test_snapshot(fixtures, tmp_path):
    r = run(
        "snapshot", str(fixtures / "case_with_holes.py"), str(tmp_path / "s.png"), "--view", "top"
    )
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "s.png").read_bytes()[:4] == b"\x89PNG"


def test_log_commands(tmp_path):
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "case.step").write_text("STEP")
    steps = [
        [
            "add-decision",
            "--fact",
            "M2.5 安装柱内孔取 2.2mm",
            "--basis",
            "calculation",
            "--artifact",
            "out/case.step",
            "--source-ref",
            '{"tool": "claude-code", "turns": "3-4"}',
        ],
        [
            "add-order",
            "--process",
            "3dp_fdm",
            "--decision-line",
            "1",
            "--order-ref",
            "JLC-1",
            "--unit",
            "case-v1-#1",
            "--param",
            "material=PETG",
            "--param",
            "layer_mm=0.2",
        ],
        [
            "add-obs",
            "--target-line",
            "2",
            "--unit",
            "case-v1-#1",
            "--measured",
            "inner_width_mm=54.15",
            "--measured",
            "pcb_fits=true",
            "--rework",
            "锉平卡扣 0.2mm",
            "--evidence",
            "photos/a.jpg",
        ],
    ]
    for n, step in enumerate(steps, start=1):
        r = run("log", *step, cwd=tmp_path)
        assert r.returncode == 0, r.stderr
        assert json.loads(r.stdout)["line"] == n
    lines = [json.loads(x) for x in (tmp_path / "engineering-log.jsonl").read_text().splitlines()]
    assert lines[1]["params"] == {"material": "PETG", "layer_mm": 0.2}
    assert lines[2]["measured"] == {"inner_width_mm": 54.15, "pcb_fits": True}
    assert lines[0]["commit"] == "working-tree"  # tmp dir is not a git repo
    r = run("log", "verify", cwd=tmp_path)
    assert r.returncode == 0 and json.loads(r.stdout)["ok"] is True

    bad = run(
        "log", "add-obs", "--target-line", "9", "--unit", "x", "--measured", "a=1", cwd=tmp_path
    )
    assert bad.returncode == 2 and "not an earlier line" in bad.stderr

    (tmp_path / "out" / "case.step").write_text("changed")
    r = run("log", "verify", cwd=tmp_path)
    assert r.returncode == 1
    assert "sha256 differs" in r.stdout
    assert run("log", "verify", "--no-hashes", cwd=tmp_path).returncode == 0
