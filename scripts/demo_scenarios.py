"""Exercise the API in the isolated synthetic VM fixture. Never target a remote URL."""

import json
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener
from uuid import uuid4

from app.core.config import Settings
from app.knowledge.embedding import NoRedirect

API = "http://127.0.0.1:8000/api/v1"
ACTIONS = {
    "S01": ("SET_CONFIG", {"pool_size": 20}, "waiting_requests"),
    "S02": ("CLEAR_CACHE", {"namespace": "orders"}, "stale_orders"),
    "S03": ("RESTART", {}, "health_check_failures"),
}


def call(path, token=None, body=None, method=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    payload = json.dumps(body).encode() if body is not None else None
    request = Request(API + path, payload, headers, method=method)
    try:
        with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=15) as response:
            return json.load(response)
    except HTTPError as error:
        raise SystemExit(f"{path} returned HTTP {error.code}") from None


def login(name, role):
    password = Path(f"/task08/{role}-password").read_text(encoding="utf-8").strip()
    return call("/auth/login", body={"username": name, "password": password})["access_token"]


def wait_for(path, token, target):
    until = time.monotonic() + 150
    while time.monotonic() < until:
        record = call(path, token)
        if record["status"] == target:
            return record
        if record["status"] in {
            "FAILED",
            "REJECTED",
            "SKIPPED",
            "UNKNOWN",
            "STALE",
            "INSUFFICIENT_EVIDENCE",
        }:
            raise SystemExit(f"{path}: {record['status']}")
        time.sleep(1)
    raise SystemExit(f"{path}: timed out waiting for {target}")


def demonstrate(case, operator, reviewer):
    scenario = case["scenario"]
    kind, params, metric = ACTIONS[scenario]
    ticket = call(
        "/tickets", operator, {k: case[k] for k in ("title", "service_name", "description", "logs")}
    )
    path = "/tickets/" + ticket["id"]
    ticket = call(
        path + "/status",
        operator,
        {
            "expected_version": ticket["version"],
            "status": "IN_PROGRESS",
            "note": "合成场景开始排查",
        },
        "PATCH",
    )
    run = call(path + "/diagnostics", operator, {"expected_ticket_version": ticket["version"]})
    diagnostic = "/diagnostics/" + run["id"]
    run = wait_for(diagnostic, operator, "WAITING_REVIEW")
    report = run["result"]
    before = report["observation"]
    assert before["scenario"] == scenario and before["metrics"][metric] > 0
    assert report["decision_type"] == "ACTIONABLE" and report["proposed_action"] == kind
    assert run["evidence_snapshot"] and before["logs"]
    call(
        diagnostic + "/review",
        operator,
        {
            "decision": "APPROVE",
            "note": "合成场景诊断符合预期",
            "expected_run_version": run["run_version"],
            "expected_ticket_version": ticket["version"],
        },
    )
    wait_for(diagnostic, operator, "APPROVED")
    identifier = str(uuid4())
    action = "/operations/" + identifier
    call(
        diagnostic + "/operations",
        operator,
        {
            "operation_id": identifier,
            "kind": kind,
            "params": params,
            "reason": "复核合成指标后申请模拟操作",
            "resource_version": before["version"],
        },
    )
    call(action + "/review", reviewer, {"decision": "APPROVE", "comment": "隔离合成场景审批通过"})
    completed = wait_for(action, operator, "SUCCESS")
    assert completed["approval"] == "APPROVED"
    after = completed["after"]
    assert after["healthy"] and after["metrics"][metric] == 0
    assert call(path + "/simulation", operator) == {
        "version": before["version"] + 1,
        "state": after,
    }
    if scenario == "S01":
        assert after["config_version"] == 2 and after["config"]["max_db_connections"] == 20
    elif scenario == "S02":
        assert not after["cache"]["orders"]
        assert after["cache"]["products"] == completed["before"]["cache"]["products"]
    else:
        assert after["restart_count"] == 1 and after["service_status"] == "RUNNING"
    ticket = call(path, operator)
    assert ticket["status"] == "IN_PROGRESS"
    ticket = call(
        path + "/verifications",
        operator,
        {
            "expected_version": ticket["version"],
            "is_successful": True,
            "summary": f"合成场景复核 {metric}=0",
        },
    )
    assert ticket["status"] == "RESOLVED"
    closed = call(
        path + "/status",
        operator,
        {
            "expected_version": ticket["version"],
            "status": "CLOSED",
            "note": "合成场景验证完成",
        },
        "PATCH",
    )
    assert closed["status"] == "CLOSED"
    print(f"{scenario} {ticket['id']} {kind} {identifier} SUCCESS {metric}=0 CLOSED", flush=True)


def main():
    settings = Settings(_env_file=None)
    if (
        not __debug__
        or settings.sqlalchemy_url.database != "knowops_test"
        or settings.diagnostic_llm_backend != "mock"
        or settings.agent_checkpoint_schema != "task08_checkpoint"
    ):
        raise SystemExit("Requires a dedicated mock scenario database and enabled assertions")
    for attempt in range(30):
        try:
            operator = login("task08_demo", "operator")
            break
        except URLError:
            if attempt == 29:
                raise SystemExit("Local API unavailable") from None
            time.sleep(1)
    reviewer = login("scenario_reviewer", "reviewer")
    cases = call("/scenarios", operator)
    assert sorted(case["scenario"] for case in cases) == sorted(ACTIONS)
    for case in cases:
        demonstrate(case, operator, reviewer)


if __name__ == "__main__":
    main()
