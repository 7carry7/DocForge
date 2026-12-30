from io import BytesIO
from pathlib import Path

from docx import Document
import pytest

from ai.worker.office import extract_office
from tests.m2_office import check


@pytest.mark.parametrize("key", ["D03", "D04", "D05"])
def test_fixture(key):
    path = next(Path("fixtures/generated").glob(key + "-*"))
    chunks = extract_office(path.read_bytes(), path.name, "v1")
    check(key, chunks)
    assert len({c["chunkId"] for c in chunks}) == len(chunks)


def test_nested():
    doc = Document()
    doc.add_heading("费用", 1)
    doc.add_heading("住宿", 2)
    doc.add_paragraph("相同")
    doc.add_heading("交通", 2)
    doc.add_paragraph("相同")
    data = BytesIO()
    doc.save(data)
    a, b = extract_office(data.getvalue(), "A.DOCX", "v")
    assert a["chunkId"] != b["chunkId"]
    assert b["location"]["headingPath"] == ["费用", "交通"]
    assert b["location"]["paragraph"] == 1


def test_corrupt():
    with pytest.raises(ValueError):
        extract_office(b"PK", "bad.xlsx", "v")
