"""Independent per-process circuits with one recovery probe and stale-result fencing."""

import threading
import time
import httpx


class Circuit:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.lock = threading.Lock()
        self.failures = self.generation = 0
        self.until = 0

    def check(self):
        # Fast rejection before entering a queue. call() rechecks on dispatch.
        with self.lock:
            if self.until and self.clock() < self.until:
                raise OpenCircuit("dependency cooling down")

    def call(self, fn, *args, **kwargs):
        with self.lock:
            if self.until and self.clock() < self.until:
                raise OpenCircuit("dependency cooling down")
            probe = bool(self.until)
            if probe:
                self.until = float("inf")
            generation = self.generation
        failed = False
        try:
            return fn(*args, **kwargs)
        except httpx.HTTPStatusError as exc:
            failed = exc.response.status_code in (408, 429) or exc.response.status_code >= 500
            raise
        except (httpx.TransportError, TimeoutError, OSError):
            failed = True
            raise
        finally:
            with self.lock:
                if generation == self.generation:
                    if failed:
                        self.failures += 1
                        if self.failures >= 3 or probe:
                            self.generation += 1
                            self.until = self.clock() + 10
                    else:
                        self.failures = self.until = 0


class OpenCircuit(httpx.TransportError):
    pass


models = {
    (provider, task): Circuit()
    for provider in ("deepseek", "ollama")
    for task in ("answer", "supervise")
}
mcp = {
    method: Circuit()
    for method in ("initialize", "notifications/initialized", "tools/list", "tools/call")
}
