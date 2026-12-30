"""Isolated local travel acceptance. No sealed question files are opened."""

from contextlib import ExitStack, closing
from pathlib import Path
import json
import os
import secrets
import subprocess
import sys
from uuid import uuid4

import httpx
import pymysql
from scripts.services import services, env, stop_child
from tests.m2 import upload
from tests.m1 import events
from tests.support import member
from evals.score import grade
from ai.api.tools import TravelClient, Missing


def main(out, mode):
    space = "test" + secrets.token_hex(6)
    out.mkdir(parents=True, exist_ok=True)
    with ExitStack() as stack:
        if mode in ("live", "baseline"):
            model = subprocess.Popen(["node", "scripts/local-model.mjs"], stdout=subprocess.PIPE)
            stack.callback(stop_child, model)
            assert b"ready" in model.stdout.readline()
            env.update(
                MODEL_BASE_URL="http://127.0.0.1:18181/v1",
                GENERATION_MODEL="Qwen2.5-1.5B-Instruct-Q4_K_M",
                MODEL_MAX_INPUT="2048",
                MODEL_MAX_CALLS="100",
                MODEL_TIMEOUT="45",
                MODEL_API_KEY="",
            )
        if mode == "baseline":
            from tests.m1 import verify

            return verify(out, "live")
        accounts, _, api, _ = stack.enter_context(services(space, mode, strategy="hybrid"))
        admin, user = [
            stack.enter_context(closing(member(accounts, name))) for name in ("A-admin", "A-001")
        ]
        db = stack.enter_context(
            pymysql.connect(
                host="127.0.0.1",
                port=13306,
                user="docforge",
                password=env["DF_PASSWORD"],
                database="docforge_test",
                autocommit=True,
            )
        )
        cur = stack.enter_context(db.cursor())
        tenant, actor = space + "-A", space + "-A-001"
        for key in ("D01", "D02", "D03", "D04", "D05"):
            upload(admin, key)
        trace, audit, dev = [
            stack.enter_context((out / f"{name}.jsonl").open("w", encoding="utf8"))
            for name in ("agent-traces", "tool-audit", "development")
        ]

        def write(file, **row):
            print(json.dumps(row, ensure_ascii=False), file=file, flush=True)

        cv = user.post("conversations").raise_for_status().json()["conversationId"]

        def ask(key, q):
            run = (
                user.post(
                    f"conversations/{cv}/runs",
                    json={"question": q},
                    headers={"Idempotency-Key": str(uuid4())},
                )
                .raise_for_status()
                .json()["runId"]
            )
            frames = events(user, run)
            cur.execute("select timeline from agent_trace where run_id=%s", (run,))
            row = cur.fetchone()
            assert row, (key, frames)
            tl = json.loads(row[0])
            print(key, tl, flush=True)
            if mode == "live" and tl["route"] in ("estimate", "records"):
                assert tl.get("modelPlan") in ("records", "policy+records>estimate"), tl
            write(trace, key=key, **tl)
            cur.execute(
                "select tool,status from tool_call where run_id=%s order by created", (run,)
            )
            calls = cur.fetchall()
            for name, status in calls:
                write(audit, key=key, tool=name, status=status)
            assert frames[-1]["type"] == "done" and not any(
                f["type"] == "degraded" for f in frames
            ), frames
            text = next(f["data"]["text"] for f in frames if f["type"] == "answer")
            sources = []
            for f in frames:
                if f["type"] == "citation":
                    doc = user.get("evidence/" + f["data"]["evidenceId"]).raise_for_status().json()
                    location = doc["location"]
                    source = location["source"].split("-")[0]
                    if source in ("D01", "D02"):
                        assert (
                            location["page"] == {"D01": 3, "D02": 2}[source]
                            and "第8条" in doc["summary"]
                        )
                    if source in ("D03", "D04"):
                        assert location["heading"] == "限额!C4"
                    if source == "D05":
                        assert location["paragraph"] == 2 and "第二节" in location["heading"]
                    sources.append(source)
                if f["type"] == "business":
                    rec = f["data"]["record"]
                    if "remaining" in rec:
                        from decimal import Decimal

                        allowed = sum(
                            min(Decimal(str(n["paid"])), Decimal(str(n["cap"])))
                            for n in rec["nights"]
                        )
                        assert Decimal(str(rec["remaining"])) == max(
                            0, allowed - Decimal(str(rec["reimbursed"]))
                        )
                    sources.extend([rec["trip"]] + [x["claim_id"] for x in rec["claims"]])
            print(text, sources, flush=True)
            if tl["route"] == "estimate":
                t = tl["stages"]
                assert max(t["policyStart"], t["recordsStart"]) < min(
                    t["policyEnd"], t["recordsEnd"]
                )
                if "estimateStart" in t:
                    assert t["estimateStart"] >= max(t["policyEnd"], t["recordsEnd"])
            return text, sources, [x[0] for x in calls]

        assert not ask("hello", "你好")[2]
        assert httpx.post(
            "http://127.0.0.1:8080/mcp",
            headers={"Accept": "application/json, text/event-stream"},
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
            trust_env=False,
        ).status_code in (
            401,
            403,
        )
        cases = [json.loads(s) for s in Path("evals/m3-dev.jsonl").read_text("utf8").splitlines()]

        def check(case):
            key = case["questionId"]
            text, sources, tools = ask(key, case["question"])
            ok = grade(case, user.get("me").json()["memberId"], tools, text, sources)
            write(dev, key=key, text=text, sources=sources, passed=ok)
            assert ok, key

        check(cases[0])
        check(cases[1])
        cur.execute(
            "update travel_night set paid=380 where actor=%s and night='2026-05-13'", (actor,)
        )
        check(cases[2])
        cur.execute(
            "update travel_night set paid=420 where actor=%s and night='2026-05-13'", (actor,)
        )
        cur.execute("update travel_claim set lodging=920 where actor=%s", (actor,))
        check(cases[3])
        cur.execute("update travel_claim set lodging=300 where actor=%s", (actor,))
        cur.execute(
            "insert into travel_night values(%s,%s,'TR-03','上海','2026-05-22',300)",
            (tenant, actor),
        )
        check(cases[4])
        assert "620 元" in ask("followup", "TR-01")[0]
        cur.execute("delete from travel_night where actor=%s and trip='TR-03'", (actor,))
        cur.execute(
            "update lodging_rule set ends='2026-05-12' where tenant_id=%s and rule_id='R-NEW'",
            (tenant,),
        )
        text = ask("missing", cases[1]["question"])[0]
        assert "无法试算" in text and "元" not in text
        cur.execute(
            "update lodging_rule set ends=null where tenant_id=%s and rule_id='R-NEW'", (tenant,)
        )
        cur.execute(
            "update lodging_rule set ends='2026-05-14' where tenant_id=%s and rule_id='R-OLD'",
            (tenant,),
        )
        assert "无法试算" in ask("overlap", cases[1]["question"])[0]
        cur.execute(
            "update lodging_rule set ends='2026-05-01' where tenant_id=%s and rule_id='R-OLD'",
            (tenant,),
        )
        for trip, night, amount in [("TR-04", "2026-04-30", 450), ("TR-05", "2026-05-01", 500)]:
            cur.execute(
                "insert into travel_night values(%s,%s,%s,'上海',%s,600)",
                (tenant, actor, trip, night),
            )
            assert f"{amount} 元" in ask(night, f"{night}上海还能报多少")[0]
            cur.execute("delete from travel_night where actor=%s and trip=%s", (actor, trip))
        for case in cases[5:]:
            check(case)
        subprocess.run(
            ["node", "web/tests/m3.mjs", str(out)],
            check=True,
            env={**os.environ, "DF_TEST_ACCOUNTS": json.dumps(accounts)},
        )
        run, token, tid = [str(uuid4()) for _ in range(3)]
        cur.execute(
            "insert into agent_run(id,conversation_id,trace,grant_ref,deadline) values(%s,%s,%s,%s,now(6)+interval 30 second)",
            (run, cv, tid, token),
        )
        with httpx.Client(
            base_url="http://127.0.0.1:8080",
            trust_env=False,
            headers={"Authorization": "Bearer " + api},
        ) as client:
            mcp = TravelClient(client, dict(runId=run, grantRef=token, traceId=tid), [])
            assert len(mcp.names) == 4
            invalid = mcp.rpc(
                "tools/call",
                dict(
                    name="estimate_lodging",
                    arguments={"tripId": "TR-01", "limit": 900},
                    _meta=mcp.grant,
                ),
            )
            assert invalid["isError"]
            cur.execute(
                "select status from tool_call where run_id=%s and tool='estimate_lodging'", (run,)
            )
            assert cur.fetchone() == ("DENIED",)
            write(audit, key="extra_parameter", tool="estimate_lodging", status="DENIED")
            try:
                mcp.call("list_my_claims", "TR-02")
                raise AssertionError("foreign trip accepted")
            except Missing:
                cur.execute(
                    "select status from tool_call where run_id=%s and tool='list_my_claims'", (run,)
                )
                assert cur.fetchone() == ("DENIED",)
                write(audit, key="ownership", tool="list_my_claims", status="DENIED")
        cur.execute("update agent_run set terminal=1 where id=%s", (run,))
        comparison = out / "retrieval-comparison.jsonl"
        if comparison.exists():
            for line in comparison.read_text("utf8").splitlines():
                row = json.loads(line)
                if row["strategy"] == "hybrid":
                    write(dev, key=row["question"], metric="retrieval", passed=not row["failure"])
        if comparison.exists():
            dev.flush()
            assert (
                len(
                    {
                        json.loads(s)["key"]
                        for s in (out / "development.jsonl").read_text("utf8").splitlines()
                    }
                )
                == 30
            )
        print("M3 passed")


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2])
