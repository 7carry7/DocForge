"""Small live comparison. Only synthetic documents and public development questions."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from pathlib import Path
import json
import secrets
import sys
import time

from dotenv import dotenv_values
from evals.m4 import bank, measure, score, sample, percentile
from scripts.services import env, services
from tests.m1 import store
from tests.m2 import upload
from tests.m4 import database, QUESTION, TRAVEL
from tests.support import member


def compare(provider, out, experiment=None):
    out.mkdir(parents=True, exist_ok=False)
    if provider == "deepseek":
        config = dotenv_values(".env")
        if (
            config["MODEL_BASE_URL"].rstrip("/")
            not in ("https://api.deepseek.com", "https://api.deepseek.com/v1")
            or config["GENERATION_MODEL"] != "deepseek-flash"
        ):
            raise ValueError("Expected official DeepSeek Flash endpoint")
        env.update({k: config[k] for k in ("MODEL_BASE_URL", "MODEL_API_KEY", "GENERATION_MODEL")})
    elif provider == "ollama":
        env.update(
            MODEL_BASE_URL="http://127.0.0.1:11434", MODEL_API_KEY="", GENERATION_MODEL="qwen3:4b"
        )
    else:
        raise ValueError(provider)
    env.update(
        MODEL_PROVIDER=provider, MODEL_MAX_CALLS="60", MODEL_TIMEOUT="45", MODEL_MAX_INPUT="2048"
    )
    space = "test" + secrets.token_hex(6)

    def configure(commands):
        if experiment:
            experiment.configure(commands, out)
        commands["worker"][1]["DF_PROCESS_MODEL"] = ""

    with ExitStack() as stack:
        accounts, *_ = stack.enter_context(
            services(space, "live", strategy="hybrid", configure=configure)
        )
        clients = {k: stack.enter_context(closing(member(accounts, k))) for k in accounts}
        cur = stack.enter_context(stack.enter_context(database()).cursor())
        docs = {}
        for n in range(1, 9):
            docs[n] = upload(clients["A-admin"], f"D{n:02d}")
        rows = []
        with (out / "dev.jsonl").open("x", encoding="utf8") as f:
            for case in bank("dev"):
                start = time.monotonic()
                r = measure(case, clients[case["actor"]], cur, space)
                r["elapsedMs"] = round((time.monotonic() - start) * 1000)
                rows.append(r)
                print(json.dumps(r, ensure_ascii=False), file=f, flush=True)
                print(provider, r["id"], r["failure"], flush=True)
        summary = dict(model=env["GENERATION_MODEL"], space=space, quality=score(rows), groups=[])
        store(out / "summary.json", summary)
        if experiment:
            return experiment.drills(clients, cur, docs, out, rows)
        user = clients["A-001"]
        for name, q in (("simple", QUESTION), ("tools", TRAVEL)):
            for concurrency in (1, 5):
                time.sleep(11)
                warmup = sample(user, q)
                with ThreadPoolExecutor(concurrency) as pool:
                    requests = list(
                        pool.map(lambda _: sample(user, q), range(3 if concurrency == 1 else 10))
                    )
                times = [r["ms"] for r in requests if r["ok"]]
                group = dict(
                    name=name,
                    concurrency=concurrency,
                    n=len(requests),
                    success=len(times),
                    p50=percentile(times, 0.5),
                    p95=percentile(times, 0.95),
                )
                print(group, flush=True)
                summary["groups"].append(dict(**group, warmup=warmup, requests=requests))
                store(out / "summary.json", summary)


if __name__ == "__main__":
    compare(sys.argv[1], Path(sys.argv[2]))
