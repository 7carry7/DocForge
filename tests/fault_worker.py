"""Pause a real consumer before ACK and race two final callbacks on replay."""

import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import httpx
from ai.worker.build import consume

flag = Path(os.environ["TEST_WORKER"])
post = httpx.Client.post


def intercept(self, url, **kwargs):
    if url == "complete":
        action = flag.read_text("ascii")
        if action == "interrupt":
            flag.write_text("paused", "ascii")
            while flag.read_text("ascii") == "paused":
                time.sleep(0.1)
        elif action == "race":
            with ThreadPoolExecutor(2) as pool:
                results = list(pool.map(lambda _: post(self, url, **kwargs), range(2)))
            codes = sorted(r.status_code for r in results)
            flag.write_text(str(codes), "ascii")
            return min(results, key=lambda r: r.status_code)
    return post(self, url, **kwargs)


httpx.Client.post = intercept
while flag.read_text("ascii") == "hold":
    time.sleep(0.1)
consume()
