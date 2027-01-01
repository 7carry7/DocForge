"""Paired shadow-switch comparison on the original single-search stratum and new controls."""

from contextlib import ExitStack, closing
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from uuid import uuid4
import json
import random
import secrets
import sys
import time

from docx import Document
from dotenv import dotenv_values
import yaml
from scripts.services import services, env
from tests.m1 import store
from tests.m4 import database, ask, brief, scalar
from tests.support import member, wait_job

from evals.generalization import BANK, JAR, RUBRIC, grade
from ai.api.multihop import candidate

EXTRA = Path("evals/routing.yaml")


def evaluate(out, *, planning=False, snapshot=False, retrieval=False, holdout=False):
    validation = Path("evals/retrieval_holdout.yaml")
    if holdout:
        snapshot = retrieval = True
        bank = yaml.safe_load(validation.read_text("utf8"))
    else:
        bank = yaml.safe_load(BANK.read_text("utf8"))
        if not planning:
            # All previously excluded cases, regardless of their answerability.
            bank["cases"] = [case for case in bank["cases"] if not candidate(case[1])]
            assert len(bank["cases"]) == 12
        else:
            challenge = yaml.safe_load(Path("evals/planning.yaml").read_text("utf8"))
            bank["documents"].update(challenge["documents"])
            bank["cases"].extend(challenge["cases"])
        extra = yaml.safe_load(EXTRA.read_text("utf8"))
        bank["documents"].update(extra["documents"])
        bank["cases"].extend(extra["cases"])
    texts = {
        f"{k}.{i}": s for k, lines in bank["documents"].items() for i, s in enumerate(lines, 1)
    }
    cases = {key: (q, r.split()) for key, q, r in bank["cases"]}
    assert len(cases) == len(bank["cases"]) == (18 if holdout else 56 if planning else 28)
    assert len(set(texts.values())) == len(texts)
    assert all(set(refs) <= texts.keys() for q, refs in cases.values())
    if not snapshot:
        cfg = dotenv_values(".env")
        assert (
            cfg["MODEL_BASE_URL"].rstrip("/")
            in ("https://api.deepseek.com", "https://api.deepseek.com/v1")
            and cfg["GENERATION_MODEL"] == "deepseek-flash"
        )
        env.update({k: cfg[k] for k in ("MODEL_BASE_URL", "MODEL_API_KEY", "GENERATION_MODEL")})
        env.update(
            MODEL_PROVIDER="deepseek",
            MODEL_FALLBACK="ollama",
            MODEL_MAX_CALLS="600" if planning else "160",
            MODEL_MAX_INPUT="2048",
            MODEL_TIMEOUT="45",
        )
    space = "test" + secrets.token_hex(6)
    order = sorted(cases)
    random.Random(417).shuffle(order)
    out.mkdir(parents=True, exist_ok=False)
    paths = [
        BANK,
        JAR,
        Path("evals/generalization.py"),
        EXTRA,
        Path("evals/routing.py"),
        Path("tests/route_api.py"),
        *Path("ai/api").glob("*.py"),
        *Path("ai/shared").glob("*.py"),
    ]
    if holdout:
        paths.append(validation)
    if planning:
        paths.extend([Path("evals/planning.yaml"), Path("tests/planning_api.py")])
    if retrieval:
        paths.extend(
            [
                Path("tests/retrieval_api.py"),
                Path("backend/src/main/java/io/docforge/EvidencePath.java"),
                Path("backend/src/main/java/io/docforge/Runs.java"),
            ]
        )
    store(
        out / "freeze.json",
        dict(
            space=space,
            order=order,
            rubric=RUBRIC,
            model=None if snapshot else "deepseek-flash",
            strategy="hybrid",
            hashes={str(p): sha256(p.read_bytes()).hexdigest() for p in paths},
        ),
    )

    flag = out / "arm"

    def configure(commands):
        commands["api"][0][3] = "tests.planning_api:app" if planning else "tests.route_api:app"
        if retrieval:
            commands["api"][0][3] = "tests.retrieval_api:app"
        commands["api"][1]["TEST_ARM"] = str(flag.resolve())
        commands["worker"][1]["DF_PROCESS_MODEL"] = ""

    with ExitStack() as stack:
        accounts, *_ = stack.enter_context(
            services(space, "mock" if snapshot else "live", strategy="hybrid", configure=configure)
        )
        admin, user = [
            stack.enter_context(closing(member(accounts, k))) for k in ("A-admin", "A-001")
        ]
        cur = stack.enter_context(stack.enter_context(database()).cursor())
        names = {}
        for i, (k, lines) in enumerate(bank["documents"].items()):
            name = f"note-{i+1:02d}.docx"
            names[name] = k
            doc = Document()
            doc.add_heading("业务资料", 1)
            for line in lines:
                doc.add_paragraph(line)
            buf = BytesIO()
            doc.save(buf)
            data = (
                admin.post(
                    "documents",
                    files={"file": (name, buf.getvalue())},
                    headers={"Idempotency-Key": str(uuid4())},
                )
                .raise_for_status()
                .json()
            )
            wait_job(admin, data["jobId"])
            print(name, "published", flush=True)
        store(out / "sources.json", names)
        if snapshot or retrieval:
            from ai.shared.retrieval import vector

            with (out / "pool.jsonl").open("x", encoding="utf8") as log:
                for key in order:
                    q, refs = cases[key]
                    embedding = vector(q, "hybrid")
                    assert embedding
                    hits = (
                        user.post("retrieval", json=dict(query=q, embedding=embedding))
                        .raise_for_status()
                        .json()
                    )
                    pool = []
                    for hit in hits:
                        loc = hit["location"]
                        ref = names[loc["source"]] + "." + str(loc["paragraph"])
                        assert texts[ref] == hit["text"]
                        pool.append(
                            dict(
                                ref=ref,
                                text=hit["text"],
                                location={"source": loc["source"]},
                                bm25=hit.get("bm25Rank"),
                                dense=hit.get("vectorRank"),
                            )
                        )
                    ranked = []
                    if retrieval:
                        newer = (
                            user.post(
                                "retrieval",
                                json=dict(query=q, embedding=embedding, evidencePath=True),
                            )
                            .raise_for_status()
                            .json()
                        )
                        refs_by_id = {
                            h["chunkId"]: p["ref"] for h, p in zip(hits, pool, strict=True)
                        }
                        ranked = [refs_by_id[h["chunkId"]] for h in newer]
                        assert sorted(ranked) == sorted(refs_by_id.values())
                    print(
                        json.dumps(
                            dict(id=key, question=q, anchors=refs, pool=pool, ranked=ranked),
                            ensure_ascii=False,
                        ),
                        file=log,
                        flush=True,
                    )
        if snapshot:
            return
        with (out / "results.jsonl").open("x", encoding="utf8") as log:
            pairs = [
                (key, arm)
                for i, key in enumerate(order)
                for arm in (("old", "new") if i % 2 == 0 else ("new", "old"))
            ]
            for key, arm in pairs:
                flag.write_text(arm, "ascii")
                q, refs = cases[key]
                row = dict(arm=arm, id=key, question=q, anchors=refs)
                try:
                    start = time.monotonic()
                    result = ask(user, q)
                    row.update(
                        brief(result),
                        ms=round(1000 * (time.monotonic() - start)),
                        answer="",
                        cited=[],
                    )
                    run = result["runId"]
                    row["timeline"] = json.loads(
                        scalar(cur, "select timeline from agent_trace where run_id=%s", run) or "{}"
                    )
                    for frame in result["frames"]:
                        if frame["type"] == "answer":
                            row["answer"] = frame["data"]["text"]
                        if frame["type"] == "citation":
                            item = (
                                user.get("evidence/" + frame["data"]["evidenceId"])
                                .raise_for_status()
                                .json()
                            )
                            loc = item["location"]
                            anchor = names[loc["source"]] + "." + str(loc["paragraph"])
                            assert item["summary"] == texts[anchor]
                            row["cited"].append(anchor)
                    cur.execute("select excerpt from citation where run_id=%s", (run,))
                    retrieved = {x[0] for x in cur.fetchall()}
                    row["retrieved"] = [a for a in refs if texts[a] in retrieved]
                    row["outcome"] = grade(key, refs, row, texts)
                except Exception as exc:
                    row.update(outcome="error", error=type(exc).__name__)
                print(json.dumps(row, ensure_ascii=False), file=log, flush=True)
                print(arm, key, row["outcome"], row.get("timeline", {}).get("route"), flush=True)


if __name__ == "__main__":
    evaluate(
        Path(sys.argv[1]),
        planning=any(a in sys.argv[2:] for a in ("--planning", "--snapshot", "--retrieval")),
        holdout="--holdout" in sys.argv[2:],
        snapshot="--snapshot" in sys.argv[2:],
        retrieval="--retrieval" in sys.argv[2:],
    )
