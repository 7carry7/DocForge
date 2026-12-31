"""Recompute latency, failure, usage and concurrency directly from captured requests."""

from collections import Counter
from pathlib import Path
from statistics import mean
from math import ceil
import json
import sys


def percentile(values, p):
    return sorted(values)[ceil(len(values) * p) - 1] if values else None


def read(folder, optimized):
    meta = json.loads((folder / "load.json").read_text("utf8"))
    rows = [json.loads(line) for line in (folder / "requests.jsonl").read_text("utf8").splitlines()]
    assert len(rows) == 240 and len(meta["groups"]) == 6
    assert len({r["run"] for r in rows if "run" in r}) == sum("run" in r for r in rows)
    results = []
    for g in meta["groups"]:
        selected = [r for r in rows if (r["name"], r["c"]) == (g["name"], g["c"])]
        assert len(selected) == g["n"] and len(g["warm"]) == 5
        times = [r["ms"] for r in selected if r["ok"]]
        assert [len(times), percentile(times, 0.5), percentile(times, 0.95)] == [
            g[k] for k in ("success", "p50", "p95")
        ]
        timelines = [r.get("timeline", {}) for r in selected]
        provider = "ollama" if g["name"] == "backup" else "deepseek"
        dispatches = [
            d for t in timelines for d in t.get("dispatch", []) if d["provider"] == provider
        ]
        if optimized:
            assert len(dispatches) >= len(times)
            assert all(1 <= d["active"] <= (1 if provider == "ollama" else 5) for d in dispatches)
        stages = {
            k: percentile(
                [t["durationsMs"][k] for t in timelines if k in t.get("durationsMs", {})], 0.95
            )
            for k in ("model", "embedding", "retrieval", "mcp")
        }
        results.append(
            dict(
                **{k: v for k, v in g.items() if k != "warm"},
                errors=len(selected) - len(times),
                errorRate=round(1 - len(times) / len(selected), 4),
                failures=[r.get("traceId", r.get("error")) for r in selected if not r["ok"]],
                providers=Counter(t.get("provider", "missing") for t in timelines),
                peakActive=max((d["active"] for d in dispatches), default=None),
                queueP95=percentile([d["waitMs"] for d in dispatches], 0.95),
                stageP95=stages,
                meanCPU=round(mean(r["cpu"] for r in selected), 1),
                peakGiB=round(max(r["rss"] for r in selected) / 2**30, 2)
            )
        )
    return meta, results


def compare(before, after):
    first, a = read(before, False)
    last, b = read(after, True)
    assert first["hardware"] == last["hardware"]
    for k, v in first["code"].items():
        if "api" not in Path(k).parts:
            assert v == last["code"][k]
    for x, y in zip(a, b, strict=True):
        assert (x["name"], x["c"], x["n"]) == (y["name"], y["c"], y["n"])
        print(
            x["name"],
            x["c"],
            x["success"],
            y["success"],
            x["p50"],
            y["p50"],
            x["p95"],
            y["p95"],
            x["rps"],
            y["rps"],
            y["peakActive"],
            y["queueP95"],
        )
    result = dict(before=a, after=b)
    (after / "comparison.json").write_text(json.dumps(result, indent=2), "utf8")


if __name__ == "__main__":
    compare(Path(sys.argv[1]), Path(sys.argv[2]))
