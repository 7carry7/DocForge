"""Paired analysis. Excludes no failed attempts."""

from collections import Counter
from pathlib import Path
from math import ceil
from hashlib import sha256
import json
import sys


def summarize(folder):
    cfg = json.loads((folder / "freeze.json").read_text("utf8"))
    assert all(sha256(Path(p).read_bytes()).hexdigest() == h for p, h in cfg["hashes"].items())
    rows = [json.loads(line) for line in (folder / "results.jsonl").read_text("utf8").splitlines()]
    pairs = {(r["arm"], r["id"]): r for r in rows}
    assert len(rows) == len(pairs) == 2 * len(cfg["order"])
    report = {}
    for group in ("NI", "H", "NIH", "S", "X", "M", "XM", "NIHSXM"):
        ids = [k for k in cfg["order"] if k[0] in group]
        report[group] = {}
        for arm in ("old", "new"):
            samples = [pairs[arm, k] for k in ids]
            times = sorted(r["ms"] for r in samples if "ms" in r)
            traces = [r.get("timeline", {}) for r in samples]
            report[group][arm] = dict(
                outcomes=Counter(r["outcome"] for r in samples),
                retry=sum(bool(t.get("secondaryRoute")) for t in traces),
                multi=sum(t.get("route") == "multihop" for t in traces),
                planned=sum(t.get("steps", 0) in (2, 3) for t in traces),
                calls=sum(t.get("modelCalls", 0) for t in traces),
                searches=sum(t.get("searches", 0) for t in traces),
                p50=times[ceil(len(times) * 0.5) - 1] if times else None,
                p95=times[ceil(len(times) * 0.95) - 1] if times else None,
            )
        print(group, report[group])
    (folder / "metrics.json").write_text(json.dumps(report, indent=2), "utf8")


if __name__ == "__main__":
    summarize(Path(sys.argv[1]))
