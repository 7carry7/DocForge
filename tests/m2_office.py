"""M2-01 acceptance through the upload API, with read-only index inspection."""
from contextlib import closing
from pathlib import Path
import secrets
from uuid import uuid4

import httpx

from scripts.services import services
from tests.support import member, load_fixture, wait_job


def check(key, chunks):
    if key == "D05":
        assert len(chunks) == 9
        anchor, = [c for c in chunks if "P6 → 二档" in c["text"]]
        loc = anchor["location"]
        assert loc["headingPath"] == ["第二节 职级映射"] and loc["paragraph"] == 2
        return loc["heading"]
    cells = {c["location"]["heading"]: c["location"] for c in chunks}
    assert cells["限额!A4"]["value"] == "上海"
    assert cells["说明!B2"]["value"] == ("2026-05-01" if key == "D03" else "2026-01-01")
    loc = cells["限额!C4"]
    assert loc["rowGroup"] == "A4:D4" and loc["rowLabel"] == "上海"
    assert loc["headers"] == ["各城市住宿限额", "二档"]
    assert loc["value"] == ("500" if key == "D03" else "450")
    assert loc["unit"] == "元/人/晚"
    return loc["heading"] + " " + loc["value"] + loc["unit"]


def main():
    space = "test" + secrets.token_hex(6)
    with services(space, "mock") as (accounts, *_), closing(member(accounts, next(iter(accounts)))) as admin:
        word = next(Path("fixtures/generated").glob("D05-*")).read_bytes()
        for name, data in [("fake.xlsx", word), ("fake.docx", b"PK"), ("fake.zip", word)]:
            res = admin.post("documents", files={"file": (name, data)},
                             headers={"Idempotency-Key": str(uuid4())})
            assert res.status_code == 400, res.status_code
        for key in ("D05", "D03", "D04"):
            job = load_fixture(admin, key).raise_for_status().json()
            wait_job(admin, job["jobId"])
            res = httpx.post(f"http://127.0.0.1:19200/docforge-{space}/_search",
                             json={"query": {"term": {"version": job["versionId"]}}, "size": 100},
                             trust_env=False).raise_for_status()
            chunks = [hit["_source"] for hit in res.json()["hits"]["hits"]]
            print(key, len(chunks), check(key, chunks), flush=True)


if __name__ == "__main__":
    main()
