import pytest
from ai.worker.build import split_pages
from ai.api.qa import verified, generate


def test_stable_page_and_article_ids():
    pages = ["制度\n第1条 范围", "第2条 甲\n第3条 乙"]
    parts = split_pages(pages, "v1")
    assert parts == split_pages(pages, "v1")
    assert len({c["chunkId"] for c in parts}) == 3
    assert parts[2]["location"] == {"page": 2, "heading": "制度 / 第3条"}
    assert parts[0]["chunkId"] != split_pages(pages, "v2")[0]["chunkId"]


@pytest.mark.parametrize(
    "candidate",
    [
        {"evidence": 2, "answer": "允许"},
        {"evidence": 1, "answer": "不允许"},
        {"evidence": 0, "answer": "允许"},
        {"evidence": True, "answer": "允许"},
    ],
)
def test_reject_unknown_and_unsubstantiated(candidate):
    assert verified(candidate, [{"text": "允许", "evidenceId": "one"}]) == {"error": "INVALID_CITATION"}


def test_no_evidence_never_calls_model(monkeypatch):
    monkeypatch.setenv("DF_MODE", "live")
    assert generate("缺失主题", [], 5) == {}
