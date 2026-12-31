"""Run the four local processes with separate credentials. Execute from repository root."""

import json
import os
import secrets
import subprocess
import sys
import socket
import time
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
import pika
from dotenv import dotenv_values

PY = sys.executable


def stop_child(child):
    if child.poll() is not None:
        return
    # On Windows the venv launcher starts a second python.exe with inherited log handles.
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(child.pid), "/T", "/F"], capture_output=True, timeout=15
        )
    else:
        child.terminate()
    try:
        child.wait(8)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait()


COMPOSE = ["docker", "compose", "--env-file", ".env", "-f", "infra/compose.yaml"]
env = {**dotenv_values(".env"), **os.environ}


def broker(space, password):
    name = "worker_" + space
    queue = "docforge." + space
    connection = pika.BlockingConnection(
        pika.ConnectionParameters(
            "127.0.0.1", 15672, credentials=pika.PlainCredentials("docforge", env["DF_PASSWORD"])
        )
    )
    with connection:
        channel = connection.channel()
        channel.exchange_declare(queue, "direct", durable=True)
        channel.queue_declare(queue, durable=True)
        channel.queue_bind(queue, queue, "document.build.requested")
    ctl = COMPOSE + ["exec", "-T", "rabbitmq", "rabbitmqctl", "-q"]

    def invoke(*args, stdin=None):
        return subprocess.run([*ctl, *args], input=stdin, capture_output=True, timeout=50)

    # Use standard input so no passwords appear in the host command line.
    users = invoke("list_users")
    if users.returncode:
        raise RuntimeError("Cannot inspect dedicated broker")
    action = "change_password" if name.encode() in users.stdout.split() else "add_user"
    # Non-interactive docker exec does not provide a terminal for rabbitmqctl's password prompt.
    command = COMPOSE + [
        "exec",
        "-T",
        "rabbitmq",
        "sh",
        "-c",
        'read -r secret && exec rabbitmqctl -q "$1" "$2" "$secret"',
        "init",
        action,
        name,
    ]
    if subprocess.run(
        command, input=(password + "\n").encode(), capture_output=True, timeout=40
    ).returncode:
        raise RuntimeError("Cannot initialize queue account")
    if invoke("set_permissions", name, "^$", "^$", r"^docforge\." + space + "$").returncode:
        raise RuntimeError("Cannot restrict queue account")
    return name


def load_accounts(space):
    users = json.loads(Path("fixtures/spec/business/identities.json").read_text("utf8"))
    passwords = {u["id"]: secrets.token_urlsafe(15) for u in users}
    if space == "local":
        file = Path(".env.accounts")
        if not file.exists():
            file.write_text(json.dumps(passwords, indent=2), "utf8")
            file.chmod(0o600)
        passwords = json.loads(file.read_text("utf8"))
    return users, passwords


def check_ports():
    # create_server reuses TIME_WAIT sockets on POSIX but rejects active listeners.
    for port in [8000, 8080, 5173]:
        with socket.create_server(("127.0.0.1", port)):
            pass


@contextmanager
def services(space, mode, *, ocr=True, strategy=None, configure=None, inspect_logs=None):
    check_ports()
    if mode == "live" and space == "local" and env.get("GENERATION_MODEL") == "deepseek-flash":
        env.update(MODEL_PROVIDER="deepseek", MODEL_FALLBACK="ollama")
    if mode == "live" and not (
        env.get("MODEL_BASE_URL")
        and env.get("GENERATION_MODEL")
        and int(env.get("MODEL_MAX_CALLS", 0)) > 0
    ):
        raise RuntimeError("Set MODEL_BASE_URL, GENERATION_MODEL and MODEL_MAX_CALLS for live mode")
    strategy = (
        strategy
        or os.getenv("DF_STRATEGY")
        or (
            "hybrid"
            if space == "local" and Path(".tools/bge/model_quantized.onnx").exists()
            else "bm25"
        )
    )
    if strategy not in ("bm25", "hybrid", "rerank"):
        raise ValueError("Invalid retrieval strategy")
    users, accounts = load_accounts(space)
    import hashlib
    import yaml

    business = {
        k: json.loads(Path(f"fixtures/spec/business/{k}.json").read_text("utf8"))
        for k in ("trips", "claims", "rules")
    }
    business["documents"] = {}
    for d in yaml.safe_load(Path("fixtures/spec/documents.yaml").read_text("utf8"))["documents"][
        :5
    ]:
        path = Path("fixtures/generated") / d["path"]
        if path.exists():
            data = [
                hashlib.sha256(path.read_bytes()).hexdigest(),
                d["from"],
                d["until"] or "",
                d["revision"],
            ]
            business["documents"][d["fixtureId"]] = hashlib.sha256(
                json.dumps(data, separators=(",", ":")).encode()
            ).hexdigest()
    worker, api, mq = (secrets.token_hex(32) for _ in range(3))
    mq_name = broker(space, mq)
    base = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("DF_", "MODEL_", "GENERATION_", "VITE_"))
    }
    model = {k: v for k, v in env.items() if k.startswith(("MODEL_", "GENERATION_")) and v}
    if mode == "mock":
        model = {}
    commands = {
        "java": (
            ["java", "-jar", "backend/target/backend-0.1.0.jar", "--spring.profiles.active=m1"],
            dict(
                DF_SPACE=space,
                DF_PASSWORD=env["DF_PASSWORD"],
                DF_WORKER_TOKEN=worker,
                DF_AI_TOKEN=api,
                DF_IDENTITIES=json.dumps(users),
                DF_BUSINESS=json.dumps(business),
                DF_ACCOUNTS=json.dumps(accounts),
            ),
        ),
        "worker": (
            [PY, "-m", "ai.worker"],
            dict(
                DF_SPACE=space,
                DF_WORKER_TOKEN=worker,
                DF_MQ_USER=mq_name,
                DF_MQ_PASSWORD=mq,
                DF_OCR="1" if ocr else "0",
                DF_VECTOR="0" if strategy == "bm25" else "1",
                DF_PROCESS_MODEL=os.getenv("DF_PROCESS_MODEL", ""),
            ),
        ),
        "api": (
            [PY, "-m", "uvicorn", "ai.api.main:app", "--port", "8000", "--no-access-log"],
            dict(
                **model,
                DF_AI_TOKEN=api,
                DF_MODE=mode,
                DF_STRATEGY=strategy,
                DF_INFERENCE_TIMEOUT=env.get("DF_INFERENCE_TIMEOUT", "8"),
            ),
        ),
        "web": (
            ["node", "node_modules/vite/bin/vite.js"] + ([] if space == "local" else ["preview"]),
            {},
        ),
    }
    if configure:
        configure(commands)
    running = {}
    with TemporaryDirectory() as temp:
        try:
            for key, (cmd, settings) in commands.items():
                with (Path(temp) / key).open("wb") as log:
                    running[key] = subprocess.Popen(
                        cmd,
                        env={**base, **settings},
                        cwd="web" if key == "web" else ".",
                        stdout=log,
                        stderr=subprocess.STDOUT,
                    )
            for _ in range(120):
                for key, p in running.items():
                    if p.poll() is not None:
                        raise RuntimeError(key + " exited")
                try:
                    if (
                        httpx.get("http://127.0.0.1:5173/api/health", trust_env=False).status_code
                        == 200
                    ):
                        break
                except httpx.HTTPError:
                    pass
                time.sleep(1)
            else:
                raise RuntimeError("service readiness timed out")
            print("DocForge ready http://127.0.0.1:5173", flush=True)
            yield accounts, worker, api, running
            if inspect_logs:
                inspect_logs(Path(temp), [worker, api, mq, env["DF_PASSWORD"], *accounts.values()])
        except Exception:
            for key in running:
                for line in (
                    (Path(temp) / key).read_text("utf8", errors="replace").splitlines()[-100:]
                ):
                    if (
                        "Caused by:" in line or "io.docforge." in line or "Error:" in line
                    ) and not any(
                        token in line
                        for token in [worker, api, mq, env["DF_PASSWORD"], *accounts.values()]
                    ):
                        print(key, line[:220])
            raise
        finally:
            for p in running.values():
                stop_child(p)
            if space != "local":
                subprocess.run(
                    COMPOSE + ["exec", "-T", "rabbitmq", "rabbitmqctl", "delete_user", mq_name],
                    capture_output=True,
                    timeout=40,
                )


if __name__ == "__main__":
    if sys.argv[1:2] == ["live"] and len(sys.argv) == 3 and int(sys.argv[2]) > 0:
        limit = int(env.get("MODEL_MAX_CALLS") or 0)
        budget = int(sys.argv[2])
        env.update(
            MODEL_MAX_CALLS=str(min(limit, budget) if limit > 0 else budget),
            MODEL_MAX_INPUT="2048",
            MODEL_TIMEOUT="45",
        )
    with services("local", sys.argv[1] if len(sys.argv) > 1 else "mock") as (_, _, _, running):
        print("Local credentials: .env.accounts. Press Ctrl+C to stop.", flush=True)
        while all(p.poll() is None for p in running.values()):
            time.sleep(1)
