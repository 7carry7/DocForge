import time
from pathlib import Path
from uuid import uuid4
import httpx


def member(accounts, name):
    client = httpx.Client(
        base_url="http://127.0.0.1:8080/api/",
        trust_env=False,
        timeout=70,
        headers={"X-DocForge": "1"},
    )
    client.post(
        "auth/login", json={"username": name, "password": accounts[name]}
    ).raise_for_status()
    return client


def load_fixture(client, key, token=None, *, metadata=False, **fields):
    path = next(Path("fixtures/generated").glob(key + "-*"))
    import yaml

    specs = yaml.safe_load(Path("fixtures/spec/documents.yaml").read_text("utf8"))
    for meta in specs["documents"]:
        if metadata and meta["fixtureId"] == key:
            fields.setdefault("validFrom", meta["from"] or "")
            fields.setdefault("validUntil", meta["until"] or "")
            fields.setdefault("revision", meta["revision"])
    return client.post(
        "documents",
        files={"file": (path.name, path.read_bytes())},
        data=fields,
        headers={"Idempotency-Key": token or str(uuid4())},
    )


def wait_job(client, job, expected="PUBLISHED"):
    for _ in range(160):
        row = client.get("jobs/" + job).raise_for_status().json()
        if row["stage"] in ["PUBLISHED", "FAILED", "NEEDS_REVIEW"]:
            assert row["stage"] == expected, row
            return row
        time.sleep(0.5)
    raise AssertionError(row)
