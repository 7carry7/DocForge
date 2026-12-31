import httpx
import pytest
from ai.api.breakers import Circuit, OpenCircuit
from ai.api.joint import joint, dates
from ai.api import qa, breakers
from ai.api.tools import TravelClient


def test_successful_handshakes_do_not_mask_tool_timeouts(monkeypatch):
    client = object.__new__(TravelClient)
    client.timeline = None
    for method in breakers.mcp:
        monkeypatch.setitem(breakers.mcp, method, Circuit())

    def rpc(method, params, notify):
        if method == "tools/call":
            fail()
        return "ok"

    client._rpc = rpc
    for _ in range(3):
        assert client.rpc("initialize", {}) == "ok"
        with pytest.raises(httpx.ReadTimeout):
            client.rpc("tools/call", {})
    assert client.rpc("initialize", {}) == "ok"
    with pytest.raises(OpenCircuit):
        client.rpc("tools/call", {})


def fail():
    raise httpx.ReadTimeout("offline")


def test_circuit_fences_stale_success_and_allows_one_probe():
    now = [1]
    c = Circuit(lambda: now[0])

    def trip():
        for _ in range(3):
            with pytest.raises(httpx.ReadTimeout):
                c.call(fail)

    def blocked():
        with pytest.raises(OpenCircuit):
            c.call(lambda: None)

    c.call(trip)
    blocked()
    now[0] += 10
    with pytest.raises(httpx.ReadTimeout):
        c.call(fail)
    blocked()
    now[0] += 10
    c.call(blocked)
    assert c.call(lambda: 1) == 1


def test_local_backup(monkeypatch):
    monkeypatch.setenv("MODEL_PROVIDER", "deepseek")
    monkeypatch.setenv("MODEL_FALLBACK", "ollama")
    monkeypatch.setenv("MODEL_API_KEY", "private")
    monkeypatch.setenv("MODEL_BASE_URL", "https://example.invalid")
    monkeypatch.setenv("GENERATION_MODEL", "deepseek-flash")
    monkeypatch.setenv("MODEL_MAX_CALLS", "5")
    monkeypatch.setattr(qa, "_calls", 0)
    monkeypatch.setattr(breakers, "models", {k: Circuit() for k in breakers.models})
    calls = []

    def post(self, url, headers, json):
        calls.append(url)
        if "example.invalid" in url:
            fail()
        assert not headers and json["model"] == "qwen3:4b"
        return httpx.Response(
            200, request=httpx.Request("POST", url), json={"message": {"content": "{}"}}
        )

    monkeypatch.setattr(httpx.Client, "post", post)
    for i in range(4):
        usage = {}
        assert qa.complete("test", 20, usage=usage) == {}
        assert usage["fallbackReason"] == ("OpenCircuit" if i == 3 else "ReadTimeout")
    assert len(calls) == 7
    assert not breakers.models["deepseek", "supervise"].failures


def test_joint_refuses_partial_or_inconsistent_proof():
    assert dates("4月底到5月初") == ["2026-04-30", "2026-05-01"]
    q = "5月P6上海住宿限额"
    mapping = dict(text="P5～P6 为二档", evidenceId="1")
    assert joint(q, lambda *_: [], {}) == {}
    assert joint(q, lambda query, day: [mapping] if "职级" in query else [], {}) == {}
    conflict = dict(text="P6～P8 为三档", evidenceId="2")
    assert joint(q, lambda *_: [mapping, conflict], {}) == {"notice": "CONFLICT"}
    assert joint("2月31日P6住宿限额", lambda *_: [], {}) == {}
