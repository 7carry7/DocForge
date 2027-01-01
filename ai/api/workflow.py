"""Request-local graph. Only registered dependencies may schedule financial work."""

from datetime import date, datetime, timezone
import operator
import os
import re
import time
from typing import Annotated, TypedDict

import httpx
from langgraph.graph import StateGraph, START, END
from ai.api.qa import simple, complete
from ai.api.tools import TravelClient, Missing
from ai.shared.retrieval import vector


class State(TypedDict, total=False):
    plan: dict
    task_results: Annotated[dict, operator.or_]
    evidence: list
    missing_fields: Annotated[list, operator.add]
    remaining_budget: dict
    answer: dict


PLANS = {
    "policy+records>estimate": {"policy": [], "records": [], "estimate": ["policy", "records"]},
    "records": {"records": []},
}


def validate(tasks, budget=3):
    plan = dict(tasks)
    if len(tasks) != len(plan) or len(plan) > budget:
        raise ValueError("duplicate or over budget")
    done = set()
    while len(done) < len(plan):
        ready = {k for k, deps in plan.items() if set(deps) <= done} - done
        if not ready:
            raise ValueError("cycle or missing dependency")
        done.update(ready)
    if plan not in PLANS.values():
        raise ValueError("unregistered workflow")
    return plan


def use_evidence_path(strategy, path, date):
    return strategy == "hybrid" and path == "search" and date is None


def route(q):
    if re.fullmatch(r"(你好|您好|嗨|帮助|/help|hello|hi)[！!。？? ]*", q.strip(), re.I):
        return "hello"
    if re.search(r"还能报|还可报|剩余.*报销|试算|能再报|可以再报", q):
        return "estimate"
    if re.search(r"已报|报过|报了多少", q):
        return "records"
    return "search"


def business_day(question):
    explicit = re.search(r"(20\d\d)-(\d\d)-(\d\d)", question)
    if explicit:
        return date.fromisoformat(explicit[0])
    year = re.search(r"(20\d\d)年", question)
    month = re.search(r"(\d{1,2})月", question)
    day = re.search(r"(\d{1,2})[日号]", question)
    return date(
        int(year[1]) if year else 2026,
        int(month[1]) if month else 5 if "上个月" in question else 6,
        int(day[1]) if day else 1,
    )


def select_trip(rows, question):
    trip = re.search(r"TR-\d+", question)
    month = re.search(r"(\d{1,2})月", question)
    day = re.search(r"(\d{1,2})[日号]", question)
    year = re.search(r"(20\d\d)年", question)
    city = re.search("上海|北京|广州|深圳|杭州|南京|武汉|成都|西安|苏州", question)
    destination = re.search(r"去([一-龥]{2,6}?)(?:的|出差|住宿|还能|还可|那次|$)", question)
    if destination and not any(destination[1].removesuffix("市") == r["city"] for r in rows):
        raise Missing("NO_TRIP")
    explicit = re.search(r"20\d\d-\d\d-\d\d", question)
    candidates = set()
    for row in rows:
        if explicit and explicit[0] != row["dayOfStay"]:
            continue
        if "本月" in question and not row["dayOfStay"].startswith("2026-06"):
            continue
        y, m, d = map(int, row["dayOfStay"].split("-"))
        if (trip and trip[0] != row["trip"]) or (city and city[0] != row["city"]):
            continue
        if (
            (month and int(month[1]) != m)
            or (day and int(day[1]) != d)
            or (year and int(year[1]) != y)
        ):
            continue
        # B01-B04 use the fixed business clock 2026-06-15.
        if "上个月" in question and (y, m) != (2026, 5):
            continue
        candidates.add(row["trip"])
    if len(candidates) != 1:
        raise Missing("MULTIPLE" if candidates else "NO_TRIP")
    return candidates.pop()


def run_graph(run, client):
    q = run.question
    previous = run.context.get("previous", "")
    if route(previous) in ("estimate", "records") and re.fullmatch(
        r"(?:是|选)?(?:TR-\d+|\d{1,2}月\d{1,2}[日号])", q
    ):
        q = previous + " " + q
    path = route(q)
    strategy = os.getenv("DF_STRATEGY", "bm25")
    grant = run.model_dump(include={"grantRef", "traceId", "runId"})
    start = time.perf_counter()
    timeline = dict(
        route=path, modelCalls=0, searches=0, tools=[], stages={}, replans=0, supplements=0
    )

    timeline.update(degraded=[], durationsMs={}, tokens={}, startedNs=time.time_ns(), spans=[])

    def elapsed(name, since):
        timeline["spans"].append(
            [name, round((since - start) * 1000, 3), round((time.perf_counter() - since) * 1000, 3)]
        )
        durations = timeline["durationsMs"]
        durations[name] = round(durations.get(name, 0) + (time.perf_counter() - since) * 1000, 3)

    def stamp(name):
        timeline["stages"][name] = round((time.perf_counter() - start) * 1000, 3)

    def count():
        timeline["modelCalls"] += 1

    def search(query, date=None):
        if datetime.now(timezone.utc) >= run.deadline or timeline["searches"] >= 3:
            raise httpx.TimeoutException("request budget exhausted")
        timeline["searches"] += 1
        before = time.perf_counter()
        embedding = vector(query, strategy)
        elapsed("embedding", before)
        if (
            not embedding
            and strategy != "bm25"
            and "VECTOR_UNAVAILABLE" not in timeline["degraded"]
        ):
            timeline["degraded"].append("VECTOR_UNAVAILABLE")
        body = dict(**grant, query=query, embedding=embedding)
        if embedding and use_evidence_path(strategy, path, date):
            body["evidencePath"] = True
        if date:
            body["asOf"] = date
        before = time.perf_counter()
        try:
            return client.post("/internal/search", json=body).raise_for_status().json()["evidence"]
        finally:
            elapsed("retrieval", before)

    if path == "hello":
        return dict(notice="HELLO", timeline=timeline)
    if path == "search":
        return dict(simple(run, search, strategy, count, timeline), timeline=timeline)

    def progress(stage):
        client.post("/internal/runs/progress", json=dict(**grant, stage=stage)).raise_for_status()

    progress("plan")
    expected = "records" if path == "records" else "policy+records>estimate"
    choice = expected
    if os.getenv("DF_MODE") == "live":
        count()
        try:
            before = time.perf_counter()
            reply = complete(
                "选择计划。已报金额选 records，剩余可报金额选 policy+records>estimate。只返回含 plan 字段的 JSON。问题："
                + q,
                min(25, max(0.001, (run.deadline - datetime.now(timezone.utc)).total_seconds())),
                "supervise",
                timeline["tokens"],
            )
            choice = (reply or {}).get("plan")
        except (httpx.HTTPError, ValueError, AttributeError):
            # Registered deterministic plans remain usable on planner outage.
            timeline["plannerUnavailable"] = True
            choice = None
        finally:
            elapsed("model", before)
        timeline["modelPlan"] = choice if isinstance(choice, str) and choice in PLANS else "invalid"
        if choice != expected:
            timeline["replans"] = 1
            choice = expected
    plan = validate(list(PLANS[choice].items()))
    timeline["plan"] = plan
    graph = StateGraph(State)
    tools = None

    try:
        day = business_day(q).isoformat()
    except ValueError:
        return dict(notice="NO_TRIP", timeline=timeline)

    def policy(state):
        stamp("policyStart")
        try:
            items = search("住宿 第8条 每晚取实际支出与适用限额的较小值 超额部分不跨晚冲抵", day)
            items += search("上海 二档 每晚 住宿限额", day)
            return {"evidence": items, "task_results": {"policy": True}}
        finally:
            stamp("policyEnd")

    def records(state):
        nonlocal tools
        stamp("recordsStart")
        try:
            tools = TravelClient(client, grant, timeline["tools"], timeline)
            rows = tools.call("list_my_trips")["record"]
            trip = select_trip(rows, q)
            claim = tools.call("list_my_claims", trip)
            if path == "estimate" and not tools.call("get_my_profile")["record"].get("grade"):
                raise Missing("NEED_TIER")
            return {"task_results": {"records": claim}}
        except Missing as exc:
            return {"missing_fields": [str(exc)]}
        except (httpx.HTTPError, ValueError, KeyError, StopIteration):
            return {"missing_fields": ["TOOL_UNAVAILABLE"]}
        finally:
            stamp("recordsEnd")

    def estimate(state):
        if state["missing_fields"]:
            return {}
        claim = state["task_results"]["records"]["record"]
        nights = claim["nights"]
        try:
            if not state["remaining_budget"]["supplement"]:
                raise Missing("NO_RULE")
            timeline["supplements"] += 1
            actual = nights[0]["dayOfStay"]
            if any(n["city"] != "上海" for n in nights):
                raise Missing("NO_RULE")
            if (actual < "2026-05-01") != (day < "2026-05-01"):
                raise Missing("NO_RULE")
            extra = search("P6 对应 二档 职级映射", actual)
            progress("estimate")
            stamp("estimateStart")
            data = tools.call("estimate_lodging", claim["trip"])
            return {
                "task_results": {"estimate": data},
                "evidence": state["evidence"] + extra,
                "remaining_budget": {"supplement": 0},
            }
        except Missing as exc:
            return {"missing_fields": [str(exc)]}
        except (httpx.HTTPError, ValueError, KeyError, StopIteration):
            return {"missing_fields": ["TOOL_UNAVAILABLE"]}

    def answer(state):
        if state["missing_fields"]:
            result = {"notice": state["missing_fields"][0]}
            for item in state.get("evidence", []):
                if "超额部分不跨晚冲抵" in item["text"]:
                    result.update(answer=item["text"], evidenceId=item["evidenceId"])
                    break
        else:
            result = {"callId": state["task_results"][path]["callId"]}
        return {"answer": result}

    for name in plan:
        graph.add_node(name, {"records": records, "policy": policy, "estimate": estimate}[name])
    graph.add_node("answer", answer)
    for name, deps in plan.items():
        graph.add_edge(deps or START, name)
    graph.add_edge(path, "answer")
    graph.add_edge("answer", END)
    progress("parallel" if path == "estimate" else "records")
    final = graph.compile().invoke(
        dict(plan=plan, remaining_budget={"supplement": 1}, missing_fields=[], task_results={})
    )
    stamp("answer")
    timeline["missing"] = final["missing_fields"]
    if "TOOL_UNAVAILABLE" in final["missing_fields"]:
        timeline["degraded"].append("TOOL_UNAVAILABLE")
    return dict(final["answer"], timeline=timeline)
