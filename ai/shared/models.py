"""Deterministic offline adapters and an opt-in HTTP readiness probe."""

import json
import math
import os
from hashlib import sha256

import httpx
from dotenv import load_dotenv


class MockModels:
    def generate(self, prompt: str) -> str:
        return "[mock] " + prompt[:64]

    def embed(self, text: str, dimension=1024) -> list[float]:
        raw = sha256(text.encode()).digest()
        return [raw[i % len(raw)] / 255 for i in range(dimension)]

    def rerank(self, query: str, documents: list[str]) -> list[int]:
        return sorted(range(len(documents)), key=lambda i: -len(set(documents[i]) & set(query)))


def probe(env, transport=None):
    base = env.get("MODEL_BASE_URL", "")
    budget = int(env.get("MODEL_MAX_CALLS", 0))
    timeout = float(env.get("MODEL_TIMEOUT", 10))
    limit = int(env.get("MODEL_MAX_INPUT", 512))
    dim = int(env.get("EMBEDDING_DIM", 1024))
    report = {
        "mode": "live-http",
        "maxCalls": budget,
        "timeoutSeconds": timeout,
        "maxInputChars": limit,
        "expectedDimension": dim,
        "models": {},
    }
    token = env.get("MODEL_API_KEY")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    tasks = {
        "generation": (
            "chat/completions",
            {"messages": [{"role": "user", "content": "你好"}], "max_tokens": 8},
        ),
        "embedding": ("embeddings", {"input": "住宿"}),
        "rerank": ("rerank", {"query": "住宿", "documents": ["酒店", "交通"]}),
    }
    for name, (path, payload) in tasks.items():
        model = env.get(name.upper() + "_MODEL")
        item = report["models"][name] = {"id": model, "status": "missing_config"}
        if not model or not base:
            continue
        if budget <= 0 or limit < 6:
            item["status"] = "budget_or_input_limit"
            continue
        budget -= 1
        try:
            with httpx.Client(timeout=timeout, transport=transport, trust_env=False) as client:
                response = client.post(
                    base.rstrip("/") + "/" + path, headers=headers, json={"model": model, **payload}
                )
                response.raise_for_status()
                result = response.json()
            if name == "embedding":
                vector = result["data"][0]["embedding"]
                item["dimension"] = len(vector)
                ok = len(vector) == dim and all(math.isfinite(x) for x in vector)
            elif name == "generation":
                ok = bool(result["choices"][0]["message"]["content"].strip())
            else:
                ok = result["results"][0]["index"] in (0, 1)
            item["status"] = "ok" if ok else "invalid_response"
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            item["status"] = "resource_limit" if code in (429, 503, 507) else f"http_{code}"
        except (httpx.HTTPError, ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
            item["status"] = type(exc).__name__
    return report


if __name__ == "__main__":
    load_dotenv(".env")
    print(json.dumps(probe(os.environ)))
