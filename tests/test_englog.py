import json

import pytest

from cad_tool import englog


def decision(**over):
    ev = {
        "ts": "2026-12-06T10:00:00Z",
        "domain": "cad",
        "kind": "decision",
        "commit": "working-tree",
        "artifacts": [],
        "fact": "壁厚取 1.6mm",
        "basis": "spec",
    }
    ev.update(over)
    return ev


def order(**over):
    ev = {
        "ts": "2026-12-06T11:00:00Z",
        "domain": "cad",
        "kind": "order",
        "vendor": "jlcpcb",
        "process": "3dp_sla",
        "decision_line": 1,
        "order_ref": "SLA-1",
        "units": ["case-v1-#1"],
        "params": {"material": "9600 resin"},
    }
    ev.update(over)
    return ev


def obs(**over):
    ev = {
        "ts": "2026-12-07T09:00:00+08:00",
        "domain": "cad",
        "kind": "observation",
        "target_line": 2,
        "unit": "case-v1-#1",
        "measured": {"inner_width_mm": 54.15, "pcb_fits": True},
    }
    ev.update(over)
    return ev


def test_append_chain_and_verify(tmp_path):
    log = tmp_path / "engineering-log.jsonl"
    art = tmp_path / "case.step"
    art.write_text("STEP")
    d = decision(artifacts=[englog.artifact_entry(art, log)], origin="human_proposed")
    assert englog.append(log, d) == 1
    assert englog.append(log, order()) == 2
    assert englog.append(log, obs(rework="锉平卡扣 0.2mm", evidence=["photos/1.jpg"])) == 3
    report = englog.verify(log)
    assert report["ok"] is True and report["lines"] == 3
    assert report["artifact_hashes"] == "checked"
    first = log.read_text(encoding="utf-8").splitlines()[0]
    # compact, key-ordered, UTF-8 (not \\u-escaped)
    assert first.startswith('{"ts":"2026-12-06T10:00:00Z","domain":"cad","kind":"decision",')
    assert '"artifacts":[{"path":"case.step","sha256":"' in first
    assert "壁厚" in first


def test_serialize_key_order():
    line = englog.serialize(
        {
            "basis": "spec",
            "fact": "x",
            "kind": "decision",
            "ts": "t",
            "domain": "pcb",
            "commit": "c",
            "artifacts": [],
        }
    )
    assert list(json.loads(line)) == [
        "ts",
        "domain",
        "kind",
        "commit",
        "artifacts",
        "fact",
        "basis",
    ]


@pytest.mark.parametrize(
    "bad, needle",
    [
        (order(decision_line=5), "not an earlier line"),
        (order(decision_line=0), "not an earlier line"),
        (order(decision_line=True), "integer line number"),
        (order(process="laser"), "process"),
        (order(units=[]), "units"),
        (obs(target_line=1, unit="x", kind="observation"), None),  # decision target is fine
        (obs(unit="case-v9"), "not one of line 2's units"),
        (decision(basis="vibes"), "basis"),
        (decision(ts="2026-12-06T10:00:00"), "timezone"),
        (decision(kind="lesson"), "kind"),
        (decision(domain="web"), "domain"),
        (decision(artifacts=[{"path": "/abs/x", "sha256": "0" * 64}]), "relative path"),
        (decision(artifacts=[{"path": "x", "sha256": "abc"}]), "64 lowercase hex"),
    ],
)
def test_append_rejects_invalid(tmp_path, bad, needle):
    log = tmp_path / "engineering-log.jsonl"
    englog.append(log, decision())
    englog.append(log, order())
    before = log.read_bytes()
    if needle is None:
        englog.append(log, bad)
        return
    with pytest.raises(englog.LogError, match=needle):
        englog.append(log, bad)
    assert log.read_bytes() == before  # nothing written


def test_order_must_point_at_decision(tmp_path):
    log = tmp_path / "engineering-log.jsonl"
    englog.append(log, decision())
    englog.append(log, order())
    with pytest.raises(englog.LogError, match="is a 'order' event"):
        englog.append(log, order(decision_line=2))


def test_verify_reports_corrupt_lines_and_hash_drift(tmp_path):
    log = tmp_path / "engineering-log.jsonl"
    art = tmp_path / "case.step"
    art.write_text("v1")
    englog.append(log, decision(artifacts=[englog.artifact_entry(art, log)]))
    with open(log, "a", encoding="utf-8") as fh:
        fh.write("{not json\n")
        fh.write("\n")
        fh.write(json.dumps(order(decision_line=2)) + "\n")
    art.write_text("v2")
    report = englog.verify(log)
    msgs = {(e["line"], e["message"].split(":")[0]) for e in report["errors"]}
    assert report["ok"] is False
    assert (1, "artifacts[0]") in msgs  # hash drift
    assert (2, "invalid JSON") in msgs
    assert (3, "blank line (breaks line addressing)") in msgs
    assert (4, "decision_line") in msgs  # points at the corrupt line
    nohash = englog.verify(log, check_hashes=False)
    assert nohash["artifact_hashes"] == "not_run"
    assert all(e["line"] != 1 for e in nohash["errors"])


def test_verify_missing_final_newline(tmp_path):
    log = tmp_path / "engineering-log.jsonl"
    log.write_text(englog.serialize(decision()), encoding="utf-8")
    report = englog.verify(log)
    assert any("newline" in e["message"] for e in report["errors"])
    # append still produces well-formed lines
    englog.append(log, order())
    assert englog.verify(log)["ok"] is True


def test_accepts_pcb_lines_from_partspec(tmp_path):
    log = tmp_path / "engineering-log.jsonl"
    log.write_text(
        englog.serialize(decision(domain="pcb", source_ref="LDO datasheet p.3"))
        + "\n"
        + englog.serialize(order(domain="pcb", process="pcb_smt", units=["revA-#1"]))
        + "\n",
        encoding="utf-8",
    )
    assert englog.verify(log)["ok"] is True


def test_git_commit_outside_repo(tmp_path):
    assert englog.git_commit(tmp_path / "engineering-log.jsonl") == "working-tree"
