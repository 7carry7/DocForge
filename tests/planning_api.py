"""Test-only Step 3 switch; the production router runs in both arms."""

import os
from pathlib import Path
from ai.api.main import app
from ai.api import multihop

original = multihop.solve
flag = Path(os.environ["TEST_ARM"])


def paired(*args, **kwargs):
    return original(*args, adaptive=flag.read_text("ascii") == "new", **kwargs)


multihop.solve = paired
