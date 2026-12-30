import base64
import threading
import os
import re
from functools import lru_cache
from pathlib import Path

import numpy as np

MODEL = "Xenova/bge-m3@4de13258:int8"
RERANK = "bge-reranker-v2-m3@9c4b71a8:int8"


@lru_cache(maxsize=2)
def load(rank):
    from tokenizers import Tokenizer
    import onnxruntime as ort

    root = Path(".tools/rerank" if rank else ".tools/bge")
    tokenizer = Tokenizer.from_file(str(root / "tokenizer.json"))
    tokenizer.enable_padding(pad_id=1, pad_token="<pad>")
    tokenizer.enable_truncation(max_length=256)
    options = ort.SessionOptions()
    options.intra_op_num_threads = 4
    filename = "model_quant.onnx" if rank else "model_quantized.onnx"
    return tokenizer, ort.InferenceSession(
        str(root / filename), options, providers=["CPUExecutionProvider"]
    )


def infer(inputs, rank=False):
    tokenizer, model = load(rank)
    for start in range(0, len(inputs), 8):
        tokens = tokenizer.encode_batch(inputs[start : start + 8])
        data = {
            "input_ids": np.asarray([t.ids for t in tokens], dtype=np.int64),
            "attention_mask": np.asarray([t.attention_mask for t in tokens], dtype=np.int64),
        }
        import onnxruntime as ort

        options = ort.RunOptions()
        timer = threading.Timer(
            float(os.getenv("DF_INFERENCE_TIMEOUT", "8")),
            setattr,
            args=(options, "terminate", True),
        )
        timer.start()
        try:
            output = model.run(None, data, options)[0]
        finally:
            timer.cancel()
        for row in output:
            if rank:
                yield float(row[0])
            else:
                v = row[0] / np.linalg.norm(row[0])
                if v.shape != (1024,) or not np.isfinite(v).all():
                    raise ValueError("invalid embedding")
                yield base64.b64encode(v.astype(">f4").tobytes()).decode()


def vector(query, strategy):
    if strategy != "bm25":
        try:
            return next(infer([query]))
        except Exception as exc:
            print("embedding fallback", type(exc).__name__, flush=True)
    return ""


def select(query, items, strategy, budget=2400):
    pool = items[:12]
    if strategy == "rerank" and pool:
        try:
            scores = list(infer([(query, i["text"]) for i in pool], True))
            for item, score in zip(pool, scores, strict=True):
                item["rerank"] = score
            pool = sorted(pool, key=lambda i: -i["rerank"])
        except Exception as exc:
            print("rerank fallback", type(exc).__name__, flush=True)
    # A range that explicitly covers the requested grade is a prerequisite for
    # interpreting a tiered rate. Keep one such source in the five-item budget.
    grade = re.search(r"P(\d{1,3})(?!\d)", query, re.I)
    if grade:
        for i, hit in enumerate(pool):
            bounds = re.search(
                r"P(\d{1,3})[～~至-]P(\d{1,3})\s*为[一二三四五六七八九十]+档", hit["text"]
            )
            if bounds and int(bounds[1]) <= int(grade[1]) <= int(bounds[2]):
                if i >= 5:
                    pool.insert(4, pool.pop(i))
                break
    selected = []
    for item in pool[:5]:
        parent = item.get("location", {}).get("parentText", "")
        if previous := item.get("location", {}).get("previousRow"):
            parent = previous + "\n" + parent
        if parent and item["text"] in parent and len(parent) <= budget:
            item = dict(item, context=parent)
            budget -= len(parent)
        selected.append(item)
    return selected
