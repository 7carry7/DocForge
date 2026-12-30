import json
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

stage, mode = sys.argv[1:3] or ["M0", "mock"]
holdout = sys.argv[3:] == ["True"]
if holdout and Path("reports/M4/m3-v1.opened").exists():
    raise SystemExit("Holdout already opened. Review the existing report instead.")
if holdout and (stage, mode) != ("M4", "live"):
    raise SystemExit("Holdout requires M4 live")
out = Path("reports") / stage / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
out.mkdir(parents=True)
print(out, flush=True)
py = sys.executable
pwsh = ["pwsh", "-NoProfile", "-File"]
compose = ["docker", "compose", "--env-file", ".env", "-f", "infra/compose.yaml"]
checks = {}
summary = {
    "holdout": holdout,
    "stage": stage,
    "checks": checks,
    "modelMode": mode,
    "contentDigest": None,
}


def save():
    summary["failed"] = [k for k, v in checks.items() if v["status"] == "failed"]
    summary["skipped"] = [k for k, v in checks.items() if v["status"] == "skipped"]
    (out / "summary.json").write_text(json.dumps(summary, indent=2), "utf8")


def run(name, cmd, depends=(), output=None, reason=None):
    print(name, flush=True)
    entry = checks[name] = {"command": ["python" if a == py else str(a) for a in cmd]}
    blocked = [dep for dep in depends if checks[dep]["status"] != "passed"]
    if blocked:
        entry.update(status="skipped", reason="requires " + ", ".join(blocked))
        save()
        return
    try:
        result = subprocess.run(
            [shutil.which(cmd[0]) or cmd[0], *cmd[1:]],
            timeout=(
                7200
                if name.startswith("m4-")
                else 1200 if name in ("m2-integration", "m3-integration") else 600
            ),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        text = result.stdout.decode("utf8", "replace").strip()
        if name.endswith("-integration"):
            (out / (name[:2] + ".log")).write_text(text, "utf8")
        if result.returncode:
            print(text[-1800:], flush=True)
            entry.update(
                status="failed", reason=reason or name + " returned nonzero", exit=result.returncode
            )
        else:
            if output:
                data = json.loads(text.splitlines()[-1])
                (out / output).write_text(json.dumps(data, indent=2), "utf8")
                if output == "fixtures-check.json":
                    summary["contentDigest"] = data["contentDigest"]
            entry["status"] = "passed"
            return text
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        entry.update(status="failed", reason=type(error).__name__)
    finally:
        save()


summary["commit"] = run("revision", ["git", "rev-parse", "HEAD"])
summary["dirty"] = bool(run("workspace", ["git", "status", "--porcelain"]))
run(
    "environment",
    pwsh + ["scripts/doctor.ps1", "-OutputFile", out / "environment.json"],
    reason="Missing tool or inaccessible system resource, see environment.json",
)
run("fixtures-build", [py, "-m", "fixtures.generators", "build"])
run(
    "fixtures-check",
    [py, "-m", "fixtures.generators", "verify"],
    ["fixtures-build"],
    "fixtures-check.json",
)
run(
    "fixture-tests",
    [py, "-m", "pytest", "-q", "fixtures/tests", "--junitxml", out / "fixtures.xml"],
    ["fixtures-check"],
)
run(
    "contracts",
    [py, "-m", "pytest", "-q", "ai/tests/test_contracts.py", "--junitxml", out / "contracts.xml"],
)
run("models-mock", [py, "-m", "pytest", "-q", "ai/tests/test_models.py"])
if stage == "M4":
    run(
        "m4-preflight",
        [py, "-c", "from evals.m4 import freeze,Path;import sys;freeze(Path(sys.argv[1]))", out],
        ["fixtures-check"],
    )
if stage == "M0":
    run("models-probe", [py, "-m", "ai.shared.models"], output="models-live.json")
run("java", ["mvn", "-B", "-q", "-f", "backend/pom.xml", "package"])
if checks["java"]["status"] == "passed":
    shutil.copy(
        "backend/target/surefire-reports/io.docforge.ContractsTest.txt", out / "java-contracts.txt"
    )
run("web", ["npm", "--prefix", "web", "run", "build"])
run(
    "processes",
    [py, "-m", "tests.processes"],
    ["java", "web"],
    reason="Check 8000/8080/5173 and service readiness",
)
result = run(
    "infra",
    pwsh + ["scripts/start.ps1", "-Profile", "local"],
    reason="Compose or dependency probe failed",
)
marker = result.splitlines()[-1] if result else ""
run("restart", compose + ["restart"], ["infra"])
run("second-start", compose + ["up", "-d"], ["restart"])
run(
    "persistence",
    [py, "tests/infra.py", marker],
    ["second-start"],
    reason="Persistence check failed after restart",
)
if stage in ("M1", "M2", "M3", "M4"):
    run("m1-access", [py, "-m", "tests.m1_access"], ["java", "persistence"])
    run(
        "m1-unit",
        [py, "-m", "pytest", "-q", "ai/tests/test_m1.py", "--junitxml", out / "m1-unit.xml"],
    )
    run(
        "m1-" + mode,
        (
            [py, "-u", "-m", "tests.m1", out, mode]
            if stage not in ("M3", "M4") or mode != "live"
            else [py, "-u", "-m", "tests.m3", out, "baseline"]
        ),
        ["m1-unit", "processes", "persistence", "fixtures-check"],
        reason="M1 application or browser checks failed. Inspect T01-T03.json and the console output.",
    )
    summary["liveAcceptance"] = mode == "live" and checks["m1-live"]["status"] == "passed"
    summary["baseline"] = "T01-T03.json"
    if stage in ("M2", "M3", "M4"):
        run(
            "m2-unit",
            [
                py,
                "-m",
                "pytest",
                "-q",
                "ai/tests/test_office.py",
                "ai/tests/test_m2.py",
                "--junitxml",
                out / "m2-unit.xml",
            ],
            ["fixtures-check"],
        )
        run(
            "m2-integration",
            [py, "-u", "-m", "tests.m2", out],
            ["m1-" + mode, "m2-unit", "m1-access"],
            reason="Check local Qwen/BGE files and M2 application logs",
        )
        summary["comparison"] = "retrieval-comparison.jsonl"
        if stage in ("M3", "M4"):
            run("m3-unit", [py, "-m", "pytest", "-q", "ai/tests/test_m3.py"])
            run(
                "m3-integration",
                [py, "-u", "-m", "tests.m3", out, mode],
                ["m2-integration", "m3-unit"],
            )
            summary["liveAcceptance"] = (
                summary["liveAcceptance"] and checks["m3-integration"]["status"] == "passed"
            )
            if stage == "M4":
                run("m4-unit", [py, "-m", "pytest", "-q", "ai/tests/test_m4.py"])
                run(
                    "m4-integration",
                    [py, "-u", "-m", "tests.m4", out, mode, "holdout" if holdout else "dev"],
                    ["m3-integration", "m4-unit", "m4-preflight"],
                )
                summary["liveAcceptance"] = (
                    summary["liveAcceptance"] and checks["m4-integration"]["status"] == "passed"
                )
else:
    summary["optional"] = {
        "liveInference": "See models-live.json. No mock result counts as live inference."
    }
save()
print("Failed:", summary["failed"], "Skipped:", summary["skipped"])
sys.exit(int(bool(summary["failed"] or summary["skipped"])))
