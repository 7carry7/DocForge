import socket
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
from scripts.services import stop_child

commands = {
    "api": [sys.executable, "-m", "uvicorn", "ai.api.main:app", "--port", "8000"],
    "worker": [sys.executable, "-m", "ai.worker"],
    "java": ["java", "-jar", "backend/target/backend-0.1.0.jar"],
    "web": ["node", "node_modules/vite/bin/vite.js"],
}


def smoke():
    for port in (8000, 8080, 5173):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", port))
    running = {}
    with TemporaryDirectory() as temp, httpx.Client(trust_env=False, timeout=4) as client:
        try:
            for name, cmd in commands.items():
                with (Path(temp) / name).open("wb") as log:
                    running[name] = subprocess.Popen(
                        cmd, cwd="web" if name == "web" else ".", stdout=log, stderr=subprocess.STDOUT
                    )
            for _ in range(90):
                for name, proc in running.items():
                    if proc.poll() is not None:
                        sys.exit(f"{name} exited {proc.returncode}")
                try:
                    web = "http://127.0.0.1:5173"
                    if (
                        "DocForge" in client.get(web).text
                        and client.get(web + "/api/health").json() == {"status": "UP", "python": "UP"}
                        and b"Worker READY" in (Path(temp) / "worker").read_bytes()
                    ):
                        print("Web -> Java -> Python UP, Worker READY")
                        return
                except (httpx.HTTPError, ValueError):
                    pass
                time.sleep(1)
            sys.exit("Service readiness timeout")
        finally:
            for proc in reversed(running.values()):
                stop_child(proc)


if __name__ == "__main__":
    smoke()
