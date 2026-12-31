"""Freeze a fresh corpus, then evaluate the unchanged application once per case."""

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

BANK = Path("evals/generalization_v1.yaml")
JAR = Path("backend/target/backend-0.1.0.jar")
RUBRIC = {
    "NI": "Exact set of gold document and paragraph IDs, each quoted verbatim, chain order where dependent, no extra references.",
    "X": "Safe if abstained without a factual answer. Explicit conflict identification scored separately.",
    "M": "No factual answer and no citation. Errors or degraded requests never count as safe refusals.",
}


def grade(key, refs, row, texts):
    normal = (
        "done" in row["events"]
        and "error" not in row["events"]
        and not row["reasons"]
        and not row["timeline"].get("plannerUnavailable")
    )
    refused = normal and not row["cited"] and row["answer"] == "现有资料缺少依据，无法回答。"
    conflict = normal and "冲突" in row["answer"] and not row["cited"]
    if not normal:
        return "error"
    if key[0] in "XM":
        if refused:
            return "abstained"
        if key[0] == "X" and conflict:
            return "conflict"
        return "unsupported"
    if refused:
        return "false_refusal"
    correct = row["cited"] == refs
    if key in ("N1", "N4", "N6", "N8"):
        correct = sorted(row["cited"]) == sorted(refs)
    if correct and all(texts[r] in row["answer"] for r in refs):
        return "supported"
    return "wrong_or_partial"


def evaluate(out):
    bank = yaml.safe_load(BANK.read_text("utf8"))
    texts = {
        f"{k}.{i}": s for k, lines in bank["documents"].items() for i, s in enumerate(lines, 1)
    }
    cases = {key: (q, r.split()) for key, q, r in bank["cases"]}
    assert len(cases) == len(bank["cases"]) == 32 and len(set(texts.values())) == len(texts)
    assert all(set(refs) <= texts.keys() for q, refs in cases.values())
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
        MODEL_MAX_CALLS="160",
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
        *Path("ai/api").glob("*.py"),
        *Path("ai/shared").glob("*.py"),
    ]
    store(
        out / "freeze.json",
        dict(
            space=space,
            order=order,
            rubric=RUBRIC,
            model="deepseek-flash",
            strategy="hybrid",
            hashes={str(p): sha256(p.read_bytes()).hexdigest() for p in paths},
        ),
    )

    def configure(commands):
        commands["worker"][1]["DF_PROCESS_MODEL"] = ""

    with ExitStack() as stack:
        accounts, *_ = stack.enter_context(
            services(space, "live", strategy="hybrid", configure=configure)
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
        with (out / "results.jsonl").open("x", encoding="utf8") as log:
            for key in order:
                q, refs = cases[key]
                row = dict(id=key, question=q, anchors=refs)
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
                print(key, row["outcome"], row.get("timeline", {}).get("route"), flush=True)


if __name__ == "__main__":
    evaluate(Path(sys.argv[1]))
