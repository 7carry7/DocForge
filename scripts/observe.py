"""Export allowlisted timings from a single DocForge space. No prompts or tool payloads."""

import json
from pathlib import Path
import sys
import time
from uuid import UUID

sys.path.append(str(Path(".tools/m4").resolve()))
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace.export import SimpleSpanProcessor, ConsoleSpanExporter
from opentelemetry.trace import NonRecordingSpan, SpanContext, TraceFlags, set_span_in_context
from prometheus_client import CollectorRegistry, Histogram, generate_latest, start_http_server


def snapshot(cur, space, out):
    registry = CollectorRegistry()
    metric = Histogram(
        "docforge_stage_seconds", "Completed operations", ["stage"], registry=registry
    )
    provider = TracerProvider(
        shutdown_on_exit=False, resource=Resource.create({"service.name": "docforge"})
    )
    tracer = provider.get_tracer("docforge")
    with (out / "spans.jsonl").open("w", encoding="utf8") as file:
        provider.add_span_processor(
            SimpleSpanProcessor(
                ConsoleSpanExporter(
                    out=file, formatter=lambda span: span.to_json(indent=None) + "\n"
                )
            )
        )

        def emit(trace, stage, start, finish, parent=None):
            if parent is None:
                root = SpanContext(UUID(trace).int, UUID(trace).int >> 64, True, TraceFlags(1))
                parent = NonRecordingSpan(root)
            span = tracer.start_span(
                stage,
                context=set_span_in_context(parent),
                start_time=start,
                attributes={"docforge.traceId": trace},
            )
            span.end(end_time=finish)
            metric.labels(stage).observe((finish - start) / 1e9)
            return span

        cur.execute(
            """select j.trace,unix_timestamp(queued_at),unix_timestamp(claimed_at),
            unix_timestamp(finished_at) from build_job j join document_version v on j.version_id=v.id
            join document d on v.doc=d.id where d.tenant_id like %s and finished_at is not null""",
            (space + "-%",),
        )
        for trace, a, b, c in cur.fetchall():
            start, claim, end = (int(t * 10**9) for t in (a, b, c))
            parent = emit(trace, "java.build", start, end)
            emit(trace, "outbox.queue", start, claim, parent)
            emit(trace, "worker.build", claim, end, parent)
        cur.execute(
            """select r.trace,unix_timestamp(r.created),unix_timestamp(r.finished_at),t.timeline
            from agent_run r join conversation cv on r.conversation_id=cv.id
            left join agent_trace t on r.id=t.run_id where cv.actor like %s and r.finished_at is not null""",
            (space + "-%",),
        )
        for trace, a, b, data in cur.fetchall():
            parent = emit(trace, "java.run", int(a * 10**9), int(b * 10**9))
            timeline = json.loads(data or "{}")
            for name, offset, ms in timeline.get("spans", []):
                if name in {"model", "mcp", "retrieval", "embedding", "rerank"}:
                    start = timeline["startedNs"] + int(offset * 1e6)
                    emit(trace, name, start, start + int(ms * 1e6), parent)
        provider.shutdown()
    (out / "metrics.prom").write_bytes(generate_latest(registry))
    return registry


if __name__ == "__main__":
    from tests.m4 import database

    folder = Path(sys.argv[1])
    space = json.loads((folder / "faults.json").read_text("utf8"))["space"]
    with database() as db, db.cursor() as cursor:
        registry = snapshot(cursor, space, folder)
    start_http_server(19109, addr="127.0.0.1", registry=registry)
    print("Metrics snapshot on 127.0.0.1:19109", flush=True)
    while True:
        time.sleep(60)
