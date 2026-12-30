import json
import re
import time
from pathlib import Path
from statistics import median
from ai.shared.retrieval import vector, select, MODEL, RERANK


def matches(ref, hit):
    loc = hit["location"]
    if not loc["source"].startswith(ref["source"] + "-"):
        return False
    anchor = ref["location"]
    if "!" in anchor:
        return anchor == loc["heading"]
    if anchor.startswith("p"):
        page, part = anchor[1:].split(".")
        return str(loc["page"]) == page and (
            f"第{part}条" in hit["text"]
            or f"第{part}项" in hit["text"]
            or part in hit["text"].split()
        )
    heading, number = anchor.split("/")
    if heading not in loc["heading"]:
        return False
    if ref["source"] == "D08":
        return f"第{number}条" in hit.get("context", hit["text"])
    return str(loc["paragraph"]) == number


def compare(client, out):
    bank = [json.loads(s) for s in Path("evals/m2-dev.jsonl").read_text("utf8").splitlines()]
    assert len(bank) == 20 and all(q["split"] == "dev" for q in bank)
    results = []
    with (out / "retrieval-comparison.jsonl").open("w", encoding="utf8") as log:
        for q in bank:
            question = q["question"]
            dates = (
                ["2026-04-30", "2026-05-01"]
                if re.search(r"4\s*月.*5\s*月", question)
                else [q["asOf"][:10]]
            )
            for strategy in ("bm25", "hybrid", "rerank"):
                start = time.perf_counter()
                row = dict(question=q["questionId"], strategy=strategy, rankings=[], failure=None)
                try:
                    embedding = vector(question, strategy)
                    if strategy != "bm25" and not embedding:
                        raise RuntimeError("embedding unavailable")
                    found, candidates = [], []
                    for date in dates:
                        body = dict(query=question, embedding=embedding, asOf=date)
                        hits = client.post("retrieval", json=body).raise_for_status().json()
                        if strategy != "bm25" and not any(h.get("vectorRank") for h in hits):
                            raise RuntimeError("no dense route")
                        top = select(question, hits, strategy)
                        if strategy == "rerank" and hits and "rerank" not in top[0]:
                            raise RuntimeError("reranker unavailable")
                        candidates.extend(hits)
                        found.extend(top)
                        ids = [h["chunkId"] for h in top]
                        for i, h in enumerate(hits, 1):
                            key = h["chunkId"]
                            row["rankings"].append(
                                dict(
                                    date=date,
                                    chunk=key,
                                    source=h["location"]["source"],
                                    anchor=h["location"]["heading"],
                                    bm25=h.get("bm25Rank"),
                                    vector=h.get("vectorRank"),
                                    fused=i,
                                    rerank=h.get("rerank"),
                                    final=ids.index(key) + 1 if key in ids else None,
                                )
                            )
                    row["missing"] = [
                        ref
                        for ref in q["requiredEvidence"]
                        if not any(matches(ref, h) for h in found)
                    ]
                    if row["missing"]:
                        row["failure"] = (
                            "召回"
                            if any(
                                not any(matches(ref, h) for h in candidates)
                                for ref in row["missing"]
                            )
                            else "重排" if strategy == "rerank" else "前五截断"
                        )
                except Exception as e:
                    row["failure"] = type(e).__name__
                    row["error"] = str(e)[:160]
                row["ms"] = round((time.perf_counter() - start) * 1000)
                log.write(json.dumps(row, ensure_ascii=False) + "\n")
                log.flush()
                results.append(row)
            print(q["questionId"], [r["failure"] for r in results[-3:]], flush=True)
    summary = {"embedding": MODEL, "reranker": RERANK, "runs": len(results)}
    for name in ("bm25", "hybrid", "rerank"):
        rows = [r for r in results if r["strategy"] == name]
        summary[name] = dict(
            complete=sum(not r["failure"] for r in rows), medianMs=median(r["ms"] for r in rows)
        )
    (out / "retrieval-summary.json").write_text(json.dumps(summary, indent=2), "utf8")
    print(summary, flush=True)
    assert len(results) == 60 and not any("error" in r for r in results)
