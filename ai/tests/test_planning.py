import pytest
from ai.api.planning import review
from ai.api.multihop import solve

q = "哪家公司负责北线运营，其客服电话是多少？"
three = {"mode": "chain", "queries": ["北线 运营方", "运营方 客服", "客服 电话"]}
two = {"mode": "chain", "queries": ["北线 运营方", "运营方 客服电话"]}
short = dict(ids=[1, 2], links=["星辰公司"], queries=two["queries"])
long = dict(ids=[1, 2, 3], links=["星辰公司", "星云中心"], queries=three["queries"])
pool = [
    dict(text=text, location=dict(source=str(i)), evidenceId=str(i))
    for i, text in enumerate(
        ["北线由星辰公司运营。", "星辰公司客服电话由星云中心提供。", "星云中心电话为123。"]
    )
]


@pytest.mark.parametrize(
    "plan", [{"mode": "single"}, {"mode": "parallel", "queries": ["a", "b", "c"]}]
)
def test_skip(plan):
    assert review(plan, q, None, {}, None) == plan


@pytest.mark.parametrize(
    "bad",
    [
        {},
        dict(short, ids=[0, 1]),
        dict(short, ids=[True, 2]),
        dict(short, ids=[1, 1]),
        dict(short, ids=[2, 3], links=["星云中心"]),
        dict(short, links=["星云中心"]),
        dict(short, links=[]),
        dict(short, queries=["a", "a"]),
        dict(short, queries=[None, "b"]),
    ],
)
def test_reject_unbound_and_invalid_paths(bad):
    assert review(two, q, lambda *_: bad, {}, lambda _: pool) == two
    assert review({"mode": "chain"}, q, lambda *_: bad, {}, lambda _: pool) == {}


def test_same_source():
    hits = [dict(h, location=dict(source="same")) for h in pool]
    assert review({"mode": "chain"}, q, lambda *_: short, {}, lambda _: hits) == {}


@pytest.mark.parametrize(
    "draft,path,expected,action",
    [
        (two, short, two, "confirmed"),
        (two, long, three, "extended"),
        (dict(mode="chain", queries=list("abcd")), long, three, "repaired"),
        (three, short, three, None),
    ],
)
def test_review(draft, path, expected, action):
    trace = {}
    assert review(draft, q, lambda *_: path, trace, lambda _: pool) == expected
    assert trace.get("planReview") == action


def test_incomplete_answer_is_still_rejected(monkeypatch):
    monkeypatch.setenv("MODEL_MAX_INPUT", "2048")
    replies = iter(
        [
            three,
            dict(id=1, link="星辰公司", next="星辰公司 客服电话"),
            dict(id=1, finish=True),
            dict(complete=False),
        ]
    )
    searches = []

    def search(query):
        searches.append(query)
        return pool

    trace = {}
    assert solve(q, search, lambda _: next(replies), trace) == {}
    assert trace["planReview"] == "shortened"
    assert searches == ["北线 运营方", "星辰公司 客服电话"]
    assert list(replies) == []


@pytest.mark.parametrize("draft", [two, dict(mode="chain", queries=list("abcd"))])
def test_real_three_step_execution_reuses_first_search(draft):
    replies = iter(
        [
            draft,
            long,
            dict(id=1, link="星辰公司", next="星辰公司 客服"),
            dict(id=1, link="星云中心", next="星云中心 电话"),
            dict(id=1),
            dict(complete=True),
        ]
    )
    searches = []

    def search(query):
        searches.append(query)
        return pool

    trace = {}
    result = solve(q, search, lambda _: next(replies), trace)
    assert searches == [two["queries"][0] if draft == two else q, "星辰公司 客服", "星云中心 电话"]
    assert len(result["proof"]) == trace["steps"] == 3
    assert result["links"] == long["links"]
    assert list(replies) == []
