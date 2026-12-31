"""Live M4-06 A/B workload. No evaluation bank or holdout access."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from pathlib import Path
import json
import secrets
import sys
import time
import platform
import subprocess

sys.path.append(str(Path(".tools/m4").resolve()))
import psutil
from dotenv import dotenv_values

from evals.m4 import digest, percentile, process_rss
from scripts.services import env, services
from tests.m2 import upload
from tests.m1 import store
from tests.m4 import ask, database, scalar, QUESTION, TRAVEL, brief
from tests.support import member


def sample(client, q):
    start = time.monotonic()
    row = dict(query=q)
    try:
        cv = client.post("conversations").raise_for_status().json()["conversationId"]
        start = time.monotonic()
        r = ask(client, q, cv)
        row.update(brief(r), run=r["runId"])
        answer = next((f["data"]["text"] for f in r["frames"] if f["type"] == "answer"), "")
        row["answer"] = answer
        row["correct"] = (
            (
                "620 元" in answer and "business" in row["events"]
                if q == TRAVEL
                else "不跨晚冲抵" in answer
            )
            and "done" in row["events"]
            and "citation" in row["events"]
        )
    except Exception as exc:
        row.update(
            correct=False,
            error=type(exc).__name__,
            status=getattr(getattr(exc, "response", None), "status_code", None),
        )
    row["ms"] = round(1000 * (time.monotonic() - start))
    return row


def run(out, build_only=False):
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
        MODEL_MAX_CALLS="270",
        MODEL_TIMEOUT="45",
        MODEL_MAX_INPUT="2048",
    )
    flag = out / "fault"
    flag.write_text("")

    def configure(commands):
        commands["worker"][1]["DF_PROCESS_MODEL"] = ""
        commands["api"][0][3] = "tests.failover_api:app"
        commands["api"][1]["TEST_FAULT"] = str(flag.resolve())

    space = "test" + secrets.token_hex(6)
    data = dict(
        space=space,
        groups=[],
        hardware=[platform.processor(), psutil.cpu_count(), psutil.virtual_memory().total],
        git=subprocess.check_output(["git", "rev-parse", "HEAD"]).decode().strip(),
        code={
            str(p): digest(p)
            for p in [
                *Path("ai/api").glob("*.py"),
                Path(__file__).relative_to(Path.cwd()),
                Path("fixtures/generated/manifest.json"),
                Path("tests/failover_api.py"),
            ]
        },
    )
    with ExitStack() as stack:
        accounts, *_ = stack.enter_context(
            services(space, "live", strategy="hybrid", configure=configure)
        )
        admin, user = [
            stack.enter_context(closing(member(accounts, k))) for k in ("A-admin", "A-001")
        ]
        cur = stack.enter_context(stack.enter_context(database()).cursor())
        start = time.monotonic()
        psutil.cpu_percent()
        build = data["build"] = dict(files=[])
        for n in range(1, 9):
            doc = f"D{n:02d}"
            try:
                row = upload(admin, doc)
                pages = scalar(
                    cur, "select pages from document_version where id=%s", row["versionId"]
                )
                build["files"].append(
                    [doc, pages, row["traceId"], process_rss(), psutil.cpu_percent()]
                )
            except Exception as e:
                build["failure"] = [doc, type(e).__name__]
                raise
            finally:
                build["seconds"] = round(time.monotonic() - start, 3)
                store(out / "load.json", data)
        if build_only:
            return
        for name, c in [
            ("simple", 1),
            ("simple", 5),
            ("tools", 1),
            ("tools", 5),
            ("mixed", 5),
            ("backup", 5),
        ]:
            if data["groups"]:
                time.sleep(11)
            print(name, c, flush=True)
            local = name == "backup"
            flag.write_text("deepseek" if local else "")

            def send(i):
                return sample(
                    user, TRAVEL if name == "tools" or (name == "mixed" and i % 2) else QUESTION
                )

            with ThreadPoolExecutor(c) as pool:
                warm = list(pool.map(send, range(5)))
                start = time.monotonic()
                rows = []
                for r in pool.map(send, range(20 if name in ("mixed", "backup") else 50)):
                    r.update(cpu=psutil.cpu_percent(), rss=process_rss())
                    if "run" in r:
                        r["timeline"] = json.loads(
                            scalar(
                                cur, "select timeline from agent_trace where run_id=%s", r["run"]
                            )
                            or "{}"
                        )
                    r["ok"] = (
                        r["correct"]
                        and r["reasons"] == (["LOCAL_MODEL"] if local else [])
                        and r["timeline"].get("provider") == ("ollama" if local else "deepseek")
                    )
                    rows.append(r)
                    with (out / "requests.jsonl").open("a", encoding="utf8") as f:
                        print(json.dumps(dict(name=name, c=c, **r), ensure_ascii=False), file=f)
                elapsed = time.monotonic() - start
            ms = [r["ms"] for r in rows if r["ok"]]
            tokens = [r.get("timeline", {}).get("tokens", {}) for r in rows]
            group = dict(
                name=name,
                c=c,
                n=len(rows),
                success=len(ms),
                correct=sum(r["correct"] for r in rows),
                p50=percentile(ms, 0.5),
                p95=percentile(ms, 0.95),
                rps=round(len(ms) / elapsed, 3),
                seconds=round(elapsed, 3),
                tokens=[
                    sum(t.get(k, 0) for t in tokens) for k in ("prompt_tokens", "completion_tokens")
                ],
            )
            print(group, flush=True)
            data["groups"].append(dict(**group, warm=warm))
            store(out / "load.json", data)


if __name__ == "__main__":
    run(Path(sys.argv[1]), len(sys.argv) > 2 and sys.argv[2] == "build")
