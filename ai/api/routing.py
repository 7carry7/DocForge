"""Recover implicit joins after a verified single-clause abstention."""

import re
from collections import defaultdict


def grams(text, size):
    return {
        part[i : i + size]
        for part in re.findall(r"[\w]+", text.casefold())
        for i in range(len(part) - size + 1)
    }


def bridge(question, hits):
    """Require a query anchor and an unasked, cross-source lexical connection."""
    words = grams(question, 2)
    index = defaultdict(set)
    rows = []
    for hit in hits[:12]:
        source = hit.get("location", {}).get("source")
        text = hit["text"]
        if not source:
            continue
        terms = grams(text, 3) - grams(question, 3)
        rows.append((len(words & grams(text, 2)), source, text, terms))
        for term in terms:
            index[term].add(source)
    if not rows:
        return []
    # Do not promote a less relevant row simply because it happens to be connected.
    best = max(r[0] for r in rows)
    if best < 2:
        return []
    for score, source, text, terms in rows:
        if score != best:
            continue
        rare = {t for t in terms if len(index[t]) == 2}
        neighbors = [other for _, doc, other, tokens in rows if source != doc and rare & tokens]
        if neighbors:
            return [s[:150] for s in [text, *neighbors[:3]]]
    return []
