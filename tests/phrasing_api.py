"""Test-only control for a paired baseline in the same service."""

import os
from pathlib import Path
from ai.api.main import app
from ai.api import qa
from ai.api.phrasing import concepts

flag = Path(os.environ["TEST_BASELINE"])
qa.concepts = lambda question: () if flag.exists() else concepts(question)
