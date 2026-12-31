"""Build proof pairs for lodging rates. Only Java derives the displayed facts."""

import calendar
import re
from datetime import date

GRADE = re.compile(r"(?i)P(\d{1,3})(?!\d)")
TIER = re.compile(r"[一二三四五六七八九十]档")
MAPPING = re.compile(r"P(\d+)[～~至-]P(\d+)\s*为([一二三四五六七八九十]档)")
DATES = re.compile(r"(?:(20\d\d)[年-])?(\d{1,2})(?:月(底|初|\d{1,2}日?)?|-([0-9]{1,2}))")


def dates(q):
    year = 2026  # fixed synthetic business clock
    result = []
    for y, m, d, iso in DATES.findall(q):
        year = int(y or year)
        month = int(m)
        day = (
            calendar.monthrange(year, month)[1]
            if d == "底"
            else int(iso or (d.rstrip("日") if d and d != "初" else 1))
        )
        result.append(date(year, month, day).isoformat())
    return result


def joint(question, search, timeline):
    q = re.sub(r"\s+", "", question)
    grades = GRADE.findall(q)
    tiers = TIER.findall(q)
    if not re.search("住宿|每晚|限额|住.*晚", q) and not tiers:
        return None
    try:
        days = dates(q)
    except ValueError:
        return {}
    if not grades and len(days) < 2:
        return None
    timeline["route"] = "joint"
    if len(grades) > 1 or len(days) > 2 or len(tiers) > 1:
        return {}
    refs = []
    if grades:
        if len(days) > 1:
            return {}
        days = days or ["2026-06-15"]
        n = int(grades[0])
        mappings = []
        for item in search(f"P{n} 职级映射 为 档", days[0]):
            match = MAPPING.search(item["text"])
            if match and int(match[1]) <= n <= int(match[2]):
                mappings.append((match[3], item))
        if not mappings:
            return {}
        if len({t for t, _ in mappings}) != 1 or tiers and tiers[0] != mappings[0][0]:
            return {"notice": "CONFLICT"}
        tier, mapping = mappings[0]
        refs.append(dict(evidenceId=mapping["evidenceId"], date=days[0]))
    else:
        if not tiers:
            return {"notice": "NEED_TIER"}
        tier = tiers[0]
        days = sorted(days)
        if days[0] == days[1]:
            return {}
    # Remove grade and temporal tokens so they cannot displace the city row.
    query = GRADE.sub("", DATES.sub("", q))
    query = re.sub(
        r"住宿|限额|去|提高|上限|报销|多少|分别|钱|最多|每晚|一晚|[，？?到和的在住报是]", " ", query
    )
    city = None
    for day in days:
        candidates = {}
        for item in search(f"{query} {tier} 住宿限额", day):
            loc = item["location"]
            label = loc.get("rowLabel")
            if (
                loc.get("kind") == "xlsx"
                and label
                and label in q
                and loc.get("unit") == "元/人/晚"
                and loc.get("headers", [])[-1:] == [tier]
            ):
                candidates[(label, loc["value"])] = item
        if not candidates:
            return {}
        if len(candidates) != 1:
            return {"notice": "CONFLICT"}
        (label, _), cell = next(iter(candidates.items()))
        if city and label != city:
            return {}
        city = label
        refs.append(dict(evidenceId=cell["evidenceId"], date=day))
    return {"joint": refs}
