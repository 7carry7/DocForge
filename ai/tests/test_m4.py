import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from ai.api.qa import Run
from ai.api.workflow import run_graph
from ai.shared import retrieval


@pytest.mark.parametrize(
    "label,accepted", [([1], True), ([2], False), ([True], False), ([1, 2], False)]
)
def test_provider_citation(monkeypatch, label, accepted):
    from ai.api import qa

    monkeypatch.setattr(qa, "_calls", 0)
    monkeypatch.setenv("MODEL_PROVIDER", "deepseek")
    monkeypatch.setenv("MODEL_MAX_CALLS", "1")
    monkeypatch.setenv("MODEL_BASE_URL", "http://test")
    monkeypatch.setenv("GENERATION_MODEL", "test")
    client = httpx.Client

    def reply(request):
        content = json.dumps({"evidence": label, "answer": "source"})
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    monkeypatch.setattr(
        httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(reply), **kw)
    )
    result = qa.complete("test", 3)
    item = {"evidenceId": "one", "text": "source"}
    assert (qa.verified(result, [item]).get("evidenceId") == "one") == accepted
    assert qa.verified(result, [dict(item, text="other")]) == {"error": "INVALID_CITATION"}


@pytest.mark.parametrize("provider", ["default", "ollama", "deepseek"])
def test_generation_protocol(monkeypatch, provider):
    from ai.api import qa

    monkeypatch.setattr(qa, "_calls", 0)
    for key, value in dict(
        MODEL_PROVIDER=provider,
        MODEL_MAX_CALLS="1",
        MODEL_API_KEY="test-key",
        GENERATION_MODEL="test",
        MODEL_BASE_URL="http://test",
    ).items():
        monkeypatch.setenv(key, value)

    def respond(request):
        body = json.loads(request.content)
        message = {"content": '{"plan":"records"}'}
        if provider == "ollama":
            assert request.url.path == "/api/chat" and "authorization" not in request.headers
            assert body["think"] is False and body["stream"] is False
            return httpx.Response(
                200, json=dict(message=message, prompt_eval_count=7, eval_count=3)
            )
        assert request.url.path == "/chat/completions"
        assert request.headers["authorization"] == "Bearer test-key"
        if provider == "deepseek":
            assert "task" not in body and body["thinking"]["type"] == "disabled"
        else:
            assert body["task"] == "supervise"
        return httpx.Response(
            200,
            json=dict(
                choices=[dict(message=message)], usage=dict(prompt_tokens=7, completion_tokens=3)
            ),
        )

    client = httpx.Client
    monkeypatch.setattr(
        httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(respond), **kw)
    )
    usage = {}
    assert qa.complete("test", 3, "supervise", usage) == {"plan": "records"}
    assert usage == dict(prompt_tokens=7, completion_tokens=3)
    with pytest.raises(qa.HTTPException):
        qa.complete("blocked", 3)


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
