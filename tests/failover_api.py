"""Test-only entrypoint. Inject transport errors before sending requests."""

import os
from pathlib import Path
import httpx
from ai.api.main import app
from ai.api import qa
from ai.api.tools import TravelClient

flag = Path(os.environ["TEST_FAULT"])
invoke, rpc = qa.invoke, TravelClient._rpc


def model(provider, prompt, timeout, task, usage, backup):
    fault = flag.read_text()
    if task == "answer" and (fault == "both" or fault == provider):
        raise httpx.ReadTimeout("injected")
    return invoke(provider, prompt, timeout, task, usage, backup)


def tool(*args):
    if flag.read_text() == "mcp":
        raise httpx.ReadTimeout("injected")
    return rpc(*args)


qa.invoke = model
TravelClient._rpc = tool
