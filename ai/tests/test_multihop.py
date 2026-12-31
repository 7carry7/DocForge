import pytest
from ai.api.multihop import solve, candidate


def hit(key, text, source=None):
    return dict(evidenceId=key, text=text, location=dict(source=source or key))


def run(replies, docs, timeline=None):
    questions = []

    def search(q):
        questions.append(q)
        return docs[len(questions) - 1]

    it = iter(replies)
    result = solve(
        "综合资料回答问题",
        search,
        lambda prompt: next(it),
        timeline if timeline is not None else dict(supplements=0),
    )
    return questions, result


plan = {"mode": "chain", "queries": ["研讨会 主办单位", "主办单位 电话"]}
first = {"id": 1, "link": "南山协会", "next": "南山协会 电话"}
last = {"id": 1}
valid = {"complete": True}
docs = [[hit("1", "研讨会主办方为南山协会。")], [hit("2", "南山协会电话为123。")]]


def test_dynamic_entity():
    questions, r = run([plan, first, last, valid], docs)
    assert questions == ["研讨会 主办单位", "南山协会 电话"]
    assert r["links"] == ["南山协会"]
    assert [p["quote"] for p in r["proof"]] == [d[0]["text"] for d in docs]


@pytest.mark.parametrize(
    "bad",
    [
        {"id": True},
        {"id": 8},
        {"id": -1},
        dict(first, link="西山协会"),
        dict(first, next="其他电话"),
        None,
    ],
)
def test_invalid_selection(bad):
    assert run([plan, bad], docs)[1] == {}


def test_partial_and_false_join():
    assert run([plan, first, last, {"complete": "true"}], docs)[1] == {}
    assert run([plan, first, last], [docs[0], [hit("3", "北山协会电话为123。")]])[1] == {}
    assert run([plan, first, last], [docs[0], [hit("2", "南山协会电话为123。", "1")]])[1] == {}
    assert run([plan, first], [docs[0], []])[1] == {}


def test_bounded_supplement():
    timeline = dict(supplements=0)
    retry = {"id": 0, "retry": "南山协会 联系方式"}
    q, r = run([plan, first, retry, last, valid], [*docs, docs[1]], timeline)
    assert len(q) == 3 and timeline["supplements"] == 1 and r["proof"]
    assert run([plan, first, retry, retry], [*docs, docs[1]])[1] == {}


def test_parallel_and_single():
    assert run([dict(plan, mode="parallel"), last, last, valid], docs)[1]["links"] == []
    assert run([dict(mode="single")], [])[1] is None
    assert candidate("结合两份公告说明投标时间和答疑地点")
    assert candidate("负责研讨会的协会电话是多少？")
    assert not candidate("公司年假有几天？")
