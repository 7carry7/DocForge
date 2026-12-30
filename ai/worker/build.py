import hashlib
import json
import os
import re
import threading
import time

import httpx
import pika
import pymupdf
from .office import extract_office
from .scan import read_pages
from .quality import repair, parents, Review
from ai.shared.retrieval import infer, MODEL
from pydantic import BaseModel, ConfigDict, Field
from typing import Literal


class Event(BaseModel):
    model_config = ConfigDict(extra="forbid", str_min_length=1)
    eventId: str
    jobId: str = Field(pattern=r"^[a-f0-9-]{36}$")
    versionId: str
    traceId: str
    schemaVersion: Literal["1"]


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


def split_pages(pages, version):
    chunks = []
    title = pages[0].splitlines()[0][:160]
    for n, page in enumerate(pages, 1):
        # A page break is always a citation boundary, even inside the same article.
        parts = re.split(r"(?m)(?=^第[一二三四五六七八九十百零\d]+[条问项])", page)
        for i, part in enumerate(parts):
            part = part.strip()
            if not part or (n == 1 and len(parts) > 1 and part == title):
                continue
            match = re.match(r"第[一二三四五六七八九十百零\d]+[条问项]", part)
            heading = title + " / " + (match[0] if match else f"第 {n} 页")
            for offset in range(0, len(part), 1800):
                text = part[offset : offset + 1800]
                chunks.append(
                    {
                        "chunkId": digest(f"{version}:{n}:{i}:{offset}:{text}"),
                        "text": text,
                        "location": {"page": n, "heading": heading},
                    }
                )
    return chunks


def work(event):
    base = f"http://127.0.0.1:8080/internal/jobs/{event.jobId}"
    with httpx.Client(
        base_url=base + "/",
        headers={"Authorization": "Bearer " + os.environ["DF_WORKER_TOKEN"]},
        timeout=20,
        trust_env=False,
    ) as client:
        info = {"versionId": event.versionId, "jobId": event.jobId, "traceId": event.traceId}
        lease = client.post("claim", json=info)
        if lease.status_code in (404, 409):
            return
        grant = lease.raise_for_status().json()
        info["attemptId"] = grant["attemptId"]
        stop = threading.Event()

        def renew():
            while not stop.wait(30):
                try:
                    client.post("claim", json=info).raise_for_status()
                except httpx.HTTPError:
                    return

        timer = threading.Thread(target=renew, daemon=True)
        timer.start()

        def progress(stage, progress=0, **kwargs):
            client.post(
                "progress", json={**info, "stage": stage, "progress": progress, **kwargs}
            ).raise_for_status()

        try:
            # Never send service credentials to the signed object URL.
            data = (
                httpx.get(grant["fileGrant"], timeout=30, trust_env=False)
                .raise_for_status()
                .content
            )
            if grant["filename"].lower().endswith((".docx", ".xlsx")):
                chunks = extract_office(data, grant["filename"], event.versionId)
                if not chunks:
                    progress("NEEDS_REVIEW", reason=grant["filename"] + "：无有效正文")
                    return
                progress("CHUNKING", 30, pages=max(c["location"]["page"] for c in chunks))
                progress("VALIDATING", 55)
            else:
                with pymupdf.open(stream=data, filetype="pdf") as pdf:
                    if pdf.needs_pass or not 0 < len(pdf) <= 10000:
                        progress("FAILED", reason=grant["filename"] + "：无法读取 PDF")
                        return
                    pages, boxes, failed = read_pages(
                        pdf, event.versionId, os.getenv("DF_OCR", "1") == "1"
                    )
                    if failed:
                        missing = "、".join(f"第 {n} 页" for n in failed[:20])
                        progress(
                            "NEEDS_REVIEW",
                            reason=f"{grant['filename']} {missing} 无有效正文，需人工复核",
                        )
                        return
                progress("CHUNKING", 30, pages=len(pages))
                changes = repair(pages)
                chunks = split_pages(pages, event.versionId)
                for number, change in changes.items():
                    chunks = [c for c in chunks if c["location"]["page"] != number]
                    rows = change.pop("rows")
                    for idx,row in enumerate(rows):
                        previous = rows[idx-1] if idx and change["overlap"] else ""
                        text = change["header"] + " " + row
                        chunks.append(
                            dict(
                                chunkId=digest(f"{event.versionId}:{number}:{len(chunks)}:{text}"),
                                text=text,
                                location=dict(
                                    page=number, heading=change["header"], quality=change, previousRow=previous
                                ),
                            )
                        )

                for chunk in chunks:
                    loc = chunk["location"]
                    if loc["page"] in boxes:
                        loc["boxes"] = [b for b in boxes[loc["page"]] if b["text"] in chunk["text"]]
                        loc["kind"] = "scan"
                progress("VALIDATING", 55)
                if {x["location"]["page"] for x in chunks} != set(range(1, len(pages) + 1)):
                    progress("NEEDS_REVIEW", reason=grant["filename"] + "：正文定位缺失")
                    return
            parents(chunks, event.versionId)
            for chunk in chunks:
                chunk["location"].update(
                    source=grant["filename"],
                    revision=grant["revision"],
                    validFrom=grant["validFrom"],
                    validUntil=grant["validUntil"],
                )
            if os.getenv("DF_VECTOR") == "1":
                for chunk, embedding in zip(
                    chunks, infer([c["text"] for c in chunks]), strict=True
                ):
                    chunk.update(embedding=embedding, model=MODEL)
            progress("INDEXING", 75)
            for start in range(0, len(chunks), 100):
                batch = chunks[start : start + 100]
                payload = {
                    **info,
                    "chunks": batch,
                    "digest": digest(json.dumps(batch, ensure_ascii=False, separators=(",", ":"))),
                }
                client.put(f"batches/{start//100}", json=payload).raise_for_status()
            ids = [x["chunkId"] for x in chunks]
            client.post(
                "complete", json={**info, "chunkIds": ids, "digest": digest(",".join(ids))}
            ).raise_for_status()
        except Review as exc:
            progress("NEEDS_REVIEW", reason=str(exc))
        except (pymupdf.FileDataError, ValueError):
            progress("FAILED", reason=grant["filename"] + "：文件格式无效或内容超限")
        except httpx.HTTPError as exc:
            if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in (400, 409):
                progress("FAILED", reason="批次校验未通过")
            else:
                progress("RETRY", reason="读取或索引服务暂不可用")
        finally:
            stop.set()
            timer.join(22)


def consume():
    params = pika.ConnectionParameters(
        "127.0.0.1",
        15672,
        heartbeat=300,
        credentials=pika.PlainCredentials(os.environ["DF_MQ_USER"], os.environ["DF_MQ_PASSWORD"]),
    )
    queue = "docforge." + os.environ["DF_SPACE"]
    print("DocForge Worker READY", flush=True)
    while True:
        try:
            with pika.BlockingConnection(params) as conn:
                ch = conn.channel()
                while True:
                    method, _, raw = ch.basic_get(queue)
                    if not method:
                        conn.sleep(0.45)
                        continue
                    try:
                        evt = Event.model_validate_json(raw)
                    except ValueError:
                        ch.basic_reject(method.delivery_tag, requeue=False)
                        continue
                    try:
                        work(evt)
                        ch.basic_ack(method.delivery_tag)
                    except Exception as exc:
                        print(evt.traceId, type(exc).__name__, flush=True)
                        ch.basic_nack(method.delivery_tag, requeue=True)
                        conn.sleep(2)
        except pika.exceptions.AMQPError:
            time.sleep(2)
