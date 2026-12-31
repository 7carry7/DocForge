from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import pytest
from ai.api import qa
from ai.api.phrasing import concepts, focus


@pytest.mark.parametrize(
    "question,terms",
    [
        ("出差漏打卡能补吗", ("出差", "补卡")),
        ("下班签退要刷卡吗", ("离岗", "打卡")),
        ("票据需要二次审核吗", ("复核", "票据")),
        ("不确定岗位级别找谁", ("未知", "咨询", "职级")),
        ("商店可以刷卡吗", ()),
        ("发票要附哪些材料", ()),
        ("职级由谁维护", ()),
        ("再看一下上个月的报销记录", ()),
    ],
)
def test_concepts(question, terms):
    assert concepts(question) == terms


def test_focus_exception_keeps_original_span():
    generic = dict(evidenceId="a", text="常规补卡期限为三天。", context="出差返岗补卡")
    clause = "例外：出差后返岗补卡需要登记。"
    source = dict(evidenceId="b", text="说明。" * 150 + clause)
    result = focus([generic, source], ("出差", "返岗", "补卡"))
    assert [r["evidenceId"] for r in result] == ["b"]
    assert result[0]["text"] == clause and len(source["text"]) > 400


def test_synonym_must_have_grounded_evidence(monkeypatch):
    monkeypatch.setenv("DF_MODE", "live")
    run = SimpleNamespace(
        question="下班需要刷卡吗", deadline=datetime.now(timezone.utc) + timedelta(seconds=60)
    )

    def search(query, date):
        assert "离岗" in query and "打卡" in query
        return [dict(text="上班时打卡。", evidenceId="first")]

    assert qa.simple(run, search, "hybrid", lambda: pytest.fail("unsupported model call")) == {}


def test_preserve_citation_check(monkeypatch):
    monkeypatch.setenv("DF_MODE", "live")
    run = SimpleNamespace(
        question="票据交给谁复查？", deadline=datetime.now(timezone.utc) + timedelta(seconds=60)
    )
    rows = [
        dict(text="票据归档。", evidenceId="unrelated"),
        dict(text="票据由主管复核。", evidenceId="correct"),
    ]

    def reply(prompt, *args, **kwargs):
        assert "票据归档" not in prompt
        return dict(evidence=1, answer="票据由财务复核。")

    monkeypatch.setattr(qa, "complete", reply)
    assert qa.simple(run, lambda *_: rows, "hybrid", lambda: None) == {"error": "INVALID_CITATION"}
