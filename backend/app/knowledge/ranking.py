"""Bounded lexical retrieval and evidence filtering for the shared operations library."""

import re

from sqlalchemy import case, func, or_

# Match concepts once even when the text contains both languages.
_SYNONYMS = (
    ("探针", "probe"),
    ("路径", "path", "url"),
    ("健康", "health"),
    ("接口", "endpoint"),
    ("端口", "port"),
    ("就绪", "readiness"),
    ("存活", "liveness"),
    ("启动", "startup"),
    ("重启", "restart"),
    ("进程", "process"),
    ("数据库", "database"),
    ("连接池", "pool"),
    ("缓存", "cache"),
    ("超时", "timeout"),
)
_UNSUPPORTED = re.compile(
    r"(?:密码|口令|密钥)(?:是|为)?(?:什么|多少)|(?:损失|赔偿)(?:了)?多少钱|"
    r"(?:没有|缺少|无).{0,16}(?:日志|指标|证据).{0,16}(?:唯一|确定|断定)"
)
# Static runbooks cannot establish live measurements or attribute historical changes.
_FACT_REQUEST = re.compile(
    r"(?:当前|现在|目前|此刻|实时|本次|这次|今天|昨天|昨日|上周|上月|今年|去年|最近|过去)"
    r".{0,64}(?:多少|几个|几次|谁|哪位|哪个人|哪个.{0,6}人员)"
)
_PROCEDURE = re.compile(r"如何|怎么|怎样|为何|为什么|应当|应该|建议|需要|配置为|设置为")


def concepts(query):
    text = query.lower()
    words = re.findall(r"[a-z0-9_]{2,64}", text)
    groups = [
        group
        for group in _SYNONYMS
        if any(term in (words if term.isascii() else text) for term in group)
    ]
    known = {term for group in groups for term in group}
    groups.extend((word,) for word in dict.fromkeys(words) if word not in known)
    for run in re.findall(r"[\u4e00-\u9fff]+", text):
        for i in range(len(run) - 1):
            pair = run[i : i + 2]
            if pair not in known and pair not in {"怎么", "什么", "如何", "是否", "怎样", "为什么"}:
                groups.append((pair,))
                known.add(pair)
            if len(groups) >= 12:
                return groups[:12]
    return groups[:12]


def lexical_score(content, groups):
    text = func.lower(content)
    return sum(
        case((or_(*(func.strpos(text, term) > 0 for term in group)), 1), else_=0)
        for group in groups
    )


def unsupported(query):
    return bool(
        (_FACT_REQUEST.search(query) and not _PROCEDURE.search(query)) or _UNSUPPORTED.search(query)
    )


def evidence_candidates(query, rows):
    # Calibrated on synthetic v2. Distance is cosine distance, never a probability.
    if unsupported(query) or not any(row["distance"] <= 0.5 for row in rows):
        return []
    return [
        row
        for row in rows
        if row["distance"] <= 0.5 or (row["matches"] and row["distance"] <= 0.65)
    ]


def rerank(query, rows, top_k):
    ranked = []
    for row in evidence_candidates(query, rows):
        hit = dict(row)
        matches = hit.pop("matches")
        distance = hit["distance"]
        score = distance - 0.08 * min(matches, 4)
        ranked.append((score, distance, hit["chunk_id"], hit))
    return [item[-1] for item in sorted(ranked)[:top_k]]
