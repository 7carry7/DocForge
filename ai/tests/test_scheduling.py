from concurrent.futures import ThreadPoolExecutor
import time
import threading

import pytest
import httpx
from ai.api import breakers, scheduling, qa
from ai.api.scheduling import Busy, Lane


def test_fifo_and_no_leak():
    lane = Lane(1, 2)
    order = []

    def worker(n):
        with lane.acquire(time.monotonic() + 3):
            order.append(n)
            if n == 1:
                raise ValueError()

    with ThreadPoolExecutor(2) as pool:
        with lane.acquire(time.monotonic() + 3):
            a = pool.submit(worker, 1)
            with lane.condition:
                assert lane.condition.wait_for(lambda: len(lane.pending) == 1, 1)
            b = pool.submit(worker, 2)
            with lane.condition:
                assert lane.condition.wait_for(lambda: len(lane.pending) == 2, 1)
            with pytest.raises(Busy, match="full"):
                worker(3)
        with pytest.raises(ValueError):
            a.result()
        b.result()
    assert order == [1, 2] and lane.active == 0 and not lane.pending


def setup_model(monkeypatch):
    monkeypatch.setenv("MODEL_PROVIDER", "deepseek")
    monkeypatch.setenv("MODEL_FALLBACK", "ollama")
    monkeypatch.setenv("MODEL_MAX_CALLS", "50")
    monkeypatch.setattr(qa, "_calls", 0)
    monkeypatch.setattr(breakers, "models", {k: breakers.Circuit() for k in breakers.models})


def test_queue_timeout_not_charged_or_counted_as_outage(monkeypatch):
    setup_model(monkeypatch)
    lane = Lane(1, 1)
    monkeypatch.setitem(scheduling.lanes, "deepseek", lane)
    with lane.acquire(time.monotonic() + 1):
        with pytest.raises(Busy, match="deadline"):
            qa.complete("test", 0.01)
    assert lane.active == 0 and not lane.pending and qa._calls == 0
    assert breakers.models["deepseek", "answer"].failures == 0


def test_saturation_and_backup_isolation(monkeypatch):
    setup_model(monkeypatch)
    lane = Lane(1, 0)
    monkeypatch.setitem(scheduling.lanes, "deepseek", lane)
    monkeypatch.setattr(qa, "invoke", lambda name, *args: name)
    usage = {}
    with lane.acquire(time.monotonic() + 1):
        assert qa.complete("text", 1, usage=usage) == "ollama"
    assert usage["fallbackReason"] == "Busy" and qa._calls == 1
    assert qa.complete("text", 1) == "deepseek"


def test_concurrent_tasks_share_limit(monkeypatch):
    setup_model(monkeypatch)
    monkeypatch.setitem(scheduling.lanes, "deepseek", Lane(3, 30))
    lock = threading.Lock()
    running = peak = 0

    def model(name, prompt, *args):
        nonlocal running, peak
        with lock:
            running += 1
            peak = max(peak, running)
        time.sleep(0.02)
        with lock:
            running -= 1
        return prompt

    monkeypatch.setattr(qa, "invoke", model)
    with ThreadPoolExecutor(20) as pool:
        answers = list(
            pool.map(
                lambda n: qa.complete(str(n), 3, "answer" if n % 2 else "supervise"), range(30)
            )
        )
    assert answers == list(map(str, range(30))) and peak == 3 and qa._calls == 30


def test_pool_lifetime_and_auth(monkeypatch):
    setup_model(monkeypatch)
    monkeypatch.setenv("MODEL_BASE_URL", "https://example.invalid")
    monkeypatch.setenv("MODEL_API_KEY", "private")
    monkeypatch.setenv("GENERATION_MODEL", "deepseek-flash")
    calls = []

    def send(self, url, headers, json, timeout):
        calls.append(self)
        if "example.invalid" in url:
            assert headers.get("Authorization") and timeout <= 12
            raise httpx.ReadTimeout("offline")
        assert not headers
        return httpx.Response(
            200, request=httpx.Request("POST", url), json={"message": {"content": "{}"}}
        )

    monkeypatch.setattr(httpx.Client, "post", send)
    with scheduling.pools():
        for _ in range(2):
            usage = {}
            assert qa.complete("test", 45, usage=usage) == {}
            assert [d["provider"] for d in usage["dispatch"]] == ["deepseek", "ollama"]
    assert calls[0] is calls[2] and calls[1] is calls[3] and calls[0] is not calls[1]
    assert not scheduling.clients and all(c.is_closed for c in calls)
