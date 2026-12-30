"""Per-version OCR checkpoints. Only successful pages survive a failed attempt."""

from functools import lru_cache
from hashlib import sha256
import json
import os
from pathlib import Path
from uuid import uuid4

import pymupdf


@lru_cache(maxsize=1)
def engine():
    from rapidocr_onnxruntime import RapidOCR

    return RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)


def recognize(page):
    scale = min(200 / 72, 3200 / max(page.rect.width, page.rect.height))
    pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csRGB)
    rows, _ = engine()(pix.tobytes("png"), use_cls=False)
    return [
        {
            "text": text.strip(),
            "confidence": round(float(score) * 10000),
            "polygon": [
                [round(x * 10000 / pix.width), round(y * 10000 / pix.height)] for x, y in points
            ],
        }
        for points, text, score in rows or []
        if text.strip() and score >= 0.6
    ]


def read_pages(pdf, version, enabled=True, root=Path(".ocr-cache")):
    folder = root / sha256(("rapid-v1:" + version).encode()).hexdigest()[:32]
    pages, boxes, failed = [], {}, []
    for number, page in enumerate(pdf, 1):
        text = page.get_text(sort=True).strip()
        if not text and enabled:
            cache = folder / f"{number}.json"
            try:
                if cache.exists():
                    lines = json.loads(cache.read_text("utf8"))
                else:
                    lines = recognize(page)
                    if lines:
                        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
                        tmp = folder / uuid4().hex[:10]
                        tmp.write_text(json.dumps(lines), encoding="utf8")
                        tmp.replace(cache)
                text = "\n".join(line["text"] for line in lines)
                boxes[number] = lines
            except Exception as error:
                print("OCR page", number, type(error).__name__, flush=True)
                cache.unlink(missing_ok=True)
        pages.append(text)
        if not text:
            failed.append(number)
    if not failed:
        for number in boxes:
            (folder / f"{number}.json").unlink(missing_ok=True)
    return pages, boxes, failed
