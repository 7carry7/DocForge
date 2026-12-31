"""Compare final facts AND cited clauses on public questions, same index and model."""

from pathlib import Path
import re
import sys
import json
from evals.compare_models import compare
from evals.m4 import bank, measure
from tests.m1 import store

variants = {
    "Q11": "因公出差漏打卡，回公司后补卡期限是多久？",
    "Q12": "报销票据由哪个部门复审？",
    "Q13": "下班签退必须打卡吗？",
    "Q14": "不知道自己的岗位级别，应该咨询谁？",
}


def configure(commands, out):
    commands["api"][0][3] = "tests.phrasing_api:app"
    commands["api"][1].update(
        TEST_BASELINE=str((out / "baseline").resolve()), MODEL_FALLBACK="ollama"
    )


def grade(r):
    pattern = {
        "Q11": r"返岗后5天内补卡",
        "Q12": r"财务部复核票据",
        "Q13": r"离岗时打卡",
        "Q14": r"咨询人事",
    }[r["id"]]
    answer = r.get("answer", "")
    hit = bool(re.search(pattern, re.sub(r"\s+", "", answer))) and "仅限3天" not in re.sub(
        r"\s+", "", answer
    )
    ref = r["required"][0]

    def match(c):
        if c["source"] != ref["source"] or not answer or answer not in c["text"]:
            return False
        loc = ref["location"]
        if loc.startswith("p"):
            page, article = loc[1:].split(".")
            return c["page"] == int(page) and "第" + article + "条" in c["location"]
        heading, part = loc.split("/")
        return heading in c["location"] and (
            c["paragraph"] == int(part)
            if ref["source"] == "D05"
            else (
                "第" + part + "条" in c["text"]
                or (r["id"] == "Q11" and c["paragraph"] == 3 and "例外条款" in c["text"])
            )
        )

    return dict(
        answer=answer,
        fact=hit,
        citation=any(match(c) for c in r["citations"]),
        refusal="缺少依据" in answer,
        modelCalled=bool(r.get("tokens")),
    )


def drills(clients, cur, docs, out, rows):
    cases = [c for c in bank("dev") if c["questionId"] in variants]

    def run(case):
        return measure(case, clients[case["actor"]], cur, rows_space)

    rows_space = json.loads((out / "summary.json").read_text("utf8"))["space"]
    extra = [run(dict(c, question=variants[c["questionId"]])) for c in cases]
    store(out / "variants.json", extra)
    (out / "baseline").touch()
    before = [run(c) for c in cases]
    store(out / "before.json", before)
    summary = {}
    for name, group in (("before", before), ("after", rows), ("variants", extra)):
        summary[name] = {r["id"]: grade(r) for r in group if r["id"] in variants}
    store(out / "comparison.json", summary)
    print(json.dumps(summary, ensure_ascii=False))
    for name in ("after", "variants"):
        assert len(summary[name]) == 4 and all(
            r["fact"] and r["citation"] for r in summary[name].values()
        )


if __name__ == "__main__":
    compare("deepseek", Path(sys.argv[1]), sys.modules[__name__])
