"""End-to-end test of ``cad-mcp``: MCP JSON-RPC over stdio against the real server."""

import json
import os
import selectors
import subprocess
import sys
import time

import pytest

TIMEOUT_S = 120


class Client:
    def __init__(self, env):
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "cad_tool.mcp_server"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
        )
        self.sel = selectors.DefaultSelector()
        self.sel.register(self.proc.stdout, selectors.EVENT_READ)
        self.buf = b""
        self.id = 0

    def _line(self):
        deadline = time.monotonic() + TIMEOUT_S
        while b"\n" not in self.buf:
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError(f"no answer; partial {self.buf[-200:]!r}")
            if self.sel.select(left):
                chunk = os.read(self.proc.stdout.fileno(), 65536)
                if not chunk:
                    raise RuntimeError(f"server exited with {self.proc.poll()}")
                self.buf += chunk
        line, _, self.buf = self.buf.partition(b"\n")
        return json.loads(line)

    def request(self, method, params=None, notify=False):
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        if not notify:
            self.id += 1
            msg["id"] = self.id
        self.proc.stdin.write((json.dumps(msg) + "\n").encode())
        self.proc.stdin.flush()
        if notify:
            return None
        resp = self._line()
        assert resp.get("id") == self.id, resp
        assert "error" not in resp, resp
        return resp["result"]

    def tool(self, name, **args):
        result = self.request("tools/call", {"name": name, "arguments": args})
        assert not result.get("isError"), result
        text = next(b["text"] for b in result["content"] if b["type"] == "text")
        return json.loads(text)

    def close(self):
        self.proc.stdin.close()
        try:
            self.proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            self.proc.kill()


@pytest.fixture
def client(tmp_path):
    c = Client(dict(os.environ, CAD_OUT=str(tmp_path)))
    init = c.request(
        "initialize",
        {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "pytest", "version": "0"},
        },
    )
    assert init["serverInfo"]["name"] == "cad"
    assert init["instructions"]
    c.request("notifications/initialized", notify=True)
    yield c
    c.close()


def test_tools_listed(client):
    names = {t["name"] for t in client.request("tools/list")["tools"]}
    assert names == {"run_script", "measure", "check_spec", "snapshot", "export", "reset"}


def test_session_flow(client, tmp_path):
    r = client.tool(
        "run_script",
        code=(
            "from build123d import *\nwall = 60\n"
            "print('hello')\n"
            "result = Box(80, wall, 10) - Cylinder(4, 12)"
        ),
    )
    assert r["ok"] is True and r["stdout"] == "hello\n"
    expected = 80 * 60 * 10 - 3.141592653589793 * 16 * 10
    assert r["metrics"]["volume_mm3"] == pytest.approx(expected, rel=1e-6)
    assert r["metrics"]["bbox_mm"] == pytest.approx([80, 60, 10])

    # variables persist between calls
    r = client.tool("run_script", code="assert wall == 60\nresult = Box(80, wall, 10)")
    assert r["ok"] is True and r["metrics"]["solids"] == 1
    m = client.tool("measure")
    assert m["ok"] is True and m["metrics"]["volume_mm3"] == pytest.approx(48000)

    rep = client.tool(
        "check_spec", spec={"expected_solids": 1, "bbox_mm": {"target": [80, 60, 10], "tol": 0.01}}
    )
    assert rep["ok"] is True and rep["report"]["ok"] is True
    ids = {c["id"]: c["status"] for c in rep["report"]["checks"]}
    assert ids["mesh.watertight"] == "pass" and ids["spec.bbox_mm"] == "pass"

    bad = client.tool("check_spec", spec={"nope": 1})
    assert bad["ok"] is False and "bad spec" in bad["error"]

    e = client.tool("export", path="part.step")
    assert e["ok"] is True and (tmp_path / "part.step").stat().st_size > 100
    s = client.tool("snapshot", view="iso")
    assert s["ok"] is True and (tmp_path / "snapshot_iso.png").stat().st_size > 1000

    assert client.tool("reset")["ok"] is True
    after = client.tool("measure")
    assert after["ok"] is False and "no shape" in after["error"]


def test_interference_and_hook_through_mcp(client):
    r = client.tool(
        "run_script",
        code=(
            "from build123d import *\n"
            "result = [Box(10, 10, 10), Box(4, 4, 6).moved(Location((0, 0, 7)))]\n"
            "def check(shape):\n"
            "    return [{'id': 'two', 'status': 'pass' if len(shape.solids()) == 2 else 'fail'}]\n"
        ),
    )
    assert r["ok"] is True
    rep = client.tool("check_spec")["report"]
    ids = {c["id"]: c["status"] for c in rep["checks"]}
    assert ids["assembly.interference"] == "fail"
    assert ids["custom.two"] == "pass"
    assert rep["ok"] is False


def test_script_error_is_reported(client):
    r = client.tool("run_script", code="raise ValueError('bad geometry')")
    assert r["ok"] is False and "bad geometry" in r["error"]
