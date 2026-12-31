"""Public dev set and failure isolation with live primary and local fallback."""

import json
import re
from pathlib import Path
import sys
import time

from evals.compare_models import compare
from tests.m4 import QUESTION, TRAVEL, ask, brief, scalar
from tests.m1 import store


def configure(commands, out):
    flag = out / "fault"
    flag.write_text("")
    commands["api"][0][3] = "tests.failover_api:app"
    commands["api"][1].update(TEST_FAULT=str(flag.resolve()), MODEL_FALLBACK="ollama")


def drills(clients, cur, docs, out, rows):
    user = clients["A-001"]
    results = []

    def probe(fault="", question=QUESTION):
        (out / "fault").write_text(fault)
        run = ask(user, question)
        timeline = json.loads(
            scalar(cur, "select timeline from agent_trace where run_id=%s", run["runId"]) or "{}"
        )
        record = dict(
            **brief(run),
            fault=fault,
            question=question,
            timeline=timeline,
            answer=[f["data"]["text"] for f in run["frames"] if f["type"] == "answer"],
        )
        results.append(record)
        store(out / "drills.json", results)
        print(
            fault,
            record["reasons"],
            timeline.get("provider"),
            timeline.get("fallbackReason"),
            record["answer"],
        )
        return run

    for _ in range(3):
        probe("deepseek")
    probe()
    probe("", TRAVEL)
    time.sleep(11)
    probe()
    for _ in range(3):
        probe("mcp", TRAVEL)
    probe("", TRAVEL)
    probe()
    time.sleep(11)
    probe("", TRAVEL)
    for _ in range(3):
        probe("both")
    probe("", "你好")
    question = "5 月 P7 去广州住宿每晚最多报多少？"
    run = probe("", question)
    clients["A-admin"].put(
        f"documents/{docs[5]['documentId']}/acl/A-001", json={"read": False}
    ).raise_for_status()
    status = user.get("runs/" + run["runId"] + "/events").status_code
    probe("", question)
    print("replay", status)
    store(out / "acl.json", dict(replay=status))
    verify(out)


def verify(out):
    rows = [json.loads(line) for line in (out / "dev.jsonl").read_text("utf8").splitlines()]
    checks = {}
    for row in rows:
        if not re.fullmatch("Q[23][1-5]", row["id"]):
            continue
        refs = row["required"]
        assert len(refs) == len(row["citations"]) == 2
        for ref, cite in zip(refs, row["citations"]):
            assert ref["source"] == cite["source"]
            anchor = ref["location"]
            if "/" in anchor:
                heading, paragraph = anchor.split("/")
                assert heading in cite["location"] and int(paragraph) == cite["paragraph"]
            else:
                assert anchor == cite["location"]
        facts = re.findall(r"\d+(?=\s*元)|[一二三四五六七八九十]档", " ".join(row["expected"]))
        answer = row["answer"]
        assert facts and all(f in answer for f in facts)
        assert re.findall(r"\d+(?=\s*元)", answer)[: len([f for f in facts if f.isdigit()])] == [
            f for f in facts if f.isdigit()
        ]
        if refs[0]["date"] != refs[1]["date"]:
            assert all(r["date"] in answer for r in refs)
        checks[row["id"]] = facts
    assert len(checks) == 10 and len(rows) == 30
    d = json.loads((out / "drills.json").read_text("utf8"))
    assert len(d) == 18
    for i, x in enumerate(d[:4]):
        assert x["timeline"]["fallbackReason"] == ("OpenCircuit" if i == 3 else "ReadTimeout")
        assert x["timeline"]["provider"] == "ollama" and "citation" in x["events"]
        assert "不跨晚冲抵" in x["answer"][0]
    for i in [4, 5, 10, 11]:
        assert d[i]["timeline"]["provider"] == "deepseek" and not d[i]["reasons"]
        assert ("620 元" if i in (4, 11) else "不跨晚冲抵") in d[i]["answer"][0]
    for x in d[6:10]:
        assert "TOOL_UNAVAILABLE" in x["reasons"] and "business" not in x["events"]
    for x in d[12:15]:
        assert "GENERATION_UNAVAILABLE" in x["reasons"] and "citation" in x["events"]
    assert "你好" in d[15]["answer"][0] and "660 元" in d[16]["answer"][0]
    assert "citation" not in d[17]["events"] and "缺少依据" in d[17]["answer"][0]
    assert json.loads((out / "acl.json").read_text())["replay"] == 404
    store(out / "verified.json", dict(jointFacts=checks, probes=len(d), replay=404))


if __name__ == "__main__":
    compare("deepseek", Path(sys.argv[1]), sys.modules[__name__])
