import os
import signal
from threading import Event

if os.getenv("DF_WORKER_TOKEN"):
    from .build import consume

    consume()

stop = Event()
for sig in (signal.SIGINT, signal.SIGTERM):
    signal.signal(sig, lambda *_: stop.set())
print("DocForge Worker READY (M0 idle)", flush=True)
stop.wait()
