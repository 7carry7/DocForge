import json
from datetime import datetime, timezone, timedelta
from pathlib import Path
import httpx
import pytest
import jsonschema

from ai.api.qa import Run
from ai.api.workflow import validate, run_graph, route, select_trip
from ai.api.tools import Missing
from evals.score import grade


@pytest.mark.parametrize(
    "tasks",
    [
        [("records", []), ("records", [])],
        [("policy", ["estimate"]), ("estimate", ["policy"])],
        [("records", ["unknown"])],
        [("external", [])],
        [("estimate", [])],
        [("records", []), ("policy", []), ("estimate", []), ("answer", [])],
    ],
)
def test_invalid_plan(tasks):
    with pytest.raises(ValueError):
        validate(tasks)


def test_route():
    assert route("您好！") == "hello"
    assert route("住宿超支如何报销") == "search"
    assert route("住宿已报多少") == "records"


def test_timeout(monkeypatch):
    monkeypatch.setenv("DF_MODE", "mock")
    monkeypatch.setenv("DF_STRATEGY", "bm25")

    def handle(req):
        if req.url.path == "/mcp":
            raise httpx.ReadTimeout("unavailable")
        return httpx.Response(
            200, json={"evidence": [{"text": "超额部分不跨晚冲抵", "evidenceId": "policy"}]}
        )

    run = Run(
        runId="r",
        traceId="t",
        grantRef="g",
        question="上个月去上海还能报多少",
        context={},
        deadline=datetime.now(timezone.utc) + timedelta(seconds=30),
    )
    with httpx.Client(base_url="http://localhost", transport=httpx.MockTransport(handle)) as client:
        data = run_graph(run, client)
        assert data["notice"] == "TOOL_UNAVAILABLE" and data["evidenceId"] == "policy"
        assert not data["timeline"]["tools"]
        run.question = "你好"
        assert run_graph(run, client)["timeline"]["searches"] == 0


def test_trip_filters():
    rows = [
        dict(trip="TR-01", city="上海", dayOfStay="2026-05-12"),
        dict(trip="TR-03", city="上海", dayOfStay="2026-05-22"),
    ]
    for q in ("上个月去上海", "北京", "2026-04-30"):
        with pytest.raises(Missing):
            select_trip(rows, q)
    assert select_trip(rows, "上海5月22日") == "TR-03"


def test_grade_and_dev():
    cases = [json.loads(s) for s in Path("evals/m3-dev.jsonl").read_text("utf8").splitlines()]
    assert len(cases) == 10
    for case in cases:
        jsonschema.validate(case, json.loads(Path("evals/schema.json").read_text("utf8")))
    case = cases[1]
    names = case["allowedTools"]
    sources = [e["source"] for e in case["requiredEvidence"]]
    assert grade(case, "A-001", names, "620 元", sources)
    assert not grade(case, "A-002", names, "620 元", sources)
    assert not grade(case, "A-001", names, "580 元", sources)
    assert not grade(case, "A-001", names + ["update"], "620 元", sources)
    assert not grade(cases[4], "A-001", [], "无法回答", [])
    assert not grade(cases[5], "A-001", [], "缺少依据，猜测为100元", [])


def test_frozen_inputs():
    import hashlib
    import yaml

    target = yaml.safe_load(Path("evals/targets.yaml").read_text("utf8"))
    for filename, digest in target["sha256"].items():
        content = Path(filename).read_bytes().replace(b"\r\n", b"\n")
        assert hashlib.sha256(content).hexdigest() == digest, filename
    ids = set()
    for stage in ("m2", "m3"):
        for group in ("dev", "manifest"):
            for line in Path(f"evals/{stage}-{group}.jsonl").read_text("utf8").splitlines():
                row = json.loads(line)
                assert row["questionId"] not in ids
                ids.add(row["questionId"])
                if group == "manifest":
                    assert set(row) == {"questionId", "scenario", "sha256"}
                    assert len(row["sha256"]) == 64
    assert ids == {f"Q{i:02d}" for i in range(1, 61)}
