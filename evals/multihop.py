"""Public regression plus new synthetic, unrelated domains. Never opens holdout."""

from pathlib import Path
from io import BytesIO
from uuid import uuid4
import json
import sys
from docx import Document
from evals.compare_models import compare
from tests.m1 import store
from tests.m4 import ask, brief, scalar
from tests.support import wait_job

DOCS = {
    "A": "晨星项目由青松小组负责。",
    "B": "青松小组的办公地点位于云海大厦。",
    "C": "云海大厦的访客接待处在七楼东侧。",
    "D": "图书借阅的最长借期为四十五天。",
    "E": "实验室设备预约必须提前两个工作日提交。",
    "F": "暮光项目由白桦小组负责。",
    "G": "白桦小组的办公地点位于云海园区。",
}
CASES = [
    ("负责晨星项目的小组的办公地点在哪里？", "AB"),
    ("负责暮光项目的团队在哪办公？", "FG"),
    ("晨星项目负责小组所在大厦的访客接待处在哪？", "ABC"),
    ("图书借期和实验室设备预约提前量分别是多少？", "DE"),
    ("图书借多久，实验室设备需要提前多久预约，晨星项目由谁负责？", "DEA"),
    ("负责暮光项目的小组的办公地点的停车费是多少？", ""),
    ("图书借期和实验室设备预约费用分别是多少？", ""),
]


def configure(commands, out):
    commands["api"][1].update(MODEL_FALLBACK="ollama", MODEL_MAX_CALLS="75")


def drills(clients, cur, docs, out, rows):
    admin, user = clients["A-admin"], clients["A-001"]
    ids = {}
    for key, text in DOCS.items():
        doc = Document()
        doc.add_heading("内部规定", 1)
        doc.add_paragraph(text)
        stream = BytesIO()
        doc.save(stream)
        job = (
            admin.post(
                "documents",
                files={"file": ("Z" + key + "-rules.docx", stream.getvalue())},
                headers={"Idempotency-Key": str(uuid4())},
            )
            .raise_for_status()
            .json()
        )
        ids[key] = wait_job(admin, job["jobId"])["documentId"]
    probes = []

    def test(q, expected):
        r = ask(user, q)
        tl = json.loads(
            scalar(cur, "select timeline from agent_trace where run_id=%s", r["runId"]) or "{}"
        )
        answer = next((f["data"]["text"] for f in r["frames"] if f["type"] == "answer"), "")
        cites = [
            user.get("evidence/" + f["data"]["evidenceId"]).raise_for_status().json()
            for f in r["frames"]
            if f["type"] == "citation"
        ]
        sources = "".join(c["location"]["source"][1] for c in cites)
        ok = (
            sources == expected
            and all(DOCS[k] in answer for k in expected)
            and (bool(expected) or "缺少依据" in answer)
            and tl.get("route") == "multihop"
            and tl.get("provider") == "deepseek"
        )
        probes.append(
            dict(
                **brief(r),
                question=q,
                expected=expected,
                sources=sources,
                answer=answer,
                timeline=tl,
                passed=ok,
            )
        )
        store(out / "probes.json", probes)
        print(expected, sources, answer, ok, flush=True)
        return r["runId"]

    runs = [test(*case) for case in CASES]
    admin.put(f"documents/{ids['B']}/acl/A-001", json={"read": False}).raise_for_status()
    status = user.get("runs/" + runs[0] + "/events").status_code
    store(out / "acl.json", dict(replay=status))
    test(CASES[0][0], "")
    assert status == 404 and all(p["passed"] for p in probes)


if __name__ == "__main__":
    compare("deepseek", Path(sys.argv[1]), sys.modules[__name__])
