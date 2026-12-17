"""Deterministic synthetic resources. The caller locks and versions each saved snapshot."""

from copy import deepcopy

_LOGS = {
    "S01": "连接池等待超时，10 个连接均已占用，数据库可用且无连接泄漏。",
    "S02": "订单数据已更新，缓存失效事件缺失，读取到旧版本。",
    "S03": "服务线程暂时阻塞，健康检查连续超时。",
}
_DB_CAPACITY = 30
_PEAK_DEMAND = 20
_LIMITS = {"max_db_connections": (10, _DB_CAPACITY), "request_timeout_ms": (500, 5000)}


def _measure(state: dict) -> None:
    capacity = state["config"]["max_db_connections"]
    demand = _PEAK_DEMAND if state["scenario"] == "S01" else 5
    waiting = max(0, demand - capacity)
    stale = int(state["cache"]["orders"].get("A", 2) != 2)
    stalled = state["service_status"] == "STALLED"
    state["metrics"] = {
        "db_capacity": _DB_CAPACITY,
        "active_connections": min(capacity, demand),
        "idle_connections": max(0, capacity - demand),
        "waiting_requests": waiting,
        "request_timeout_ms": state["config"]["request_timeout_ms"],
        "stale_orders": stale,
        "health_check_failures": 3 if stalled else 0,
    }
    state["healthy"] = not (waiting or stale or stalled)


def initial(scenario: str) -> dict:
    if scenario not in _LOGS:
        raise ValueError("INVALID_SCENARIO")
    state = {
        "scenario": scenario,
        "logs": [_LOGS[scenario]],
        "service_status": "STALLED" if scenario == "S03" else "RUNNING",
        "restart_count": 0,
        "config": {"max_db_connections": 10, "request_timeout_ms": 1000},
        "config_version": 1,
        "cache": {"orders": {"A": 1 if scenario == "S02" else 2, "B": 2}, "products": {"C": 1}},
        "cleared_count": 0,
    }
    _measure(state)
    return state


def _setting(params: dict) -> tuple[str, int]:
    if len(params) != 1:
        raise ValueError("INVALID_CONFIG")
    key, value = next(iter(params.items()))
    if key == "pool_size":
        key = "max_db_connections"
    if key not in _LIMITS or type(value) is not int:
        raise ValueError("INVALID_CONFIG")
    low, high = _LIMITS[key]
    if not low <= value <= high:
        raise ValueError("CONFIG_OUT_OF_RANGE")
    return key, value


def plan(state: dict, kind: str, params: dict) -> dict:
    if state.get("scenario") not in _LOGS or not isinstance(params, dict):
        raise ValueError("INVALID_OPERATION")
    if kind == "RESTART" and not params:
        return {"risk": "HIGH", "expected": "重启模拟服务并复查健康状态，持久故障仍会保留"}
    if kind == "CLEAR_CACHE" and params == {"namespace": "orders"} and state["scenario"] == "S02":
        return {"risk": "MEDIUM", "expected": "仅清空 orders 缓存，后续读取回源获取最新值"}
    if kind == "SET_CONFIG":
        key, value = _setting(params)
        metrics = state.get("metrics")
        if (
            state["scenario"] != "S01"
            or not isinstance(metrics, dict)
            or metrics.get("db_capacity") != _DB_CAPACITY
            or not state.get("config", {}).get("max_db_connections")
            or metrics.get("waiting_requests")
            != _PEAK_DEMAND - state["config"]["max_db_connections"]
            or metrics["waiting_requests"] <= 0
            or metrics.get("active_connections") != state["config"]["max_db_connections"]
            or metrics.get("idle_connections") != 0
        ):
            raise ValueError("INSUFFICIENT_CONFIG_EVIDENCE")
        return {"risk": "HIGH", "expected": f"将 {key} 调整为 {value}，复查等待队列"}
    raise ValueError("INVALID_OPERATION")


def apply(state: dict, kind: str, params: dict) -> dict:
    plan(state, kind, params)
    result = deepcopy(state)
    logs = result["logs"]
    if kind == "RESTART":
        logs.append(f"{result['service_status']} → RESTARTING → RUNNING")
        result["service_status"] = "RUNNING"
        result["restart_count"] += 1
    elif kind == "CLEAR_CACHE":
        orders = result["cache"]["orders"]
        result["cleared_count"] = len(orders)
        logs.append(f"清理 orders 缓存 {len(orders)} 条。")
        orders.clear()
    else:
        key, value = _setting(params)
        result["config"][key] = value
        result["config_version"] += 1
        logs.append(f"配置 {key} 已更新为 {value}。")
    _measure(result)
    logs.append("验证通过，服务健康。" if result["healthy"] else "验证未通过，故障仍存在。")
    result["logs"] = logs[-20:]
    return result
