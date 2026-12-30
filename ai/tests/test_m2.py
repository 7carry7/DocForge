from pathlib import Path
import pymupdf
import pytest
from ai.worker import scan, quality
from ai.worker.office import extract_office
from ai.shared import retrieval


def test_real_scan_and_page_retry(tmp_path, monkeypatch):
    calls = []
    real = scan.recognize

    def recognize(page):
        calls.append(page.number)
        return [] if calls == [0, 1] else real(page)

    monkeypatch.setattr(scan, "recognize", recognize)
    with pymupdf.open(next(Path("fixtures/generated").glob("D06-*"))) as pdf:
        assert scan.read_pages(pdf, "v", False, tmp_path)[2] == [1, 2]
        assert scan.read_pages(pdf, "v", True, tmp_path)[2] == [2]
        pages, boxes, failed = scan.read_pages(pdf, "v", True, tmp_path)
        assert not failed and "住宿发票和入住明细" in pages[1] and boxes[2][1]["polygon"]
        assert calls == [0, 1, 1]
    with pymupdf.open(next(Path("fixtures/generated").glob("D01-*"))) as pdf:
        pages, boxes, failed = scan.read_pages(pdf, "v2", True, tmp_path)
        assert not failed and not boxes and calls == [0, 1, 1] and not quality.repair(pages)


def test_table_repair(monkeypatch):
    monkeypatch.delenv("DF_PROCESS_MODEL", raising=False)
    with pytest.raises(quality.Review):
        quality.repair(["100\n200"])
    plan = quality.repair(["城市 市内交通（元/天）\n上海 80", "杭州 60\n南京 55"])
    assert plan[2]["headerPage"] == 1 and plan[2]["repairs"] == 1


def test_exception_context():
    p = next(Path("fixtures/generated").glob("D08-*"))
    chunks = extract_office(p.read_bytes(), p.name, "v")
    quality.parents(chunks, "v")
    text = chunks[8]["location"]["parentText"]
    assert "常规补卡" in text and "返岗后 5 天" in text


def test_out_of_range(monkeypatch):
    import httpx
    import json

    monkeypatch.setenv("DF_PROCESS_MODEL", "http://127.0.0.1:18181/v1")

    def respond(url, **kwargs):
        value = {"strategy": "rows", "overlap": 999}
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"choices": [{"message": {"content": json.dumps(value)}}]},
        )

    monkeypatch.setattr(httpx, "post", respond)
    result, reason = quality.propose("split", "data", {"strategy": "rows", "overlap": 0})
    assert result["overlap"] == 0 and reason == "invalid_parameters"


def test_fallback(monkeypatch):
    def fail(*args):
        raise RuntimeError()

    monkeypatch.setattr(retrieval, "infer", fail)
    assert not retrieval.vector("query", "hybrid")
    items = [{"text": str(i)} for i in range(14)]
    assert retrieval.select("query", items, "rerank") == items[:5]
