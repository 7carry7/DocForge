"""Only launched by tests.m4. No runtime fault switches in the application."""

import os
import time
from pathlib import Path

import httpx
from fastapi import HTTPException
from ai.api.main import app
from ai.api import qa, workflow
from ai.shared import retrieval

flag = Path(os.environ["TEST_FAULT"])
original = retrieval.infer
generate = qa.generate
rpc = workflow.TravelClient.rpc
graph = workflow.run_graph


def fault():
    return flag.read_text("ascii").strip()


def inference(inputs, rank=False):
    if fault() == ("rerank" if rank else "vector"):
        raise TimeoutError()
    yield from original(inputs, rank)


def model(*args, **kwargs):
    if fault() == "model":
        raise httpx.ReadTimeout("model")
    if fault() == "citation":
        return dict(evidenceId="untrusted", answer="999999")
    return generate(*args, **kwargs)


def tools(self, *args, **kwargs):
    if fault() == "mcp":
        raise httpx.ReadTimeout("test")
    return rpc(self, *args, **kwargs)


def run(*args):
    key = fault()
    if key == "python":
        raise HTTPException(503)
    if key == "slow":
        time.sleep(4)
    os.environ["DF_STRATEGY"] = "rerank" if key.startswith("rerank") else "hybrid"
    return graph(*args)


workflow.run_graph = run
workflow.TravelClient.rpc = tools
retrieval.infer = inference
qa.generate = model
