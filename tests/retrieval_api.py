"""Only switch Step 4 within the sequential evaluation service."""

import os
from pathlib import Path

from ai.api.main import app
from ai.api import workflow

flag = Path(os.environ["TEST_ARM"])
original = workflow.use_evidence_path


def paired(*args):
    return flag.read_text("ascii") == "new" and original(*args)


workflow.use_evidence_path = paired
