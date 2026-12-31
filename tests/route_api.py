"""Sequential test harness. A single switch disables only recovery after abstention."""

from pathlib import Path
import os
from ai.api.main import app
from ai.api import qa
from ai.api.routing import bridge

flag = Path(os.environ["TEST_ARM"])
qa.bridge = lambda question, hits: bridge(question, hits) if flag.read_text() == "new" else []
