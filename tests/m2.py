"""Run from repo root after M1 verification. Never reads sealed questions."""

import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from contextlib import ExitStack, closing
from uuid import uuid4

from scripts.services import services, stop_child
from tests.support import member, load_fixture, wait_job
from tests.m1 import events
from ai.shared.retrieval import vector


def upload(client, key, stage="PUBLISHED", **fields):
    job = load_fixture(client, key, metadata=True, **fields).raise_for_status().json()
    result = wait_job(client, job["jobId"], stage)
    print(key, result["stage"], result.get("reason", ""), flush=True)
    return result


def search(client, query, date="2026-06-15", embedding=""):
    body = {"query": query, "asOf": date, "embedding": embedding}
    return client.post("retrieval", json=body).raise_for_status().json()


def ask(client, question):
    cv = client.post("conversations").raise_for_status().json()["conversationId"]
    run = (
        client.post(
            f"conversations/{cv}/runs",
            json={"question": question},
            headers={"Idempotency-Key": str(uuid4())},
        )
        .raise_for_status()
        .json()
    )
    frames = events(client, run["runId"])
    assert frames[-1]["type"] == "done", frames
    eid = next(f["data"]["evidenceId"] for f in frames if f["type"] == "citation")
    doc = client.get("evidence/" + eid).raise_for_status().json()
    print(question, doc["location"]["heading"], doc["summary"][:60], flush=True)
    return doc


def main():
    space = "test" + secrets.token_hex(6)
    assert space.startswith("test") and len(space) == 16
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("reports/M2") / space
    out.mkdir(parents=True, exist_ok=True)
    print(out, flush=True)
    with services(space, "mock", ocr=False, strategy="bm25") as (accounts, *_), closing(
        member(accounts, "A-admin")
    ) as admin:
        pending = upload(admin, "D06", "NEEDS_REVIEW")
        first = upload(admin, "D01")
        from scripts.reindex import rebuild

        url = "documents/" + first["documentId"] + "/vectors"
        chunk = admin.post(url, json={}).raise_for_status().json()[0]
        chunk["embedding"] = "bad-dimension"
        assert admin.post(url, json={"updates": [chunk]}).status_code == 400
        batches = rebuild(admin, first["documentId"])
        assert next(batches) == 8
        assert search(admin, "不跨晚冲抵")
        assert sum(rebuild(admin, first["documentId"])) > 0
        assert not list(rebuild(admin, first["documentId"]))
    with ExitStack() as stack:
        if not Path(".tools/qwen.gguf").exists():
            raise RuntimeError("M2 agent acceptance needs local Qwen")
        model = subprocess.Popen(["node", "scripts/local-model.mjs"], stdout=subprocess.PIPE)
        stack.callback(stop_child, model)
        assert b"ready" in model.stdout.readline()
        os.environ["DF_PROCESS_MODEL"] = "http://127.0.0.1:18181/v1"
        accounts, worker, _, _ = stack.enter_context(services(space, "mock", strategy="hybrid"))
        admin, user, limited, other = [
            stack.enter_context(closing(member(accounts, name)))
            for name in ("A-admin", "A-001", "A-002", "B-001")
        ]
        admin.post("jobs/" + pending["jobId"] + "/retry").raise_for_status()
        wait_job(admin, pending["jobId"])
        docs = {
            key: upload(admin, key)
            for key in ("D01", "D02", "D03", "D04", "D05", "D06", "D07", "D08")
        }
        for key in ("X02", "X03"):
            job = upload(admin, key, "NEEDS_REVIEW")
            url = "jobs/" + job["jobId"] + "/retry"
            assert user.post(url).status_code == 403
            assert admin.post(url).status_code == 202
            wait_job(admin, job["jobId"], "NEEDS_REVIEW")
        query = "上海二档住宿限额"
        embedding = vector(query, "hybrid")
        assert embedding
        assert not search(limited, query, embedding=embedding)
        assert not search(other, query, embedding=embedding)
        for date, fee in [("2026-04-30", "450"), ("2026-05-01", "500")]:
            hits = search(user, query, date, embedding)
            cells = [h for h in hits if h["location"]["heading"] == "限额!C4"]
            assert len(cells) == 1 and cells[0]["location"]["value"] == fee, cells
            assert any(h.get("vectorRank") for h in hits)
        for q, expected in [
            ("P6 对应什么档位", "二档"),
            ("报销时须附住宿发票和入住明细吗", "入住明细"),
            ("2026-04-30 上海二档住宿限额", "450"),
            ("2026-05-01 上海二档住宿限额", "500"),
        ]:
            doc = ask(user, q)
            assert expected in doc["summary"], doc
            if expected == "入住明细":
                assert doc["location"]["boxes"] and doc["location"]["page"] == 2
        table = next(h for h in search(user, "杭州 市内交通") if "杭州 60" in h["text"])
        assert "元/天" in table["text"]
        print("D07", table["location"]["quality"], flush=True)
        subprocess.run(
            ["node", "web/tests/m2.mjs", str(out)],
            check=True,
            env={**os.environ, "DF_TEST_ACCOUNTS": json.dumps(accounts)},
        )
        from evals.compare import compare
        from evals.anchors import verify

        verify(out)
        compare(user, out)
        for key in ("D11", "D12"):
            upload(admin, key)
        for question, expected in (
            ("上海住宿限额", "档位"),
            ("2026年5月12日海川市二档住宿限额", "冲突"),
        ):
            cv = user.post("conversations").raise_for_status().json()["conversationId"]
            run = (
                user.post(
                    f"conversations/{cv}/runs",
                    json={"question": question},
                    headers={"Idempotency-Key": str(uuid4())},
                )
                .raise_for_status()
                .json()
            )
            frames = events(user, run["runId"])
            assert expected in str(frames), frames
        old = docs["D01"]
        failed = upload(admin, "X03", "NEEDS_REVIEW", documentId=old["documentId"])
        assert failed["publishedVersion"] == old["publishedVersion"]
        assert any(
            h["version"] == old["publishedVersion"] for h in search(user, "超额部分不跨晚冲抵")
        )
        admin.put(
            f"documents/{old['documentId']}/acl/A-001", json={"read": False}
        ).raise_for_status()
        assert not any(
            h["version"] == old["publishedVersion"]
            for h in search(user, "超额部分不跨晚冲抵", embedding=embedding)
        )
        (out / "versions.json").write_text(
            json.dumps(
                dict(
                    space=space,
                    old=old,
                    failed=failed,
                    dates={"2026-04-30": 450, "2026-05-01": 500},
                    conflict="abstained",
                    revoked=True,
                ),
                ensure_ascii=False,
                indent=2,
            ),
            "utf8",
        )
        print("M2 checks passed")


if __name__ == "__main__":
    main()
