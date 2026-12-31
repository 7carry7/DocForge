"""Regression for concurrent evidence writes and ACL revocation, no external LLM."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from pathlib import Path
import secrets
import sys
import time

from evals.scheduling import psutil, process_rss
from scripts.services import services
from tests.m1 import store
from tests.m2 import upload
from tests.m4 import ask, brief, database, scalar, TRAVEL, QUESTION
from tests.support import member


def main(out):
    out.mkdir(parents=True, exist_ok=False)
    space = "test" + secrets.token_hex(6)
    report = dict(space=space, files=[], runs=[])

    def configure(commands):
        commands["worker"][1]["DF_PROCESS_MODEL"] = ""

    def check_logs(folder, credentials):
        log = (folder / "java").read_bytes()
        report["lockErrors"] = log.count(b"CannotAcquireLockException")
        store(out / "regression.json", report)
        assert not report["lockErrors"]

    with ExitStack() as stack:
        accounts, *_ = stack.enter_context(
            services(space, "mock", strategy="hybrid", configure=configure, inspect_logs=check_logs)
        )
        admin, user = [
            stack.enter_context(closing(member(accounts, k))) for k in ("A-admin", "A-001")
        ]
        cur = stack.enter_context(stack.enter_context(database()).cursor())
        start = time.monotonic()
        psutil.cpu_percent()
        docs = {}
        for n in range(1, 9):
            key = f"D{n:02d}"
            try:
                row = docs[key] = upload(admin, key)
                pages = scalar(
                    cur, "select pages from document_version where id=%s", row["versionId"]
                )
                report["files"].append(
                    [key, pages, row["traceId"], process_rss(), psutil.cpu_percent()]
                )
            except Exception as exc:
                report["failure"] = [key, type(exc).__name__]
                raise
            finally:
                report["seconds"] = round(time.monotonic() - start, 3)
                store(out / "regression.json", report)
        grade = "5 月 P7 去广州住宿每晚最多报多少？"
        dates = "4 月底到 5 月初，上海二档限额提高多少？"

        def query(q):
            run = ask(user, q)
            events = brief(run)
            answer = next((f["data"]["text"] for f in run["frames"] if f["type"] == "answer"), "")
            return dict(**events, query=q, run=run["runId"], answer=answer)

        queries = [TRAVEL] * 30 + [TRAVEL, QUESTION, grade, TRAVEL, dates] * 6
        with ThreadPoolExecutor(5) as pool:
            for row in pool.map(query, queries):
                report["runs"].append(row)
                store(out / "regression.json", report)
        for row in report["runs"]:
            q = row["query"]
            assert not row["reasons"] and "done" in row["events"], row
            assert (
                row["events"].count("citation") >= {TRAVEL: 3, QUESTION: 1, grade: 2, dates: 2}[q]
            ), row
            assert {TRAVEL: "620 元", QUESTION: "不跨晚冲抵", grade: "660 元", dates: "提高 50 元"}[
                q
            ] in row["answer"], row
        admin.put(
            f"documents/{docs['D05']['documentId']}/acl/A-001", json={"read": False}
        ).raise_for_status()
        previous = next(r["run"] for r in report["runs"] if r["query"] == grade)
        report["replay"] = user.get("runs/" + previous + "/events").status_code
        report["revoked"] = query(grade)
        assert report["replay"] == 404 and "citation" not in report["revoked"]["events"]
        assert "缺少依据" in report["revoked"]["answer"]
    print(
        "60 concurrent requests checked, replay",
        report["replay"],
        "lock errors",
        report["lockErrors"],
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
