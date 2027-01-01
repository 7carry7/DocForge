from datetime import datetime, timezone, timedelta
from types import SimpleNamespace
import time

import pytest
from ai.api import qa
from ai.api.routing import bridge


def hit(source, text):
    return dict(location={"source": source}, text=text, evidenceId=source)


hits = [hit("book", "白云号在红叶码头登船。"), hit("map", "红叶码头入口在南门。")]
question = "乘白云号该从哪个门进？"


def test_cross_document_signal():
    assert bridge(question, hits) == [h["text"] for h in hits]
    assert not bridge(question, [hits[0], hit("book", hits[1]["text"])])
    assert not bridge(question, hits + [hit("other", "红叶码头")])
    assert not bridge("海岛门票多少钱", hits)
    assert not bridge("白云号红叶码头", hits)


@pytest.mark.parametrize(
    "response",
    [
        {"evidence": 1, "answer": hits[0]["text"]},
        {"evidence": 7, "answer": "假引文"},
    ],
)
def test_no_override_or_validation_bypass(monkeypatch, response):
    monkeypatch.setenv("DF_MODE", "live")
    monkeypatch.setattr(qa, "complete", lambda *a, **kw: response)
    monkeypatch.setattr(qa, "bridge", lambda *a: pytest.fail("unnecessary second route"))
    result, _, _ = ask()
    assert result.get("evidenceId") == "book" or result.get("error") == "INVALID_CITATION"


def ask():
    run = SimpleNamespace(
        question=question, deadline=datetime.now(timezone.utc) + timedelta(seconds=60)
    )
    timeline = dict(
        modelCalls=0,
        searches=0,
        startedNs=time.time_ns(),
        durationsMs={},
        spans=[],
        tokens={},
        degraded=[],
        supplements=0,
    )
    queries = []

    def search(q, *args):
        queries.append(q)
        timeline["searches"] += 1
        return hits

    def count():
        timeline["modelCalls"] += 1

    return qa.simple(run, search, "hybrid", count, timeline), timeline, queries


def test_reuse_and_verify(monkeypatch):
    monkeypatch.setenv("DF_MODE", "live")
    monkeypatch.setenv("MODEL_MAX_INPUT", "2048")
    responses = iter(
        [
            {"evidence": 0, "answer": ""},
            {"mode": "chain", "queries": ["船 码头", "入口"]},
            {},
            {"id": 1, "link": "红叶码头", "next": "红叶码头 入口"},
            {"id": 1},
            {"complete": True},
        ]
    )
    monkeypatch.setattr(qa, "complete", lambda *a, **kw: next(responses))
    result, tl, queries = ask()
    assert result["links"] == ["红叶码头"]
    assert queries == [question, "红叶码头 入口"]
    assert tl["modelCalls"] == 6 and tl["secondaryRoute"]
