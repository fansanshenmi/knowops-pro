import json

import pytest

from app.simulation import apply, initial, plan


@pytest.mark.parametrize(
    ("scenario", "kind", "params", "risk"),
    [
        ("S01", "SET_CONFIG", {"pool_size": 20}, "HIGH"),
        ("S02", "CLEAR_CACHE", {"namespace": "orders"}, "MEDIUM"),
        ("S03", "RESTART", {}, "HIGH"),
    ],
)
def test_repair_is_reproducible_and_does_not_mutate_snapshot(scenario, kind, params, risk):
    state = initial(scenario)
    assert not state["healthy"]
    assert plan(state, kind, params)["risk"] == risk
    result = apply(state, kind, params)
    assert state == initial(scenario)
    assert result["healthy"]
    assert result["logs"] != state["logs"]
    assert json.loads(json.dumps(result)) == apply(initial(scenario), kind, params)


def test_cache_isolation():
    state = initial("S02")
    result = apply(state, "CLEAR_CACHE", {"namespace": "orders"})
    assert result["cache"]["products"] == state["cache"]["products"]
    assert result["cleared_count"] == len(state["cache"]["orders"]) == 2
    assert not result["cache"]["orders"]
    assert result["metrics"]["stale_orders"] == 0


@pytest.mark.parametrize("scenario", ["S01", "S02", "S03"])
def test_restart_only_fixes_transient_fault(scenario):
    state = initial(scenario)
    result = apply(state, "RESTART", {})
    assert result["restart_count"] == 1
    assert result["service_status"] == "RUNNING"
    assert "RESTARTING" in result["logs"][-2]
    assert result["healthy"] == (scenario == "S03")


def test_configuration_changes_are_measured_independently():
    state = apply(initial("S01"), "SET_CONFIG", {"request_timeout_ms": 5000})
    assert state["metrics"]["request_timeout_ms"] == 5000
    assert state["metrics"]["waiting_requests"] == 10
    state = apply(state, "SET_CONFIG", {"max_db_connections": 15})
    assert not state["healthy"]
    assert state["metrics"]["waiting_requests"] == 5
    state = apply(state, "SET_CONFIG", {"max_db_connections": 30})
    assert state["healthy"]
    assert state["metrics"]["idle_connections"] == 10
    assert state["config_version"] == 4


@pytest.mark.parametrize(
    "metric", ["db_capacity", "waiting_requests", "active_connections", "idle_connections"]
)
def test_incomplete_metrics_block_execution(metric):
    state = initial("S01")
    params = {"pool_size": 20}
    plan(state, "SET_CONFIG", params)
    del state["metrics"][metric]
    with pytest.raises(ValueError, match="INSUFFICIENT_CONFIG_EVIDENCE"):
        apply(state, "SET_CONFIG", params)


@pytest.mark.parametrize(
    ("scenario", "kind", "params"),
    [
        ("S02", "CLEAR_CACHE", {"namespace": "products"}),
        ("S02", "CLEAR_CACHE", {"namespace": "orders", "extra": 1}),
        ("S03", "SET_CONFIG", {"pool_size": 20}),
        ("S01", "RESTART", {"command": "arbitrary"}),
        ("S01", "SET_CONFIG", {"max_db_connections": 31}),
        ("S01", "SET_CONFIG", {"pool_size": 9}),
        ("S01", "SET_CONFIG", {"request_timeout_ms": 499}),
        ("S01", "SET_CONFIG", {"request_timeout_ms": 5001}),
        ("S01", "SET_CONFIG", {"pool_size": 20.0}),
        ("S01", "SET_CONFIG", {"pool_size": "20"}),
        ("S01", "SET_CONFIG", {"pool_size": 20, "max_db_connections": 20}),
        ("S01", "SET_CONFIG", {"unregistered": 20}),
        ("S01", "UNREGISTERED", {}),
    ],
)
def test_invalid_requests_do_not_change_state(scenario, kind, params):
    state = initial(scenario)
    for action in (plan, apply):
        with pytest.raises(ValueError):
            action(state, kind, params)
    assert state == initial(scenario)
