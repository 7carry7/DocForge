"""Compare original queries on paired authorized candidate sets, independently of QA."""

from hashlib import sha256
import json
from math import comb
from pathlib import Path
from statistics import mean
import sys


def read(path):
    return [json.loads(line) for line in Path(path).read_text("utf8").splitlines()]


def summarize(folder):
    freeze = json.loads((folder / "freeze.json").read_text("utf8"))
    for path, digest in freeze["hashes"].items():
        archive = folder / path
        assert (
            sha256((archive if archive.is_file() else Path(path)).read_bytes()).hexdigest()
            == digest
        ), path
    rows = read(folder / "pool.jsonl")
    assert [r["id"] for r in rows] == freeze["order"]
    data = {}
    for row in rows:
        old = [h["ref"] for h in row["pool"]]
        new = row["ranked"]
        assert sorted(old) == sorted(new) and old[0] == new[0]
        data[row["id"]] = {
            name: [order.index(key) + 1 if key in order else None for key in row["anchors"]]
            for name, order in [("old", old), ("new", new)]
        }
    output = {}
    for group in ("NIHT", "V", "X", "M", "S"):
        keys = [k for k in data if k[0] in group]
        if not keys:
            continue
        result = {"n": len(keys)}
        for arm in ("old", "new"):
            ranks = [[v or 999 for v in data[k][arm]] for k in keys]
            result[arm] = {
                f"complete@{n}": sum(max(r) <= n for r in ranks) for n in (1, 3, 5, 8, 12)
            }
            result[arm]["recall@5"] = mean(mean(int(v <= 5) for v in r) for r in ranks)

        def covered(key, arm):
            return all(v and v <= 5 for v in data[key][arm])

        wins = [k for k in keys if covered(k, "new") and not covered(k, "old")]
        losses = [k for k in keys if covered(k, "old") and not covered(k, "new")]
        n = len(wins) + len(losses)
        p = min(1, sum(comb(n, i) for i in range(min(len(wins), len(losses)) + 1)) * 2 / 2**n)
        result.update(wins=wins, losses=losses, exactP5=p)
        output[group] = result
        print(group, result)
    output["ranks"] = data
    (folder / "retrieval.json").write_text(json.dumps(output, indent=2), "utf8")


if __name__ == "__main__":
    summarize(Path(sys.argv[1]))
