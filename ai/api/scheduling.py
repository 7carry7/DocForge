"""Bounded per-process admission. Never share prompts, answers or grants."""

from collections import deque
from contextlib import contextmanager, ExitStack
import os
import threading
import time

import httpx


class Busy(httpx.RequestError):
    """Local admission failed. This must not increment a provider circuit."""


class Lane:
    def __init__(self, slots, backlog):
        if slots < 1 or backlog < 0:
            raise ValueError("invalid concurrency limit")
        self.slots = slots
        self.backlog = backlog
        self.condition = threading.Condition()
        self.active = 0
        self.pending = deque()

    @contextmanager
    def acquire(self, deadline):
        start = time.monotonic()
        ticket = object()
        with self.condition:
            if self.active + len(self.pending) >= self.slots + self.backlog:
                raise Busy("model queue full")
            self.pending.append(ticket)
            self.condition.notify_all()
            try:
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise Busy("model queue deadline")
                    if self.pending[0] is ticket and self.active < self.slots:
                        self.active += 1
                        active = self.active
                        break
                    self.condition.wait(remaining)
            finally:
                self.pending.remove(ticket)
                self.condition.notify_all()
        try:
            yield active, round(1000 * (time.monotonic() - start), 3)
        finally:
            with self.condition:
                self.active -= 1
                self.condition.notify_all()


lanes = {
    name: Lane(int(os.getenv(key, default)), int(os.getenv("MODEL_QUEUE_SIZE", "10")))
    for name, key, default in [
        ("deepseek", "MODEL_DEEPSEEK_CONCURRENCY", "5"),
        ("ollama", "MODEL_OLLAMA_CONCURRENCY", "1"),
        ("default", "MODEL_DEFAULT_CONCURRENCY", "1"),
    ]
}
clients = {}


@contextmanager
def pools():
    # Each provider owns its own keep-alive pool, never a shared auth header.
    with ExitStack() as stack:
        try:
            for name, lane in lanes.items():
                limits = httpx.Limits(
                    max_connections=lane.slots,
                    max_keepalive_connections=lane.slots,
                    keepalive_expiry=30,
                )
                clients[name] = stack.enter_context(httpx.Client(trust_env=False, limits=limits))
            yield
        finally:
            clients.clear()
