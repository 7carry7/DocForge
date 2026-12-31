"""Sequential paired benchmark only. No control endpoint in production."""

import os
from pathlib import Path
from ai.api.main import app
from ai.api import workflow

original = workflow.run_graph
flag = Path(os.environ["TEST_RANKING"])


def run(*args):
    os.environ["DF_STRATEGY"] = flag.read_text("ascii")
    return original(*args)


workflow.run_graph = run
