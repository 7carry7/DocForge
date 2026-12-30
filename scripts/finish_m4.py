"""Continue a split M4 live run after successful cumulative and isolated drills."""

from pathlib import Path
import argparse
import json

from evals.m4 import evaluate, freeze, store


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("baseline", type=Path)
    parser.add_argument("drills", type=Path)
    parser.add_argument("--IncludeHoldout", action="store_true")
    args = parser.parse_args()
    base = json.loads((args.baseline / "summary.json").read_text("utf8"))
    out = args.drills
    drills = json.loads((out / "faults.json").read_text("utf8"))
    if (
        not __debug__
        or base["stage"] != "M3"
        or not base["liveAcceptance"]
        or base["failed"]
        or base["skipped"]
    ):
        raise SystemExit("Need successful M3 live baseline")
    if drills.get("logScan") != "passed" or drills["mode"] != "live" or not drills.get("T12"):
        raise SystemExit("Need successful M4 live drills")
    freeze(out)
    frozen = json.loads((out / "freeze.json").read_text("utf8"))
    if (
        base["commit"] != frozen["commit"]
        or base["contentDigest"] != frozen["targets"]["fixtures_digest"]
    ):
        raise SystemExit("Mismatched baseline")
    summary = dict(
        baseline=str(args.baseline),
        commit=base["commit"],
        dirty=base["dirty"],
        holdout=args.IncludeHoldout,
        stage="M4",
        modelMode="live",
        status="started",
    )
    store(out / "summary.json", summary)
    try:
        evaluate(out, "live", "holdout" if args.IncludeHoldout else "dev")
        summary["status"] = "executed"
    except BaseException as error:
        summary.update(status="failed", error=type(error).__name__)
        raise
    finally:
        store(out / "summary.json", summary)


if __name__ == "__main__":
    main()
