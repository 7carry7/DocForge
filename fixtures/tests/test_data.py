import shutil

import pytest

from fixtures.generators.check import OUT, inputs, manifest, validate
from fixtures.generators.templates import generate


@pytest.mark.parametrize(
    "mutate",
    [
        lambda c, b, a, q: q[0]["requiredEvidence"][0].update(location="p2.8"),
        lambda c, b, a, q: q[1].update(questionId="Q01"),
        lambda c, b, a, q: q[1].update(question=q[0]["question"]),
        lambda c, b, a, q: q[3]["requiredEvidence"][0].update(date="2026-05-01"),
        lambda c, b, a, q: c["documents"][0].update(tenant="B"),
        lambda c, b, a, q: b["identities"][2]["groups"].append("A-standard"),
        lambda c, b, a, q: c["documents"][1].update(fixtureId="D01"),
        lambda c, b, a, q: b["claims"][0].update(lodging="380.00"),
    ],
)
def test_invalid(mutate):
    data = inputs()
    mutate(*data)
    with pytest.raises(ValueError):
        validate(*data)


def test_upload_allowlist(tmp_path):
    generate(tmp_path, inputs()[0]["documents"])
    shutil.copy("evals/dev.jsonl", tmp_path)
    with pytest.raises(ValueError, match="allowlist"):
        manifest(tmp_path, inputs())


def test_rebuild(tmp_path):
    data = inputs()
    hashes = []
    for name in ["first", "second"]:
        folder = tmp_path / name
        folder.mkdir()
        generate(folder, data[0]["documents"])
        hashes.append(manifest(folder, data)["contentDigest"])
    assert hashes[0] == hashes[1]
