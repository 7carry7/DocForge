"""Map colloquial policy questions to search vocabulary, never to answers."""

import re

# Domain context is required for ambiguous verbs such as 刷卡 and 再看.
RULES = (
    (
        r"忘记?打卡|漏打卡|忘记?刷卡|补打?卡|漏刷",
        (
            (r"出完差|出差|差旅|公干", "出差"),
            (r"回来|返回|返岗|回公司|回岗", "返岗"),
            (r"补|漏|忘", "补卡"),
        ),
    ),
    (
        r"打卡|刷卡|考勤|签到|签退",
        (
            (r"离开工位|下班|离岗|签退", "离岗"),
            (r"上班|到岗|签到", "到岗"),
            (r"打卡|刷卡|签到|签退", "打卡"),
        ),
    ),
    (
        r"票据|发票|报销单|凭证",
        (
            (r"再看|再审|复审|复查|复核|二次审核|重新审核|核对", "复核"),
            (r"票据|发票|报销单|凭证", "票据"),
        ),
    ),
    (
        r"职级|岗位级别|职位等级",
        (
            (r"不清楚|不知道|不确定|未知|不明|不太清楚", "未知"),
            (r"找谁|问谁|找哪|问哪|咨询|联系|找什么", "咨询"),
            (r"职级|岗位级别|职位等级", "职级"),
        ),
    ),
)


def concepts(question):
    q = re.sub(r"\s+", "", question)
    for domain, rules in RULES:
        if re.search(domain, q):
            words = tuple(word for pattern, word in rules if re.search(pattern, q))
            if len(words) >= 2:
                return words
    return ()


def focus(items, words):
    """Prefer the child containing the concepts together; never cite parent text."""

    def score(text):
        return sum(word in text for word in words)

    candidates = []
    for item in items:
        text = item["text"]
        if score(text) < 2:
            continue
        # Narrow long enumerations only when one complete sentence contains
        # the whole intent. Keep the original evidence ID and verbatim wording.
        if len(text) > 400:
            sentences = re.findall(r"[^。！？\n]+[。！？]", text)
            exact = [s for s in sentences if score(s) == len(words)]
            if len(exact) == 1:
                text = exact[0].strip()
        candidates.append(dict(item, text=text, context=""))
    return sorted(candidates, key=lambda item: score(item["text"]), reverse=True)
