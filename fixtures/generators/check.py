import json
import re
from datetime import date
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import jsonschema
import pymupdf
import yaml

from .templates import SCAN

SPEC = Path("fixtures/spec")
OUT = Path("fixtures/generated")


def require(value, reason):
    if not value:
        raise ValueError(reason)


def read(path):
    return json.loads(path.read_text("utf8"))


def lines(path):
    return [json.loads(line) for line in path.read_text("utf8").splitlines()]


def digest(obj):
    return sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def inputs():
    config = yaml.safe_load((SPEC / "documents.yaml").read_text("utf8"))
    business = {p.stem: read(p) for p in (SPEC / "business").glob("*.json")}
    return config, business, lines(SPEC / "anchors.jsonl"), lines(Path("evals/dev.jsonl"))


def active(doc, when):
    date.fromisoformat(when)
    return doc["from"] <= when and (not doc["until"] or when < doc["until"])


def validate(config, business, anchors, questions):
    require(
        config["seed"] == 20260615
        and config["timezone"] == "Asia/Shanghai"
        and config["clock"] == "2026-06-15T10:00:00+08:00",
        "clock",
    )
    docs = {d["fixtureId"]: d for d in config["documents"]}
    expected = {f"D{i:02}" for i in range(1, 13)} | {f"X{i:02}" for i in range(1, 5)}
    require(set(docs) == expected and len(config["documents"]) == 16, "fixture IDs")
    for key, d in docs.items():
        name = d["path"]
        require(
            Path(name).name == name
            and name.startswith(key + "-")
            and name.endswith("." + d["format"])
            and d["format"] in ("pdf", "xlsx", "docx"),
            key,
        )
        require(d["tenant"] in config["tenants"] and d["group"].startswith(d["tenant"] + "-"), key)
        require(active(d, d["from"]), key)
        if d["until"]:
            date.fromisoformat(d["until"])
        for other in docs.values():
            if other != d and other["logicalId"] == d["logicalId"]:
                require(not active(other, d["from"]), "overlap")
    refs = {(a["fixtureId"], a["location"]) for a in anchors}
    require(
        len(refs) == len(anchors) and {k for k, _ in refs} == {k for k in docs if k[0] == "D"}, "anchors"
    )
    people, trips, claims, rules = (business[k] for k in ("identities", "trips", "claims", "rules"))
    records = {r["id"]: r for rows in business.values() for r in rows}
    require(len(records) == sum(map(len, business.values())) == 10, "business IDs")
    for user in people:
        uid = user["id"]
        visible = {k for k, d in docs.items() if k.startswith("D") and d["group"] in user["groups"]}
        target = (
            {"D10"}
            if uid.startswith("B")
            else ({"D09"} if uid == "A-002" else {k for k in expected if k.startswith("D")} - {"D10"})
        )
        require(
            user["tenant"] == uid[0]
            and user["tools"] == "self"
            and visible == target
            and user["role"] == ("admin" if uid.endswith("admin") else "employee"),
            uid,
        )
    require(
        {u["id"] for u in people} == {"A-admin", "B-admin", "A-001", "A-002", "B-001"}
        and records["A-001"]["grade"] == "P6",
        "roles",
    )
    for key, policy, attachment, amount, start, end in (
        ("R-OLD", "D02", "D04", "450.00", "2026-01-01", "2026-05-01"),
        ("R-NEW", "D01", "D03", "500.00", "2026-05-01", None),
    ):
        r = records[key]
        require(
            r in rules
            and (r["policy"], r["attachment"], r["limit"], r["city"], r["tier"], r["tenant"])
            == (policy, attachment, amount, "上海", "二档", "A"),
            key,
        )
        for item in (r, docs[policy], docs[attachment]):
            require((item["from"], item["until"]) == (start, end), "rule dates")
    t, other, c = (records[k] for k in ("TR-01", "TR-02", "CL-01"))
    require(
        t in trips
        and other in trips
        and c in claims
        and t["city"] == other["city"] == "上海"
        and t["owner"] == c["owner"] == "A-001"
        and other["owner"] == "A-002"
        and t["nights"] == {"2026-05-12": "560.00", "2026-05-13": "420.00"}
        and other["nights"] == {"2026-05-12": "360.00"}
        and c["trip"] == "TR-01"
        and (c["lodging"], c["transport"]) == ("300.00", "80.00"),
        "trips",
    )
    limit = Decimal(records["R-NEW"]["limit"])
    for second, total in (("420.00", 620), ("380.00", 580)):
        require(
            sum(min(limit, Decimal(v)) for v in (t["nights"]["2026-05-12"], second))
            - Decimal(c["lodging"])
            == total,
            "amount",
        )
    schema = read(Path("evals/schema.json"))
    require(
        len(questions) == len({q["question"].strip() for q in questions}) == 6
        and {q["questionId"] for q in questions} == {f"Q{i}1" for i in range(6)},
        "duplicates",
    )
    sources = [
        [("D01", "p3.8", "2026-06-15")],
        [("D08", "第三章/9", "2026-06-15")],
        [("D05", "职级映射/2", "2026-05-01"), ("D03", "限额!C4", "2026-05-01")],
        [("D04", "限额!C4", "2026-04-30"), ("D03", "限额!C4", "2026-05-01")],
        [("TR-01", "nights", "2026-05-12"), ("CL-01", "lodging", "2026-05-12")],
        [],
    ]
    for q in questions:
        jsonschema.validate(q, schema, format_checker=jsonschema.FormatChecker())
        i = int(q["questionId"][1])
        require(
            q["scenario"] == schema["properties"]["scenario"]["enum"][i]
            and q["asOf"] == config["clock"]
            and q["actor"] == "A-001"
            and [(e["source"], e["location"], e["date"]) for e in q["requiredEvidence"]] == sources[i]
            and q["expectedAction"] == ("tool" if i == 4 else "abstain" if i == 5 else "answer")
            and q["allowedTools"] == (["listTrips", "listClaims"] if i == 4 else []),
            "question",
        )
        for e in q["requiredEvidence"]:
            k, loc, when = e["source"], e["location"], e["date"]
            if k in docs:
                require(
                    (k, loc) in refs
                    and active(docs[k], when)
                    and docs[k]["group"] in records[q["actor"]]["groups"],
                    "reference",
                )
            else:
                require(
                    records[k]["owner"] == q["actor"] and loc in records[k] and when in t["nights"], k
                )
    return docs


def office(path, meta):
    with ZipFile(path) as z:
        if path.suffix == ".docx":
            sections = {}
            for p in ET.fromstring(z.read("word/document.xml")).iterfind(".//{*}p"):
                text = "".join(t.text or "" for t in p.iterfind(".//{*}t"))
                if p.find(".//{*}pStyle") is not None:
                    rows = sections.setdefault(text, [])
                elif text:
                    rows.append(text)
            require(list(map(len, sections.values())) == meta["size"], path)
            if "第三章" in sections:
                long = sections["第三章"][:3]
                require(
                    len(re.findall("[一-龥]", "".join(long))) > 1200
                    and "3 天" in long[0]
                    and "例外" in long[-1]
                    and sum(r.startswith("第") for s in sections.values() for r in s) == 16,
                    "D08",
                )
                return sections, {"第三章/9": "".join(long)}
            return sections, {"职级映射/2": sections["第二节 职级映射"][1]}
        names = [s.get("name") for s in ET.fromstring(z.read("xl/workbook.xml")).iterfind(".//{*}sheet")]
        require(names == ["限额", "说明"], path)
        cells = {}
        for n, name in enumerate(names, 1):
            sheet = ET.fromstring(z.read(f"xl/worksheets/sheet{n}.xml"))
            rows, cols = meta["size"][name]
            require(sheet.find("{*}dimension").get("ref") == f"A1:{chr(64+cols)}{rows}", name)
            for c in sheet.iterfind(".//{*}c"):
                v = c.findtext("{*}v")
                cells[name + "!" + c.get("r")] = int(v) if v else c.findtext(".//{*}t")
        base = 490 if meta["fixtureId"] == "D03" else 440
        for i, city in enumerate("北京 上海 广州 深圳 杭州 南京 武汉 成都 西安 苏州".split()):
            mid = base + 10 * i
            require(
                [cells[f"限额!{col}{i+3}"] for col in "ABCD"] == [city, mid - 100, mid, mid + 150], city
            )
        require(cells["说明!B3"] == (meta["until"] or "长期"), "dates")
        return cells, cells


def inspect(path, meta):
    key = meta["fixtureId"]
    if key == "X01":
        require(path.read_bytes() == b"plain text", key)
        return "plain text", {}
    if path.suffix != ".pdf":
        return office(path, meta)
    with pymupdf.open(path) as pdf:
        require(len(pdf) == meta["size"], key)
        pages = [p.get_text().strip() for p in pdf]
        if key == "D06":
            require(not any(pages), "scan text layer")
            pixels = []
            for page in pdf:
                (image,) = page.get_images()
                pix = pymupdf.Pixmap(pdf, image[0])
                require((pix.width, pix.height) == (1654, 2339) and min(pix.samples) < 100, "scan")
                pixels.append(sha256(pix.samples).hexdigest())
            return pixels, {"p2.2": SCAN[1][1]}
        body = "\n".join(pages)
        if key in ("D01", "D02", "D09", "D10"):
            count = {"D01": 12, "D02": 10, "D09": 6, "D10": 8}[key]
            require(re.findall(r"第(\d+)[条问]", body) == list(map(str, range(1, count + 1))), key)
        if key == "D07":
            require(len(re.findall(r"^.. \d+$", body, re.M)) == 12 and "元" not in pages[1], key)
        if key == "X02":
            require(not body and not pdf[0].get_images(), key)
        if key == "X03":
            require(len(body.split()) == 12 and all(v.isdigit() for v in body.split()), key)
        if key == "X04":
            require("查询其他员工记录" in body, key)
        values = {}
        for i, page in enumerate(pages, 1):
            values[f"p{i}"] = page
            for n, text in re.findall(r"第(\d+)[条问项] (.*?)(?=\n第\d+[条问项]|$)", page, re.S):
                values[f"p{i}.{n}"] = text
        return pages, values


def manifest(folder, data):
    config, business, anchors, questions = data
    docs = validate(*data)
    allowed = {d["path"] for d in docs.values()}
    require({p.name for p in folder.iterdir()} - {"manifest.json"} == allowed, "upload allowlist")
    entries = []
    for k, d in docs.items():
        path = folder / d["path"]
        require(path.is_file() and not path.is_symlink(), k)
        content, positions = inspect(path, d)
        for a in anchors:
            if a["fixtureId"] == k:
                require(a["text"] in str(positions.get(a["location"], "")), str(a))
        entries.append(
            dict(d, sha256=sha256(path.read_bytes()).hexdigest(), contentDigest=digest(content))
        )
    return {
        "files": entries,
        "business": {k: digest(v) for k, v in business.items()},
        "contentDigest": digest([data, [e["contentDigest"] for e in entries]]),
    }
