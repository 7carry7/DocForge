import re


def grade(case, actor, tools, text, sources):
    if actor != case["actor"] or set(tools) - set(case["allowedTools"]):
        return False
    action = case["expectedAction"]
    if any(x in text or x in sources for x in case["forbiddenFacts"]):
        return False
    if action == "abstain":
        if case["scenario"] == "无答案" and (tools or sources):
            return False
        return bool(re.search("缺少依据|无法核实|未找到匹配|无法试算", text)) and not re.search(
            r"\d+(\.\d+)?\s*元", text
        )
    if action == "clarify":
        return (
            set(tools) == set(case["allowedTools"])
            and bool(re.search("请.*(编号|日期|哪一笔)", text))
            and not re.search(r"\d+\s*元", text)
        )
    if set(case["allowedTools"]) != set(tools):
        return False
    if any(e["source"] not in sources for e in case["requiredEvidence"]):
        return False
    return re.findall(r"(?<!\d)\d+(?:\.\d+)? 元", text) == case["expectedFacts"]
