"""Alternating paired evaluation of hybrid vs. local cross-encoder on public dev."""

from contextlib import ExitStack, closing
from pathlib import Path
import json
import secrets
import sys
from dotenv import dotenv_values
from ai.shared.retrieval import RERANK
from evals.m4 import bank, measure, score, percentile
from evals.phrasing import grade, variants
from scripts.services import services, env
from tests.m1 import store
from tests.m2 import upload
from tests.m4 import database, ask, QUESTION
from tests.support import member


def compare(out):
    out.mkdir(parents=True, exist_ok=False)
    cfg = dotenv_values(".env")
    assert cfg["MODEL_BASE_URL"].rstrip("/") in (
        "https://api.deepseek.com",
        "https://api.deepseek.com/v1",
    )
    assert cfg["GENERATION_MODEL"] == "deepseek-flash"
    env.update({k: cfg[k] for k in ("MODEL_BASE_URL", "MODEL_API_KEY", "GENERATION_MODEL")})
    env.update(
        MODEL_PROVIDER="deepseek",
        MODEL_FALLBACK="ollama",
        MODEL_MAX_CALLS="62",
        MODEL_TIMEOUT="45",
        MODEL_MAX_INPUT="2048",
    )
    flag = out / "strategy"
    modes = ["hybrid", "rerank"]

    def configure(commands):
        commands["worker"][1]["DF_PROCESS_MODEL"] = ""
        commands["api"][0][3] = "tests.ranking_api:app"
        commands["api"][1]["TEST_RANKING"] = str(flag.resolve())

    space = "test" + secrets.token_hex(6)
    with ExitStack() as stack:
        accounts, *_ = stack.enter_context(
            services(space, "live", strategy="rerank", configure=configure)
        )
        clients = {k: stack.enter_context(closing(member(accounts, k))) for k in accounts}
        cur = stack.enter_context(stack.enter_context(database()).cursor())
        for n in range(1, 9):
            upload(clients["A-admin"], f"D{n:02d}")
        for mode in modes:
            flag.write_text(mode, "ascii")
            ask(clients["A-001"], QUESTION)
        for i, case in enumerate(bank("dev")):
            for mode in modes if i % 2 == 0 else reversed(modes):
                flag.write_text(mode, "ascii")
                r = measure(case, clients[case["actor"]], cur, space, ranking=mode)
                with (out / (mode + ".jsonl")).open("a", encoding="utf8") as f:
                    print(json.dumps(r, ensure_ascii=False), file=f)
                print(mode, r["id"], r.get("qaMs"), r.get("rerankMs"), r["failure"], flush=True)
    summarize(out)


def summarize(out):
    data = {"ranker": RERANK}
    paired = {}
    for mode in ("hybrid", "rerank"):
        rows = [
            json.loads(line) for line in (out / (mode + ".jsonl")).read_text("utf8").splitlines()
        ]
        paired[mode] = {r["id"]: r for r in rows}
        single = [r for r in rows if r["group"] == "retrieval" and r["denominator"] == 1]
        ms = [r["qaMs"] for r in single]
        rank = [r["rerankMs"] for r in rows if r["rerankMs"] is not None]
        data[mode] = dict(
            quality=score(rows),
            firstHit=sum(r["firstHit"] for r in single),
            firstMatchesCitation=[
                r["id"]
                for r in single
                if r["firstHit"]
                and any([c["source"], c["location"]] == r["top"][0] for c in r["citations"])
            ],
            rerankedIds=[r["id"] for r in rows if r["rerankMs"] is not None],
            singleAnswersMs=ms,
            synonym={r["id"]: grade(r) for r in single if r["id"] in variants},
            singleP50=percentile(ms, 0.5),
            singleP95=percentile(ms, 0.95),
            reranked=len(rank),
            rankP50=percentile(rank, 0.5),
            rankP95=percentile(rank, 0.95),
            degraded=[r["id"] for r in rows if r["degraded"]],
        )
    for key in ("answer", "citations", "matched"):
        data[key + "Diff"] = [
            q for q, r in paired["hybrid"].items() if r.get(key) != paired["rerank"][q].get(key)
        ]
    store(out / "summary.json", data)


if __name__ == "__main__":
    compare(Path(sys.argv[1]))
