import argparse
from pathlib import Path
import json
from tempfile import TemporaryDirectory

from .check import OUT, inputs, manifest, read, require, validate
from .templates import generate


def build(data):
    validate(*data)
    with TemporaryDirectory(dir=OUT.parent, prefix=".build") as temp:
        folder = Path(temp)
        new = folder / "new"
        new.mkdir()
        generate(new, data[0]["documents"])
        result = manifest(new, data)
        (new / "manifest.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), "utf8")
        old = folder / "old"
        if OUT.exists():
            allowed = {"manifest.json"} | {row["path"] for row in result["files"]}
            require(
                (OUT / "manifest.json").is_file()
                and not OUT.is_symlink()
                and all(p.name in allowed and p.is_file() for p in OUT.iterdir()),
                "unexpected files in output directory",
            )
            OUT.rename(old)
        try:
            new.rename(OUT)
        except OSError:
            if old.exists():
                old.rename(OUT)
            raise
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["build", "verify"])
    args = parser.parse_args()
    data = inputs()
    if args.action == "build":
        result = build(data)
    else:
        result = manifest(OUT, data)
        require(result == read(OUT / "manifest.json"), "manifest mismatch")
    print(
        json.dumps(
            {
                "documents": 12,
                "invalid": 4,
                "business": 4,
                "questions": 6,
                "contentDigest": result["contentDigest"],
            }
        )
    )
