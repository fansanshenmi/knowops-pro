"""Server-owned exact content registry. Client labels never authorize outbound data."""

import hashlib
import json
from pathlib import Path

from app.knowledge.parsing import chunks, parse

ROOT = Path(__file__).resolve().parents[1] / "knowledge" / "synthetic"
SCENARIOS = {"pool": "S01", "cache": "S02", "stall": "S03"}
CASES = {
    "pool": {
        "title": "SYNTHETIC Task05 数据库连接等待超时",
        "service_name": "synthetic-demo",
        "description": "合成实验：请求等待数据库连接超时，活跃连接达到上限，空闲连接持续减少。",
        "logs": "SYNTHETIC pool timeout; active=10 idle=0",
        "query": "数据库连接池耗尽如何排查？",
        "source": "S01.txt",
    },
    "cache": {
        "title": "SYNTHETIC Task05 缓存旧值",
        "service_name": "synthetic-demo",
        "description": "合成实验：数据库更新后缓存仍返回旧值，重复读取出现不一致。",
        "logs": "SYNTHETIC cache stale after database update",
        "query": "数据库更新了但缓存还是旧值怎么办？",
        "source": "S02.md",
    },
    "stall": {
        "title": "SYNTHETIC 服务临时卡顿",
        "service_name": "synthetic-demo",
        "description": "合成实验：服务进程存活，工作线程暂时阻塞，健康探针连续超时。",
        "logs": "SYNTHETIC stalled worker; probe timeouts=3",
        "query": "服务健康检查失败时要检查哪些配置？",
        "source": "D06.txt",
    },
    "unknown": {
        "title": "SYNTHETIC Task05 未知故障",
        "service_name": "synthetic-demo",
        "description": "合成实验：服务出现未确认现象，没有足够日志判断原因。",
        "logs": None,
        "query": "服务健康检查失败时要检查哪些配置？",
        "source": None,
    },
}
FIELDS = ("title", "service_name", "description", "logs")

# Task06 fixtures authored for synthetic-only diagnosis. No operator text is copied.
FOLLOWUPS = {
    "stall": {
        "stall_probe_trace": (
            "探针记录",
            "合成追踪：进程存活，探针连续三次响应超时。",
        ),
        "stall_worker_metrics": (
            "工作线程状态",
            "合成指标：线程暂时阻塞，未发现持续的 CPU 饱和。",
        ),
    },
    "pool": {
        "pool_connection_metrics": (
            "连接池占用指标",
            "合成指标：10 个连接全部占用，等待队列持续增长。",
        ),
        "pool_transaction_duration": (
            "事务耗时",
            "合成指标：两笔事务持续超过模拟查询超时阈值。",
        ),
    },
    "cache": {
        "cache_ttl_metrics": (
            "缓存剩余有效期",
            "合成指标：缓存剩余 TTL 为 300 秒，数据库已有新值。",
        ),
        "cache_invalidation_trace": (
            "缓存失效事件追踪",
            "合成追踪：数据库更新后未观察到缓存失效事件。",
        ),
    },
}


def approved_followups(case, keys):
    options = FOLLOWUPS.get(case, {})
    if len(keys) > 2 or any(not isinstance(key, str) or key not in options for key in keys):
        raise AgentFailure("FOLLOWUP_NOT_APPROVED")
    return [options[key][1] for key in keys]


def followup_options(case):
    return [{"key": key, "label": label} for key, (label, _) in FOLLOWUPS.get(case, {}).items()]


class AgentFailure(Exception):
    def __init__(self, code, retryable=False):
        super().__init__(code)
        self.code, self.retryable = code, retryable


def registered_context(ticket):
    context = {key: getattr(ticket, key) for key in FIELDS}
    for query_id, case in CASES.items():
        if context == {key: case[key] for key in FIELDS}:
            return query_id, context
    raise AgentFailure("TICKET_NOT_APPROVED_FOR_EXTERNAL_USE")


def approved_piece(query_id, content):
    source = CASES[query_id]["source"]
    if source is None:
        return False
    path = ROOT / source
    policy = json.loads((ROOT / "policy.json").read_text(encoding="utf-8"))
    if hashlib.sha256(path.read_bytes()).hexdigest() not in policy["source_sha256"]:
        raise AgentFailure("SYNTHETIC_POLICY_MISMATCH")
    mime = "text/markdown" if path.suffix == ".md" else "text/plain"
    return any(piece.content == content for piece in chunks(parse(path, mime)))
