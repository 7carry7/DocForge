"""End-to-end M1 checks on a fresh tenant pair. Only application APIs create business data."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from uuid import uuid4

import httpx
import pymysql

from ai.worker.build import digest
from ai.tests.test_contracts import validator
from scripts.services import services, env, COMPOSE
from tests.support import load_fixture, member, wait_job


def events(client, run, after=0):
    result = client.get("runs/" + run + "/events", headers={"Last-Event-ID": str(after)})
    result.raise_for_status()
    frames = [json.loads(line[5:]) for line in result.text.splitlines() if line.startswith("data:")]
    for i, frame in enumerate(frames, after + 1):
        validator("sse." + frame["type"]).validate(frame)
        assert frame["seq"] == i and frame["runId"] == run
    return frames


def store(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf8")


def uploads(admin, employee, other, space):
    def query(sql, args):
        with pymysql.connect(
            host="127.0.0.1",
            port=13306,
            user="docforge",
            password=env["DF_PASSWORD"],
            database="docforge_test",
            connect_timeout=5,
        ) as db, db.cursor() as cur:
            cur.execute(sql, args)
            return cur.fetchone()[0]

    assert load_fixture(employee, "D01").status_code == 403
    assert load_fixture(admin, "X01").status_code == 400
    for size, status in [(0, 400), (25 * 1024 * 1024 + 1, 413)]:
        r = admin.post(
            "documents",
            files={"file": ("bad.pdf", b"" if not size else b"%PDF-" + b"x" * (size - 5))},
            headers={"Idempotency-Key": str(uuid4())},
        )
        assert r.status_code == status, r.status_code
    assert load_fixture(admin, "D09", knowledgeBaseId="nonexistent").status_code == 404
    assert not query(
        """select count(*) from outbox_event o join build_job j on j.id=o.job
        join document_version v on j.version_id=v.id where v.object_key like %s and v.original_name like 'D09%%'""",
        (space + "/%",),
    )
    assert query("select count(*) from object_cleanup where object_key like %s", (space + "/%",)) > 0
    with ThreadPoolExecutor(max_workers=4) as pool:
        # First concurrent access in tenant B and duplicate upload in tenant A.
        pending = [pool.submit(load_fixture, client, "D01") for client in [admin, admin, other, other]]
        tasks = [p.result().raise_for_status().json() for p in pending]
    assert tasks[0]["jobId"] == tasks[1]["jobId"] != tasks[2]["jobId"] == tasks[3]["jobId"]
    assert query("select count(*) from knowledge_base where tenant_id=%s", (space + "-B",)) == 1
    key = str(uuid4())
    assert load_fixture(admin, "D01", key).status_code == 202
    assert load_fixture(admin, "D09", key).status_code == 409
    for file in ("D06", "X02"):
        j = load_fixture(admin, file).raise_for_status().json()
        row = wait_job(admin, j["jobId"], "NEEDS_REVIEW")
        assert row["publishedVersion"] is None and file in row["reason"] and "第 1 页" in row["reason"]
    return {
        "crossTenantDuplicate": False,
        "rollback": True,
        "invalidInputs": [400, 400, 413],
        "review": ["D06", "X02"],
    }


def outage(admin, worker, doc):
    # Use only the dedicated Compose broker. No direct DB writes, no manual ES documents.
    subprocess.run(COMPOSE + ["stop", "rabbitmq"], check=True, timeout=50)
    try:
        queued = load_fixture(admin, "D09", audience="all").raise_for_status().json()
        assert queued["stage"] == "QUEUED"
        candidate = load_fixture(admin, "D02", documentId=doc).raise_for_status().json()
        job = candidate["jobId"]
        info = {"jobId": job, "versionId": candidate["versionId"]}
        with httpx.Client(
            base_url=f"http://127.0.0.1:8080/internal/jobs/{job}/",
            headers={"Authorization": "Bearer " + worker},
            trust_env=False,
            timeout=25,
        ) as client:
            lease = client.post("claim", json=info).raise_for_status().json()
            url = lease["fileGrant"]
            assert httpx.get(url.split("?")[0], trust_env=False).status_code == 403
            assert client.post("claim", json=info).status_code == 409
            info["attemptId"] = lease["attemptId"]
            assert client.post("claim", json=info).status_code == 200
            assert (
                client.post(
                    "progress", json={**info, "attemptId": "old", "stage": "CHUNKING", "progress": 30}
                ).status_code
                == 409
            )
            for stage, progress in (("CHUNKING", 30), ("VALIDATING", 50), ("INDEXING", 70)):
                client.post(
                    "progress", json={**info, "stage": stage, "progress": progress, "pages": 3}
                ).raise_for_status()
            chunk = {
                "chunkId": digest("batch"),
                "text": "合成测试条款",
                "location": {"page": 1, "heading": "测试"},
            }

            def send(item):
                chunks = [item]
                return client.put(
                    "batches/0",
                    json={
                        **info,
                        "chunks": chunks,
                        "digest": digest(json.dumps(chunks, ensure_ascii=False, separators=(",", ":"))),
                    },
                )

            assert send({**chunk, "invalid_field": "rejected by strict mapping"}).status_code == 503
            assert send(chunk).status_code == send(chunk).status_code == 200
            assert send({**chunk, "text": "同批不同内容"}).status_code == 409
            ids = [chunk["chunkId"], digest("missing")]
            assert (
                client.post(
                    "complete", json={**info, "chunkIds": ids, "digest": digest(",".join(ids))}
                ).status_code
                == 409
            )
            client.post(
                "progress", json={**info, "stage": "FAILED", "progress": 70, "reason": "测试缺批"}
            ).raise_for_status()
            assert client.post("complete", json={**info, "chunkIds": [chunk["chunkId"]],
                                                  "digest": digest(chunk["chunkId"])}).status_code == 409
            row = admin.get("jobs/" + job).json()
            assert row["publishedVersion"] and row["publishedVersion"] != row["versionId"]
    finally:
        subprocess.run(COMPOSE + ["start", "rabbitmq"], check=True, timeout=60)
    return wait_job(admin, queued["jobId"])


def verify(out, mode):
    space = "test" + secrets.token_hex(6)
    model = env.get("GENERATION_MODEL") if mode == "live" else "mock"
    if mode == "live" and not (
        model and env.get("MODEL_BASE_URL") and int(env.get("MODEL_MAX_CALLS", 0)) >= 1
    ):
        raise RuntimeError("Missing live model configuration or call budget")
    baseline = {"space": space, "model": model, "mode": mode, "mcp": "not wired in M1"}
    with services(space, mode, ocr=False, strategy="bm25") as (accounts, worker, api, running), ExitStack() as stack:
        print("browser T01", flush=True)
        browser_env = {k: v for k, v in os.environ.items() if not k.startswith(("DF_", "MODEL_"))}
        subprocess.run(
            ["node", "web/tests/m1.mjs", str(out)],
            check=True,
            timeout=220,
            env={**browser_env, "DF_TEST_ACCOUNTS": json.dumps(accounts)},
        )
        browser = json.loads((out / "browser.json").read_text("utf8"))
        admin, a, limited, b_admin, b = [
            stack.enter_context(closing(member(accounts, name))) for name in accounts
        ]
        doc = browser["job"]["documentId"]
        run = browser["run"]["runId"]
        cv = browser["conversation"]
        frames = events(a, run)
        assert [f["type"] for f in frames] == ["progress", "citation", "answer", "done"], frames
        assert events(a, run, 1) == frames[1:] and events(a, run, len(frames)) == []
        evidence = frames[1]["data"]["evidenceId"]
        source = a.get("evidence/" + evidence).raise_for_status().json()
        assert source["location"]["page"] == 3 and "第8条" in source["location"]["heading"]
        assert "限额" in frames[2]["data"]["text"] and "超额" in frames[2]["data"]["text"]
        baseline["T01"] = {
            **browser["run"],
            "expected": "D01 p3.8",
            "actual": source["location"],
            "answer": frames[2]["data"]["text"],
            "screenshot": "T01-page3.png",
        }
        print("T03", flush=True)
        key = {"Idempotency-Key": str(uuid4())}
        body = {"question": "公司每年报销多少宠物医疗费？"}
        path = f"conversations/{cv}/runs"
        result = a.post(path, json=body, headers=key).raise_for_status().json()
        assert a.post(path, json=body, headers=key).json() == result
        assert a.post(path, json={"question": "其他内容"}, headers=key).status_code == 409
        refusal = events(a, result["runId"])
        assert [f["type"] for f in refusal] == ["progress", "answer", "done"], refusal
        assert "缺少依据" in refusal[1]["data"]["text"]
        baseline["T03"] = {**result, "answer": refusal[1]["data"]["text"], "expected": "no evidence"}
        store(out / "T01-T03.json", baseline)
        print("upload and lease checks", flush=True)
        baseline["build"] = uploads(admin, a, b_admin, space)
        public = outage(admin, worker, doc)
        wait_job(b_admin, load_fixture(b_admin, "D10").raise_for_status().json()["jobId"])
        assert limited.get("documents").json()["documentIds"] == [public["documentId"]]
        assert doc not in b.get("documents").json()["documentIds"]
        assert limited.get("jobs/" + browser["job"]["jobId"]).status_code == 404
        assert "乙公司" not in a.get("documents").text
        print("T02", flush=True)
        probe = (
            a.post(path, json={"question": "B-ONLY-91"}, headers={"Idempotency-Key": str(uuid4())})
            .raise_for_status()
            .json()
        )
        checked = events(a, probe["runId"])
        assert [item["type"] for item in checked] == ["progress", "answer", "done"], checked
        assert "缺少依据" in checked[1]["data"]["text"]
        denied = {}
        targets = [
            "jobs/" + browser["job"]["jobId"],
            "evidence/" + evidence,
            "evidence/" + evidence + "/pdf",
            "runs/" + run + "/events",
            "conversations/" + cv,
        ]
        for target in targets:
            response = b.get(target)
            assert response.status_code == 404 and "限额" not in response.text, (
                target,
                response.status_code,
            )
            denied["B/" + target] = 404
        assert b.post(path, headers=key, json=body).status_code == 404
        admin.put(f"documents/{doc}/acl/A-001", json={"read": False}).raise_for_status()
        for target in targets[:-1]:
            response = a.get(target)
            assert response.status_code == 404, target
            denied["revoked/" + target] = 404
        history = a.get("conversations/" + cv)
        assert "限额" not in history.text and history.json()[0]["restricted"]
        assert doc not in a.get("documents").json()["documentIds"]
        baseline["T02"] = {
            "denied": denied,
            "historyRedacted": True,
            "traceId": browser["run"]["traceId"],
        }
        store(out / "denied.json", denied)
        store(out / "T01-T03.json", baseline)
        print("T01-T03 passed", flush=True)


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    folder.mkdir(exist_ok=True, parents=True)
    verify(folder, sys.argv[2])
