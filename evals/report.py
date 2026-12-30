"""Recompute the public scorecard from scored records, optional fact review and raw timings."""

import json
from pathlib import Path
import sys


def read(path):
    return json.loads(path.read_text("utf8"))


def write_card(folder):
    from evals.m4 import score, percentile

    config = read(folder / "freeze.json")["targets"]
    data = read(folder / "load.json")
    lines = [
        "# M4 验收结果",
        "",
        f'{config["version"]} · {data["mode"]} · {config["strategy"]}',
        "",
        "## 质量",
        "",
        "| 分组 | Recall@5 | 工具成功 | 正确拒答 | 有答案检索题误拒 | 引用支持 |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    details = []
    for split in ("dev", "holdout"):
        path = folder / (split + ".jsonl")
        if not path.exists():
            details.append(f"- {split} 未执行。")
            continue
        rows = [json.loads(s) for s in path.read_text("utf8").splitlines()]
        summary = score(rows)
        review = folder / (split + "-review.json")
        citation = "待复核"
        if review.exists():
            facts = read(review)
            if set(facts) != {r["id"] for r in rows}:
                raise ValueError("Missing review")
            flags = [x for values in facts.values() for x in values]
            assert all(type(x) is bool for x in flags)
            citation = f"{sum(flags)}/{len(flags)}" if flags else "无有效样本"
            if not flags or sum(flags) / len(flags) < config["sealed"]["supported_citations_min"]:
                details.append(f"- {split} 引用支持率未达标或无有效样本。")
        lines.append(
            f'| {split} | {summary["recall"]:.3f} | {summary["tool"]}/5 | {summary["abstain"]}/5 | {len(summary["falseRefusals"])}/20 | {citation} |'
        )
        for metric, threshold in (
            ("recall", config["sealed"]["retrieval"]["mean_recall_at_5_min"]),
            ("tool", config["sealed"]["tool"]["correct_min"]),
            ("abstain", config["sealed"]["abstain"]["correct_min"]),
        ):
            if summary[metric] < threshold:
                details.append(f"- {split} 的 {metric} 未达到 {threshold}。")
        for key, error in summary["failures"].items():
            details.append(f"- {split} {key} · {error}")
    lines.extend(
        [
            "",
            "检索按每题标准证据覆盖比例求均值。工具和拒答单独评分。逐题证据见同目录 JSONL。",
            "",
            *details,
            "",
            "## 性能",
            "",
            f'{data["cpu"]} · {data["cores"]} 逻辑核 · {data["ram"]/2**30:.1f} GiB',
            "",
            "| 类型 | 并发 | 成功/计量 | 错误率 | P50 ms | P95 ms | 输入/输出 Token | 有用量记录 | P95 达标 |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for group in data["groups"]:
        reqs = group["requests"]
        times = [r["ms"] for r in reqs if r["ok"]]
        n = len(reqs)
        assert len(group["warmup"]) == 5 and n == 50
        p50, p95 = percentile(times, 0.5), percentile(times, 0.95)
        target = config["latency_p95_seconds"][group["name"]] * 1000
        status = "无有效样本" if not times else "是" if p95 <= target else "否"
        tokens = [r["tokens"] for r in reqs if r.get("tokens")]
        usage = "/".join(
            str(sum(t[k] for t in tokens)) for k in ("prompt_tokens", "completion_tokens")
        )
        lines.append(
            f'| {group["name"]} | {group["concurrency"]} | {len(times)}/{n} | {1-len(times)/n:.1%} | {p50 or "—"} | {p95 or "—"} | {usage if tokens else "—"} | {len(tokens)} | {status} |'
        )
    lines.extend(
        [
            "",
            "每组预热 5 次。降级也计失败，成功样本取最近秩。仅统计有用量记录的请求。本地模型无按量单价，费用未估算。",
            "",
            "## 建库",
            "",
        ]
    )
    for build in data["builds"]:
        count = len(build["files"])
        lines.append(
            f'- {build["space"]} · {count}/8 文件，{sum(r[1] for r in build["files"])} 逻辑页，{build["seconds"]:.2f} 秒，{count*60/build["seconds"]:.2f} 文件/分，进程树 RSS 采样峰值 {max(build["rss"])/2**30:.2f} GiB。'
        )
    (folder / "scorecard.md").write_text("\n".join(lines) + "\n", "utf8")


if __name__ == "__main__":
    write_card(Path(sys.argv[1]))
