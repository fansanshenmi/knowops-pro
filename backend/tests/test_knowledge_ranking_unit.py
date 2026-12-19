import hashlib
import json
from pathlib import Path

from app.knowledge.ranking import concepts, rerank


def hit(index, distance, matches):
    return {"chunk_id": index, "distance": distance, "matches": matches}


def test_lexical_expansion_and_bounded_query():
    groups = concepts("健康检查的探针路径和端口怎么配置？")
    for term in ("health", "probe", "path", "port"):
        assert any(term in group for group in groups)
    assert len(concepts(" ".join(f"item{i}" for i in range(200)))) <= 12


def test_rerank_preserves_cosine_distance_and_breaks_ties():
    rows = [hit(3, 0.4, 3), hit(1, 0.3, 0), hit(2, 0.4, 3), hit(4, 0.8, 10)]
    assert rerank("健康检查", rows, 2) == [
        {"chunk_id": 2, "distance": 0.4},
        {"chunk_id": 3, "distance": 0.4},
    ]
    assert rerank("天气预报", [hit(1, 0.78, 0)], 5) == []
    assert rerank("请问口令是什么", rows, 5) == []
    assert rerank("密码轮换后无法登录", rows, 5)
    assert rerank("如何排查", [], 5) == []


def test_holdout_is_separate_and_approved():
    root = Path(__file__).parents[1] / "app/knowledge/synthetic"
    original = json.loads((root / "evaluation.json").read_bytes())["queries"]
    extra = json.loads((root / "holdout.json").read_bytes())["queries"]
    expanded = json.loads((root / "expanded.json").read_bytes())["queries"]
    assert len(expanded) == 50
    assert sum(not q["relevant_sources"] for q in expanded) == 10
    extra += expanded
    policy = json.loads((root / "policy.json").read_bytes())
    corpus = {s["source"] for s in json.loads((root / "corpus.json").read_bytes())}
    for key in ("id", "query"):
        assert len({q[key] for q in original + extra}) == len(original) + len(extra)
    for q in extra:
        assert set(q["relevant_sources"]) <= corpus
        assert hashlib.sha256(q["query"].encode()).hexdigest() in policy["query_sha256"]


def test_static_manual_cannot_establish_live_or_historical_facts():
    rows = [hit(1, 0.1, 4)]
    for query in ("当前活动连接有多少？", "昨天谁调整了缓存？", "上周超时几次？"):
        assert not rerank(query, rows, 5)
    for query in ("如何查看当前有多少连接？", "现在应该设置多少连接？", "CPU打满怎样排查？"):
        assert rerank(query, rows, 5)
