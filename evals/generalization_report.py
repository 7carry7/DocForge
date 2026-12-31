"""Audit saved traces offline. Never issues questions or model requests."""

from collections import Counter
from hashlib import sha256
from math import ceil
from pathlib import Path
import json
import sys
import yaml
from evals.generalization import BANK, grade


def summarize(folder):
    freeze = json.loads((folder / "freeze.json").read_text("utf8"))
    for path in (BANK, Path("evals/generalization.py")):
        assert sha256(path.read_bytes()).hexdigest() == freeze["hashes"][str(path)]
    bank = yaml.safe_load(BANK.read_text("utf8"))
    texts = {
        f"{k}.{i}": s for k, lines in bank["documents"].items() for i, s in enumerate(lines, 1)
    }
    cases = {key: (q, r.split()) for key, q, r in bank["cases"]}
    rows = [json.loads(line) for line in (folder / "results.jsonl").read_text("utf8").splitlines()]
    assert len(rows) == len(cases) == 32 and [r["id"] for r in rows] == freeze["order"]
    for r in rows:
        assert cases[r["id"]] == (r["question"], r["anchors"])
        if "error" not in r:
            assert r["outcome"] == grade(r["id"], r["anchors"], r, texts)

    def stats(items):
        timelines = [r.get("timeline", {}) for r in items]
        times = sorted(r["ms"] for r in items if "ms" in r)
        return dict(
            n=len(items),
            outcomes=Counter(r["outcome"] for r in items),
            allAnchorsRetrieved=sum(r.get("retrieved") == r["anchors"] for r in items),
            routes=Counter(t.get("route", "unknown") for t in timelines),
            models=Counter(t.get("provider", "none") for t in timelines),
            modelCalls=sum(t.get("modelCalls", 0) for t in timelines),
            tokens={
                k: sum(t.get("tokens", {}).get(k, 0) for t in timelines)
                for k in ("prompt_tokens", "completion_tokens")
            },
            latencyMs=[times[ceil(len(times) * q) - 1] for q in (0.5, 0.95)] if times else [],
        )

    result = {g: stats([r for r in rows if r["id"].startswith(g)]) for g in "NIXM"}
    result["all"] = stats(rows)
    for route in ("search", "multihop"):
        result[route] = stats([r for r in rows if r.get("timeline", {}).get("route") == route])
    (folder / "metrics.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), "utf8")
    labels = dict(
        supported="证据完整",
        false_refusal="误拒",
        wrong_or_partial="错误或不全",
        abstained="拒答",
        conflict="明确冲突",
        unsupported="无充分依据仍回答",
        error="执行异常",
    )
    lines = [
        "# 跨业务独立集逐题核查",
        "",
        "N 为陌生业务，I 为相似资料干扰，X 为冲突，M 为信息缺失。标注位置按文档号和段落号记录。X 标注互相矛盾的两段，M 只标注已知的部分资料。候选统计涵盖整个运行，不能证明所有段落都进入了模型提示。",
        "",
        "| 编号 | 问题 | 路径 | 标注 | 召回的标注 | 实际引用 | 回答 | 判定 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in sorted(rows, key=lambda r: list(cases).index(r["id"])):
        cells = [
            r["id"],
            r["question"],
            r.get("timeline", {}).get("route", "—"),
            *["、".join(r.get(k, [])) or "—" for k in ("anchors", "retrieved", "cited")],
            r.get("answer", "—"),
            labels[r["outcome"]],
        ]
        lines.append(
            "| " + " | ".join(c.replace("\n", " / ").replace("|", "\\|") for c in cells) + " |"
        )
    (folder / "review.md").write_text("\n".join(lines) + "\n", "utf8")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    summarize(Path(sys.argv[1]))
