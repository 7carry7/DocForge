"""Stateless Streamable HTTP client. Only Java-supplied grants enter MCP metadata."""

import json
import time
import re
from ai.api.breakers import mcp


TOOLS = {
    "list_my_trips": False,
    "list_my_claims": True,
    "get_my_profile": False,
    "estimate_lodging": True,
}


class Missing(Exception):
    pass


class TravelClient:
    def __init__(self, client, grant, trace, timeline=None):
        self.timeline = timeline
        self.client, self.grant, self.trace = client, grant, trace
        self.counter = 0
        info = self.rpc(
            "initialize",
            dict(
                protocolVersion="2025-06-18",
                capabilities={},
                clientInfo=dict(name="docforge", version="3"),
            ),
        )
        self.version = info["protocolVersion"]
        self.rpc("notifications/initialized", {}, notify=True)
        self.names = {t["name"] for t in self.rpc("tools/list", {})["tools"]}

    def rpc(self, method, params, notify=False):
        before = time.perf_counter()
        try:
            return mcp[method].call(self._rpc, method, params, notify)
        finally:
            if self.timeline is not None:
                durations = self.timeline["durationsMs"]
                ms = round((time.perf_counter() - before) * 1000, 3)
                durations["mcp"] = round(durations.get("mcp", 0) + ms, 3)
                self.timeline["spans"].append(
                    ["mcp", (time.time_ns() - self.timeline["startedNs"]) / 1e6 - ms, ms]
                )

    def _rpc(self, method, params, notify):
        self.counter += 1
        body = dict(jsonrpc="2.0", method=method, params=params)
        if not notify:
            body["id"] = self.counter
        res = self.client.post(
            "/mcp",
            json=body,
            timeout=5,
            headers={
                "Accept": "application/json, text/event-stream",
                "MCP-Protocol-Version": getattr(self, "version", "2025-06-18"),
            },
        )
        res.raise_for_status()
        if notify:
            return
        data = (
            res.json()
            if "application/json" in res.headers["content-type"]
            else json.loads(
                next(line[5:] for line in res.text.splitlines() if line.startswith("data:"))
            )
        )
        if data.get("id") != self.counter or "result" not in data:
            raise Missing("TOOL_UNAVAILABLE")
        return data["result"]

    def call(self, name, trip=None):
        if name not in TOOLS or name not in self.names or TOOLS[name] != (trip is not None):
            raise Missing("DENIED")
        if trip is not None and not re.fullmatch(r"TR-[0-9]{2,8}", trip):
            raise Missing("DENIED")
        args = {"tripId": trip} if trip else {}
        self.trace.append(name)
        result = self.rpc("tools/call", dict(name=name, arguments=args, _meta=self.grant))
        raw = result["content"][0]["text"]
        if result.get("isError"):
            raise Missing("NO_RULE" if raw == "NO_RULE" else "TOOL_UNAVAILABLE")
        return json.loads(raw)
