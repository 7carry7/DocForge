"""Audit matched cases and separate draft changes from end-to-end outcome changes."""

import json
from collections import Counter
from pathlib import Path
from hashlib import sha256
from math import ceil, comb
from statistics import median
import sys


def summarize(folder):
    freeze = json.loads((folder / "freeze.json").read_text("utf8"))
    for p, digest in freeze["hashes"].items():
        source = Path(p)
        archived = folder / source
        if not archived.is_file():
            archived = folder / source.name
        snapshot = archived if archived.is_file() else source
        assert sha256(snapshot.read_bytes()).hexdigest() == digest, p
    rows = [json.loads(line) for line in (folder / "results.jsonl").read_text("utf8").splitlines()]
    pairs = {(r["arm"], r["id"]): r for r in rows}
    assert len(pairs) == len(rows) == 112
    assert all(r["outcome"] != "error" for r in rows)
    ids = sorted(freeze["order"])
    for k in ids:
        a, b = pairs["old", k], pairs["new", k]
        assert a["question"] == b["question"] and a["anchors"] == b["anchors"]

    def stats(items):
        tl = [r.get("timeline", {}) for r in items]
        ms = sorted(r["ms"] for r in items if "ms" in r)
        return dict(
            n=len(items),
            outcomes=Counter(r["outcome"] for r in items),
            route=Counter(t.get("route") for t in tl),
            provider=Counter(t.get("provider", "none") for t in tl),
            review=Counter(t["planReview"] for t in tl if "planReview" in t),
            calls=sum(t.get("modelCalls", 0) for t in tl),
            tokens=sum(
                sum(t.get("tokens", {}).get(k, 0) for k in ("prompt_tokens", "completion_tokens"))
                for t in tl
            ),
            median=median(ms) if ms else None,
            p95=ms[ceil(0.95 * len(ms)) - 1] if ms else None,
        )

    def shape(r):
        tl = r.get("timeline", {})
        mode = "parallel" if r["id"] in ("N1", "N4", "N6", "N8") else "chain"
        return tl.get("mode") == mode and tl.get("steps") == len(r["anchors"])

    summary = {}
    for group in ("NIHT", "T", "NIH", "S", "X", "M", "NIHTSXM"):
        keys = [k for k in ids if k[0] in group]
        summary[group] = {}
        for arm in ("old", "new"):
            items = [pairs[arm, k] for k in keys]
            metrics = stats(items)
            if set(group) <= set("NIHT"):
                metrics["shape"] = sum(map(shape, items))
                metrics["draftLength"] = sum(
                    r.get("timeline", {}).get("draftSteps") == len(r["anchors"]) for r in items
                )
            summary[group][arm] = metrics
    changed = {}
    for k in ids:
        a, b = pairs["old", k], pairs["new", k]
        if a["outcome"] != b["outcome"] or "planReview" in b.get("timeline", {}):
            changed[k] = [
                dict(
                    outcome=r["outcome"],
                    **{
                        f: r.get("timeline", {}).get(f)
                        for f in ("draftSteps", "steps", "mode", "planReview")
                    }
                )
                for r in (a, b)
            ]
    positive = [k for k in ids if k[0] in "NIHT"]
    wins, losses = [], []
    for k in positive:
        before, after = (pairs[arm, k]["outcome"] == "supported" for arm in ("old", "new"))
        if before != after:
            (wins if after else losses).append(k)
    n = len(wins) + len(losses)
    tail = sum(comb(n, i) for i in range(min(len(wins), len(losses)) + 1))
    summary["paired"] = dict(wins=wins, losses=losses, exactMcNemarP=min(1, 2 * tail / 2**n))
    print(summary["paired"])
    summary["changedOrReviewed"] = changed
    (folder / "metrics.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), "utf8")
    for g in ["NIHT", "T", "S", "X", "M", "NIHTSXM"]:
        print(g, summary[g])
    for k, v in changed.items():
        print(k, *[(x["draftSteps"], x["steps"], x["outcome"], x["planReview"]) for x in v])


if __name__ == "__main__":
    summarize(Path(sys.argv[1]))
