"""Check developer labels directly against fixture files, without Worker output."""

import json
import re
from pathlib import Path

import jsonschema
from docx import Document
from openpyxl import load_workbook
import pymupdf


def verify(out):
    schema = json.loads(Path("evals/schema.json").read_text("utf8"))
    rows = [json.loads(s) for s in Path("evals/m2-dev.jsonl").read_text("utf8").splitlines()]
    assert {r["questionId"] for r in rows} == {
        f"Q{10*i+j:02}" for i in range(4) for j in range(1, 6)
    }
    anchors = {}
    for q in rows:
        jsonschema.validate(q, schema)
        proofs = []
        for ref in q["requiredEvidence"]:
            name, anchor = ref["source"], ref["location"]
            file = next(Path("fixtures/generated").glob(name + "-*"))
            if name in ("D03", "D04"):
                sheet, cell = anchor.split("!")
                book = load_workbook(file, read_only=True)
                row = int(cell[1:])
                values = list(book[sheet].values)
                city = values[row - 1][0]
                fee = values[row - 1][ord(cell[0]) - 65]
                assert city in q["question"] and str(fee) in q["expectedFacts"][0]
                assert (ref["date"] < "2026-05-01") == (name == "D04")
                text = f"{city} {values[1][ord(cell[0])-65]} {fee}"
                book.close()
            elif name in ("D05", "D08"):
                heading, number = anchor.split("/")
                paragraphs = [p.text for p in Document(file).paragraphs]
                pos = next(i for i, p in enumerate(paragraphs) if heading in p)
                if name == "D05":
                    text = paragraphs[pos + int(number)]
                    if "职级映射" in heading:
                        assert text.split("为")[1][:2] in q["expectedFacts"][0]
                        grade = int(re.search(r"P(\d+)", q["question"])[1])
                        lo, hi = map(int, re.findall(r"P(\d+)", text)[:2])
                        assert lo <= grade <= hi
                else:
                    idx = next(i for i, p in enumerate(paragraphs) if p.startswith(f"第{number}条"))
                    assert idx > pos
                    text = paragraphs[idx]
                    if number == "9":
                        text += "\n" + paragraphs[idx + 2][-60:]
                        assert "返岗后 5 天" in text
            else:
                page, part = anchor[1:].split(".")
                with pymupdf.open(file) as doc:
                    pdf = doc[int(page) - 1]
                    if name == "D06":
                        assert not pdf.get_text().strip() and pdf.get_images()
                        text = "第 2 页第 2 项，扫描页见 T04-scan.png"
                    else:
                        text = next(
                            line
                            for line in pdf.get_text().splitlines()
                            if line.startswith(f"第{part}条") or line.startswith(part + " ")
                        )
            proofs.append(dict(**ref, excerpt=text))
        anchors[q["questionId"]] = proofs
    (out / "anchors.json").write_text(json.dumps(anchors, ensure_ascii=False, indent=2), "utf8")
