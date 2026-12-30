"""One clean-volume replay with its own Compose project. Never reads sealed questions."""

import json
from pathlib import Path
import secrets
import subprocess
import sys

from scripts.services import COMPOSE, check_ports
from tests.m1 import store
from evals.m4 import freeze


def run(source):
    check_ports()
    report = json.loads((source / "quality.json").read_text("utf8"))
    project = "docforge-replay-" + secrets.token_hex(5)
    out = source / project
    out.mkdir()
    freeze(out)
    clean = COMPOSE + ["-p", project]
    running = (
        subprocess.check_output(COMPOSE + ["ps", "--services", "--status", "running"])
        .decode()
        .split()
    )
    metadata = dict(project=project, originalServices=running, priorEvaluation=report, checks={})
    store(out / "replay.json", metadata)
    try:
        if running:
            subprocess.run(COMPOSE + ["stop", *running], check=True)
        subprocess.run(clean + ["up", "-d"], check=True)
        import os

        environment = {**os.environ, "COMPOSE_PROJECT_NAME": project, "PYTHONUTF8": "1"}
        for name, command in (
            ("infra", ["tests/infra.py"]),
            ("access", ["-m", "tests.m1_access"]),
            ("citations", ["-m", "tests.m3", str(out), "baseline"]),
            ("recovery", ["-m", "tests.m4", str(out), "live", "faults"]),
        ):
            metadata["checks"][name] = "running"
            store(out / "replay.json", metadata)
            result = subprocess.run([sys.executable, "-u", *command], env=environment)
            metadata["checks"][name] = result.returncode
            store(out / "replay.json", metadata)
            result.check_returncode()
    finally:
        try:
            subprocess.run(clean + ["stop"], check=True)
        finally:
            if running:
                subprocess.run(COMPOSE + ["start", *running], check=True)


if __name__ == "__main__":
    run(Path(sys.argv[1]))
