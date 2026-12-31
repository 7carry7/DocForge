"""Frozen M4 evaluation. Only the explicit live holdout phase opens private inputs."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing, contextmanager
from hashlib import sha256, file_digest
from pathlib import Path
from statistics import mean
import json
import math
import os
import re
import secrets
import subprocess
import sys
import time

import yaml
from ai.shared.retrieval import vector, select, MODEL
from evals.compare import matches
from evals.score import grade
from tests.m4 import ask, database, scalar, model, QUESTION, TRAVEL
from tests.m1 import store
from tests.m2 import search, upload
from tests.support import member
from scripts.services import services, env
from scripts.observe import snapshot
import psutil


def digest(path):
    return sha256(Path(path).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def freeze(out):
    file = "evals/targets.yaml"
    assert digest(file) == "0b918ad5909890f60033d923b967fca2355875134213e757335cc71be36122ea"
    targets = yaml.safe_load(Path(file).read_text("utf8"))
    for path, expected in targets["sha256"].items():
        assert digest(path) == expected, path
    assert MODEL == targets["embedding"] and targets["strategy"] == "hybrid"
    assert (
        json.loads(Path("fixtures/generated/manifest.json").read_text("utf8"))["contentDigest"]
        == targets["fixtures_digest"]
    )
    for name, expected in (
        (
            "model_quantized.onnx",
            "0826f8c1ab9edf1801db86c61919d4d108e8bfc0b809ec823ad366882ff0b77d",
        ),
        ("tokenizer.json", "6710678b12670bc442b99edc952c4d996ae309a7020c1fa0096dd245c2faf790"),
    ):
        with open(".tools/bge/" + name, "rb") as file:
            assert file_digest(file, "sha256").hexdigest() == expected
    with open(".tools/qwen.gguf", "rb") as weights:
        assert file_digest(weights, "sha256").hexdigest() == targets["generation_sha256"]
    files = (
        subprocess.check_output(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"]
        )
        .decode()
        .split("\0")
    )
    sources = {
        p: digest(p)
        for p in files
        if p.endswith((".java", ".py", ".mjs", ".sql", ".yaml", ".properties", ".vue"))
        and Path(p).is_file()
    }
    state = dict(
        targets=targets,
        code=sources,
        commit=subprocess.check_output(["git", "rev-parse", "HEAD"]).decode().strip(),
    )
    path = out / "freeze.json"
    if path.exists():
        assert json.loads(path.read_text("utf8")) == state, "code changed since preflight"
    else:
        store(path, state)


def bank(kind):
    return [
        json.loads(line)
        for stage in ("m2", "m3")
        for line in Path(f"evals/{stage}-{kind}.jsonl").read_text("utf8").splitlines()
    ]


def sealed(dev):
    manifest = {r["questionId"]: r for r in bank("manifest")}
    cases = []
    for stage in ("m2", "m3"):
        for line in Path(f".sealed/{stage}.jsonl").read_text("utf8").splitlines():
            row = json.loads(line)
            meta = manifest.pop(row["questionId"])
            forms = [line] + [
                json.dumps(row, ensure_ascii=False, sort_keys=sort, separators=sep)
                for sort in (True, False)
                for sep in (None, (",", ":"))
            ]
            assert any(sha256(s.encode()).hexdigest() == meta["sha256"] for s in forms), row[
                "questionId"
            ]
            assert row["scenario"] == meta["scenario"]
            cases.append(row)
    assert not manifest and len({r["question"] for r in dev + cases}) == 60
    return cases


@contextmanager
def variant(cur, actor, key):
    if key == "Q43":
        cur.execute(
            "update travel_night set paid=380 where actor=%s and night='2026-05-13'", (actor,)
        )
    elif key == "Q44":
        cur.execute("update travel_claim set lodging=920 where actor=%s", (actor,))
    elif key == "Q45":
        cur.execute(
            "insert into travel_night values(%s,%s,'TR-03','上海','2026-05-22',300)",
            (actor[:-4], actor),
        )
    try:
        yield
    finally:
        if key == "Q43":
            cur.execute(
                "update travel_night set paid=420 where actor=%s and night='2026-05-13'", (actor,)
            )
        elif key == "Q44":
            cur.execute("update travel_claim set lodging=300 where actor=%s", (actor,))
        elif key == "Q45":
            cur.execute("delete from travel_night where actor=%s and trip='TR-03'", (actor,))


def measure(case, client, cur, space, *, ranking=None):
    key = case["questionId"]
    question = case["question"]
    group = "retrieval" if int(key[1:]) <= 40 else "tool" if int(key[1:]) <= 50 else "abstain"
    refs = case["requiredEvidence"]
    row = dict(
        id=key,
        action=case["expectedAction"],
        scenario=case["scenario"],
        group=group,
        required=refs,
        denominator=len(refs),
        matched=0,
        passed=False,
        expected=case["expectedFacts"],
        citations=[],
        failure=None,
    )
    try:
        actor = client.get("me").raise_for_status().json()["memberId"]
        assert actor == case["actor"]
        if group == "retrieval":
            dates = (
                ["2026-04-30", "2026-05-01"]
                if re.search(r"4\s*月.*5\s*月", question)
                else [case["asOf"][:10]]
            )
            embedding = vector(question, "hybrid")
            assert embedding
            top = []
            for day in dates:
                hits = search(client, question, day, embedding)
                selected = select(question, hits, ranking or "hybrid")
                if ranking == "rerank":
                    assert selected and all("rerank" in hit for hit in selected)
                top.extend(selected)
            if ranking:
                row["firstHit"] = any(matches(ref, top[0]) for ref in refs) if top else False
            row["top"] = [[h["location"]["source"][:3], h["location"]["heading"]] for h in top]
            row["matched"] = sum(any(matches(ref, h) for h in top) for ref in refs)
        with variant(cur, space + "-" + actor, key):
            start = time.monotonic()
            result = ask(client, question)
            if ranking:
                row["qaMs"] = round((time.monotonic() - start) * 1000)
        row["traceId"] = result["traceId"]
        sources = []
        for frame in result["frames"]:
            data = frame["data"]
            if frame["type"] == "citation":
                doc = client.get("evidence/" + data["evidenceId"]).raise_for_status().json()
                sources.append(doc["location"]["source"].split("-")[0])
                row["citations"].append(
                    dict(
                        source=sources[-1],
                        location=doc["location"]["heading"],
                        page=doc["location"].get("page"),
                        paragraph=doc["location"].get("paragraph"),
                        text=doc["summary"],
                    )
                )
            if frame["type"] == "business":
                rec = data["record"]
                sources.extend([rec["trip"]] + [x["claim_id"] for x in rec["claims"]])
                row["business"] = {
                    k: rec[k] for k in ("trip", "reimbursed", "remaining", "nights") if k in rec
                }
            if frame["type"] == "answer":
                row["answer"] = data["text"]
            if frame["type"] in ("error", "degraded"):
                row["failure"] = data.get("code") or data.get("reason")
        cur.execute(
            "select tool,status from tool_call where run_id=%s order by created", (result["runId"],)
        )
        calls = cur.fetchall()
        row["calls"] = calls
        row["actor"] = actor
        timeline = json.loads(
            scalar(cur, "select timeline from agent_trace where run_id=%s", result["runId"]) or "{}"
        )
        row["tokens"] = timeline.get("tokens")
        if ranking:
            row["rerankMs"] = timeline.get("durationsMs", {}).get("rerank")
            row["provider"] = timeline.get("provider")
            row["degraded"] = timeline.get("degraded", [])
        if group == "tool" and case["expectedAction"] == "tool":
            if any(status != "OK" for _, status in calls):
                row["failure"] = "tool call failed"
            if "remaining" in row.get("business", {}):
                from decimal import Decimal

                rec = row["business"]
                allowed = sum(
                    min(Decimal(str(n["paid"])), Decimal(str(n["cap"]))) for n in rec["nights"]
                )
                if Decimal(str(rec["remaining"])) != max(
                    0, allowed - Decimal(str(rec["reimbursed"]))
                ):
                    row["failure"] = "unsupported amount"
        row["sources"] = sources
        if group == "retrieval":
            row["passed"] = bool(refs) and row["matched"] == len(refs)
        else:
            row["passed"] = not row["failure"] and grade(
                case, actor, [c[0] for c in calls], row.get("answer", ""), sources
            )
        if not row["passed"] and not row["failure"]:
            row["failure"] = (
                "missing top-5 evidence"
                if group == "retrieval"
                else "action, evidence or fact mismatch"
            )
    except Exception as error:
        row.update(failure=type(error).__name__, passed=False)
    return row


def score(rows):
    retrieval = [r for r in rows if r["group"] == "retrieval"]
    assert len(rows) == 30 and len(retrieval) == 20 and len({r["id"] for r in rows}) == 30
    recall = mean(r["matched"] / r["denominator"] if r["denominator"] else 0 for r in retrieval)
    totals = [sum(r["passed"] for r in rows if r["group"] == g) for g in ("tool", "abstain")]
    return dict(
        recall=recall,
        tool=totals[0],
        abstain=totals[1],
        falseRefusals=[r["id"] for r in retrieval if "缺少依据" in r.get("answer", "")],
        failures={r["id"]: r["failure"] for r in rows if r["failure"]},
    )


def quality(out, mode, phase, cur, space, clients):
    dev = bank("dev")
    summaries = {}
    for split in (["dev", "holdout"] if phase == "holdout" else ["dev"]):
        if split == "holdout":
            faults = json.loads((out / "faults.json").read_text("utf8"))
            assert mode == faults["mode"] == "live" and faults["logScan"] == "passed"
            assert all(
                key in faults
                for key in (
                    "T10",
                    "vector",
                    "rerank",
                    "python",
                    "model",
                    "mcp",
                    "es",
                    "auth",
                    "T12",
                    "circuit",
                    "cancellation",
                )
            )
            lockfile = Path("reports/M4/m3-v1.opened")
            if lockfile.exists():
                raise RuntimeError("This holdout was already opened. Use its saved report.")
            freeze(out)
            if not __debug__:
                raise RuntimeError("Holdout requires enabled assertions")
            cases = sealed(dev)
            with lockfile.open("x") as lock:
                lock.write(str(out))
        else:
            cases = dev
        rows = []
        with (out / f"{split}.jsonl").open("x", encoding="utf8") as log:
            for case in cases:
                row = measure(case, clients[case["actor"]], cur, space)
                print(json.dumps(row, ensure_ascii=False), file=log, flush=True)
                print(split, row["id"], row["failure"], flush=True)
                rows.append(row)
        summaries[split] = score(rows)
        store(out / "quality.json", summaries)
        lines = [
            "# M4 · " + mode,
            "",
            "| 分组 | Recall@5（20题） | 工具 | 拒答 |",
            "|---|---:|---:|---:|",
        ]
        for name, s in summaries.items():
            lines.append(f'| {name} | {s["recall"]:.3f} | {s["tool"]}/5 | {s["abstain"]}/5 |')
        lines.extend(
            [
                "",
                "目标分别为 0.80、4/5、5/5。引用支持率待逐事实复核，不能按通过计。",
                "逐题判定、引用、失败原因和误拒见同目录 JSONL 与 quality.json。",
            ]
        )
        (out / "scorecard.md").write_text("\n".join(lines), "utf8")
        if split == "dev":
            assert all("traceId" in r for r in rows), "development execution incomplete"
        elif any("traceId" not in r for r in rows):
            (out/"incomplete.txt").write_text("Some requests did not yield a trace. See holdout.jsonl.","utf8")


def percentile(values, p):
    return sorted(values)[math.ceil(len(values) * p) - 1] if values else None


def sample(client, q):
    start = time.monotonic()
    try:
        cv = client.post("conversations").raise_for_status().json()["conversationId"]
        start = time.monotonic()
        result = ask(client, q, cv)
        types = [f["type"] for f in result["frames"]]
        ok = "done" in types and "degraded" not in types and "citation" in types
        if q == TRAVEL:
            ok = ok and "620 元" in str(result)
        return dict(
            ms=round((time.monotonic() - start) * 1000), ok=ok, run=result["runId"], events=types
        )
    except Exception as exc:
        return dict(ms=round((time.monotonic() - start) * 1000), ok=False, error=type(exc).__name__)


def load(out, client, cur, data):
    assert (
        int(env["MODEL_MAX_CALLS"]) >= 280 and env["MODEL_BASE_URL"] == "http://127.0.0.1:18181/v1"
    )
    for name, q in (("simple", QUESTION), ("tools", TRAVEL)):
        for concurrency in (1, 5):
            print("load", name, concurrency, flush=True)
            # Allow any circuit opened in the previous group to recover.
            if data["groups"]:
                time.sleep(11)
            with ThreadPoolExecutor(concurrency) as pool:
                warm = list(pool.map(lambda _: sample(client, q), range(5)))
                rows = []
                for r in pool.map(lambda _: sample(client, q), range(50)):
                    if "run" in r:
                        trace = scalar(
                            cur, "select timeline from agent_trace where run_id=%s", r["run"]
                        )
                        r["tokens"] = json.loads(trace or "{}").get("tokens")
                    r["rss"] = process_rss()
                    r["systemCpu"] = psutil.cpu_percent()
                    rows.append(r)
                    with (out / "requests.jsonl").open("a", encoding="utf8") as log:
                        print(json.dumps(dict(name=name, concurrency=concurrency, **r)), file=log)
            times = [r["ms"] for r in rows if r["ok"]]
            data["groups"].append(
                dict(
                    name=name,
                    concurrency=concurrency,
                    warmup=warm,
                    requests=rows,
                    p50=percentile(times, 0.5),
                    p95=percentile(times, 0.95),
                    errorRate=1 - len(times) / len(rows),
                    tokens={
                        field: sum((r.get("tokens") or {}).get(field, 0) for r in rows)
                        for field in ("prompt_tokens", "completion_tokens")
                    },
                    tokenSamples=sum(bool(r.get("tokens")) for r in rows),
                    errors=len(rows) - len(times),
                    n=len(rows),
                )
            )
            store(out / "load.json", data)


def process_rss():
    total = 0
    for child in psutil.Process().children(recursive=True):
        try:
            total += child.memory_info().rss
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return total


def evaluate(out, mode, phase):
    freeze(out)
    data = dict(
        mode=mode,
        cpu=os.getenv("PROCESSOR_IDENTIFIER"),
        cores=os.cpu_count(),
        ram=psutil.virtual_memory().total,
        cost=None,
        builds=[],
        groups=[],
    )
    for iteration in range(3 if mode == "live" else 1):
        space = "test" + secrets.token_hex(6)
        with ExitStack() as stack:
            if mode == "live":
                model(stack)

            def configure(commands):
                commands["worker"][1]["DF_PROCESS_MODEL"] = (
                    env["MODEL_BASE_URL"] if mode == "live" else ""
                )

            accounts, *_ = stack.enter_context(
                services(space, mode, strategy="hybrid", configure=configure)
            )
            clients = {n: stack.enter_context(closing(member(accounts, n))) for n in accounts}
            cur = stack.enter_context(stack.enter_context(database()).cursor())
            start = time.monotonic()
            psutil.cpu_percent()
            build = dict(space=space, files=[], rss=[], cpu=[])
            data["builds"].append(build)
            for n in range(1, 9):
                key = f"D{n:02d}"
                try:
                    row = upload(clients["A-admin"], key)
                    pages = scalar(
                        cur, "select pages from document_version where id=%s", row["versionId"]
                    )
                    build["files"].append([key, pages, row["traceId"]])
                except Exception as exc:
                    build["failure"] = [key, type(exc).__name__]
                    raise
                finally:
                    build["seconds"] = round(time.monotonic() - start, 3)
                    build["rss"].append(process_rss())
                    build["cpu"].append(psutil.cpu_percent())
                    store(out / "load.json", data)
            if iteration == 0:
                quality(out, mode, phase, cur, space, clients)
                if mode == "live":
                    load(out, clients["A-001"], cur, data)
                (out / "evaluation").mkdir(exist_ok=True)
                snapshot(cur, space, out / "evaluation")

    from evals.report import write_card

    write_card(out)
    if (out/"incomplete.txt").exists():
        raise RuntimeError("incomplete evaluation")
