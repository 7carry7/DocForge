"""Local-only integration checks. Existing markers must survive a second start."""

import io
import logging
import os
import sys
import time
from contextlib import closing
from uuid import uuid4

import httpx
import pika
import pymysql
import redis
from dotenv import load_dotenv
from minio import Minio
from urllib3 import PoolManager

load_dotenv(".env")
logging.disable(logging.CRITICAL)
HOST = "127.0.0.1"
PASSWORD = os.environ["DF_PASSWORD"]
MARKER = sys.argv[1] if len(sys.argv) > 1 else uuid4().hex
PERSIST = len(sys.argv) > 1


def mysql():
    with pymysql.connect(
        host=HOST,
        port=13306,
        user="docforge",
        password=PASSWORD,
        database="docforge_test",
        autocommit=True,
        connect_timeout=3,
        read_timeout=5,
    ) as db, db.cursor() as cur:
        cur.execute("CREATE TABLE IF NOT EXISTS smoke (id INT PRIMARY KEY, value VARCHAR(64))")
        if not PERSIST:
            cur.execute("REPLACE INTO smoke VALUES (1,%s)", (MARKER,))
        cur.execute("SELECT value FROM smoke WHERE id=1")
        return cur.fetchone() == (MARKER,)


def storage():
    bucket = "docforge-test"
    client = Minio(
        HOST + ":19000",
        "docforge",
        PASSWORD,
        secure=False,
        http_client=PoolManager(timeout=4, retries=False),
    )
    if not PERSIST:
        if not client.bucket_exists(bucket):
            client.make_bucket(bucket)
        client.put_object(bucket, "probe", io.BytesIO(MARKER.encode()), len(MARKER))
    with closing(client.get_object(bucket, "probe")) as response:
        return (
            response.read().decode() == MARKER
            and httpx.get(f"http://{HOST}:19000/{bucket}/probe", trust_env=False).status_code == 403
        )


def search():
    with httpx.Client(base_url=f"http://{HOST}:19200/docforge-test/", trust_env=False) as es:
        if not PERSIST:
            if es.head("").status_code == 404:
                es.put("", json={"settings": {"number_of_replicas": 0}}).raise_for_status()
            es.put(
                "_doc/1?refresh=true", json={"text": "上海住宿限额", "marker": MARKER}
            ).raise_for_status()
        hits = es.post("_search", json={"query": {"match_phrase": {"text": "住宿"}}}).raise_for_status()
        return any(h["_source"]["marker"] == MARKER for h in hits.json()["hits"]["hits"])


def rabbit():
    params = pika.ConnectionParameters(
        HOST,
        15672,
        credentials=pika.PlainCredentials("docforge", PASSWORD),
        socket_timeout=3,
        stack_timeout=6,
        blocked_connection_timeout=5,
    )
    with closing(pika.BlockingConnection(params)) as connection:
        ch = connection.channel()
        exchange, queue = "docforge.test", "docforge.test.smoke"
        ch.exchange_declare(exchange, "direct", durable=True, passive=PERSIST)
        ch.queue_declare(queue, durable=True, passive=PERSIST)
        ch.queue_bind(queue, exchange, "probe")
        if not PERSIST:
            ch.queue_purge(queue)
            ch.confirm_delivery()
            ch.basic_publish(
                exchange, "probe", MARKER.encode(), pika.BasicProperties(delivery_mode=2), mandatory=True
            )
        method, _, body = ch.basic_get(queue)
        if method:
            ch.basic_nack(method.delivery_tag, requeue=True)
        return body == MARKER.encode()


def cache():
    with redis.Redis(host=HOST, port=16379, socket_timeout=3) as r:
        if not PERSIST:
            r.set("docforge:test", MARKER)
        return r.get("docforge:test") == MARKER.encode()


if __name__ == "__main__":
    pending = {fn: "not ready" for fn in [mysql, storage, search, rabbit, cache]}
    deadline = time.monotonic() + 150
    while pending and time.monotonic() < deadline:
        for fn in list(pending):
            try:
                if fn():
                    print(fn.__name__, "OK", flush=True)
                    del pending[fn]
                else:
                    pending[fn] = "unexpected response"
            except Exception as exc:
                pending[fn] = type(exc).__name__
        if pending:
            time.sleep(2)
    if pending:
        sys.exit(str({fn.__name__: reason for fn, reason in pending.items()}))
    print(MARKER)
