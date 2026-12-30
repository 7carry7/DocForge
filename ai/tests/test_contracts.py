import json
from pathlib import Path

import pytest
import yaml
from jsonschema import Draft202012Validator

ROOT = Path("contracts")


def validator(key):
    schema = json.loads((ROOT / f"events/{key}.schema.json").read_text("utf8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


@pytest.mark.parametrize(
    "case", [json.loads(row) for row in (ROOT / "examples.jsonl").read_text("utf8").splitlines()]
)
def test_examples(case):
    assert validator(case["key"]).is_valid(case["payload"]) == case["valid"]


@pytest.mark.parametrize("name", ["success", "failure"])
def test_sse(name):
    last = 0
    terminal = False
    for frame in (ROOT / f"{name}.sse").read_text("utf8").strip().split("\n\n"):
        if frame.startswith(":"):
            continue
        fields = dict(line.split(": ", 1) for line in frame.splitlines())
        data = json.loads(fields["data"])
        validator("sse." + fields["event"]).validate(data)
        assert not terminal and int(fields["id"]) == data["seq"] > last
        last = data["seq"]
        terminal = data["type"] in ("done", "error")
    assert terminal


def test_openapi():
    spec = yaml.safe_load((ROOT / "openapi.yaml").read_text("utf8"))
    assert len(spec["paths"]) >= 14
    for path, methods in spec["paths"].items():
        for method, op in methods.items():
            status = "202" if method == "post" and path in ("/api/documents", "/api/jobs/{id}/retry") else "200"
            assert status in op["responses"], path
