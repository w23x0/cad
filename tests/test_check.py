import pytest

from cad_tool.check import SpecError, load_spec, run_check, validate_spec
from cad_tool.geometry import export, load_model


def statuses(report):
    return {c["id"]: c["status"] for c in report["checks"]}


def test_case_with_spec_and_hook_passes(fixtures):
    report = run_check(
        load_model(fixtures / "case_with_holes.py"), load_spec(fixtures / "case_spec.json")
    )
    s = statuses(report)
    assert report["ok"] is True
    assert s["topology.valid"] == s["topology.degenerate"] == "pass"
    assert s["mesh.watertight"] == s["mesh.degenerate_faces"] == "pass"
    assert s["spec.bbox_mm"] == s["spec.expected_solids"] == "pass"
    assert s["spec.min_wall_mm"] == "pass"
    assert s["custom.hole_pitch"] == "pass"
    # single solid: interference is reported as not run, never as pass
    assert s["assembly.interference"] == "not_run"
    wall = next(c for c in report["checks"] if c["id"] == "spec.min_wall_mm")
    assert wall["actual"] == pytest.approx(2.0, abs=0.01)
    assert "sampled approximation" in wall["message"]
    assert report["metrics"]["solids"] == 1


def test_clearance_fit_has_zero_interference(fixtures):
    report = run_check(load_model(fixtures / "fit_pair.py"), {"expected_solids": 2})
    s = statuses(report)
    assert report["ok"] is True
    assert s["assembly.interference"] == "pass"
    assert report["interference"] and report["interference"][0]["volume_mm3"] < 1e-6


def test_overlapping_assembly_fails(fixtures):
    report = run_check(load_model(fixtures / "overlap_pair.py"))
    item = next(c for c in report["checks"] if c["id"] == "assembly.interference")
    assert report["ok"] is False
    assert item["status"] == "fail"
    assert item["actual"] == pytest.approx(16.0, rel=1e-6)  # 4 x 4 x 1 mm overlap


def test_overlap_can_be_allowed_explicitly(fixtures):
    report = run_check(load_model(fixtures / "overlap_pair.py"), {"allow_interference_mm3": 20})
    assert statuses(report)["assembly.interference"] == "pass"


def test_zero_thickness_sheet_is_caught(fixtures):
    report = run_check(load_model(fixtures / "sheet_leg.py"))
    s = statuses(report)
    assert report["ok"] is False
    assert s["topology.degenerate"] == "fail"
    assert s["mesh.watertight"] == "fail"
    degenerate = next(c for c in report["checks"] if c["id"] == "topology.degenerate")
    assert degenerate["actual"]["free_faces"] == 1


def test_thin_fin_fails_min_wall(fixtures):
    spec = {"min_wall_mm": 1.2, "bbox_mm": {"max": [250, 250, 250]}}
    report = run_check(load_model(fixtures / "thin_fin.py"), spec)
    wall = next(c for c in report["checks"] if c["id"] == "spec.min_wall_mm")
    assert wall["status"] == "fail"
    assert wall["actual"] == pytest.approx(0.6, abs=0.01)
    assert statuses(report)["spec.bbox_mm"] == "pass"


def test_min_wall_warn_severity(fixtures):
    spec = {"min_wall_mm": {"value": 1.2, "severity": "warn"}}
    report = run_check(load_model(fixtures / "thin_fin.py"), spec)
    assert statuses(report)["spec.min_wall_mm"] == "warn"
    assert report["ok"] is True


def test_bbox_target_and_bounds_fail(fixtures):
    spec = {"bbox_mm": {"target": [40, 30, None], "tol": 0.01, "max": [None, None, 10]}}
    report = run_check(load_model(fixtures / "case_with_holes.py"), spec)
    bbox = next(c for c in report["checks"] if c["id"] == "spec.bbox_mm")
    assert bbox["status"] == "fail"
    assert "Z=12.0000 > max 10" in bbox["message"]
    assert "X=" not in bbox["message"]


def test_expected_solids_mismatch(fixtures):
    report = run_check(load_model(fixtures / "fit_pair.py"), {"expected_solids": 1})
    assert statuses(report)["spec.expected_solids"] == "fail"


def test_stl_input_marks_brep_checks_not_run(fixtures, tmp_path):
    stl = tmp_path / "case.stl"
    export(load_model(fixtures / "case_with_holes.py").shape, stl)
    report = run_check(load_model(stl), {"expected_solids": 1, "bbox_mm": {"target": [40, 30, 12]}})
    s = statuses(report)
    for cid in (
        "topology.valid",
        "topology.solids",
        "topology.degenerate",
        "assembly.interference",
    ):
        assert s[cid] == "not_run"
    assert s["mesh.watertight"] == s["spec.bbox_mm"] == s["spec.expected_solids"] == "pass"


def test_step_input_runs_brep_checks(fixtures, tmp_path):
    step = tmp_path / "pair.step"
    export(load_model(fixtures / "overlap_pair.py").shape, step)
    report = run_check(load_model(step))
    assert statuses(report)["assembly.interference"] == "fail"


def test_custom_hook_errors_are_reported(tmp_path):
    script = tmp_path / "m.py"
    script.write_text(
        "from build123d import Box\nresult = Box(10, 10, 10)\n"
        "def check(shape):\n    raise RuntimeError('boom')\n"
    )
    report = run_check(load_model(script))
    hook = next(c for c in report["checks"] if c["id"] == "custom.hook")
    assert hook["status"] == "fail" and "boom" in hook["message"]
    assert report["ok"] is False


def test_custom_hook_malformed_item(tmp_path):
    script = tmp_path / "m.py"
    script.write_text(
        "from build123d import Box\nresult = Box(10, 10, 10)\n"
        "def check(shape):\n    return [{'id': 'x', 'status': 'ok'}]\n"
    )
    report = run_check(load_model(script))
    assert statuses(report)["custom.0"] == "fail"


@pytest.mark.parametrize(
    "spec",
    [
        {"volume_mm3": 1},
        {"expected_solids": 0},
        {"bbox_mm": {"target": [1, 2]}},
        {"bbox_mm": {"tol": 0.1}},
        {"min_wall_mm": {"value": 1, "severity": "error"}},
        {"min_wall_mm": "thick"},
        {"allow_interference_mm3": -1},
    ],
)
def test_bad_specs_raise(spec):
    with pytest.raises(SpecError):
        validate_spec(spec)
