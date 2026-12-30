import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from ai.api.qa import Run
from ai.api.workflow import run_graph
from ai.shared import retrieval


@pytest.mark.parametrize(
    "rank,reason", [(False, "VECTOR_UNAVAILABLE"), (True, "RERANK_UNAVAILABLE")]
)
def test_retrieval_degradation(monkeypatch, rank, reason):
    monkeypatch.setenv("DF_MODE", "mock")
    monkeypatch.setenv("DF_STRATEGY", "rerank" if rank else "hybrid")

    def infer(data, reranking=False):
        if rank == reranking:
            raise TimeoutError()
        yield "vector"

    def handle(req):
        assert json.loads(req.content)["embedding"] == ("vector" if rank else "")
        return httpx.Response(
            200, json={"evidence": [{"evidenceId": "a", "text": "每晚住宿费", "location": {}}]}
        )

    monkeypatch.setattr(retrieval, "infer", infer)
    run = Run(
        runId="run",
        traceId="trace",
        grantRef="private",
        question="住宿费",
        context={},
        deadline=datetime.now(timezone.utc) + timedelta(seconds=5),
    )
    with httpx.Client(base_url="http://test", transport=httpx.MockTransport(handle)) as client:
        answer = run_graph(run, client)
    assert answer["timeline"]["degraded"] == [reason]
    assert answer["evidenceId"] == "a"
    assert "private" not in str(answer["timeline"])
    assert "住宿费" not in str(answer["timeline"])


def test_deadline(monkeypatch):
    monkeypatch.setenv("DF_MODE", "mock")
    run = Run(
        runId="run",
        traceId="trace",
        grantRef="private",
        question="住宿费",
        context={},
        deadline=datetime.now(timezone.utc) - timedelta(seconds=5),
    )
    with pytest.raises(httpx.TimeoutException):
        run_graph(run, None)
