"""Pure graph transitions; all business writes happen in the fenced worker boundary."""

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from app.agent.llm import validate_output
from app.agent.state import AgentState
from app.agent.synthetic import AgentFailure
from app.core.diagnostics import MAX_ROUNDS


def local_assessment(observation):
    if not observation or not observation["logs"]:
        return "NEEDS_MANUAL_REVIEW", None
    if observation["healthy"]:
        return "ADVICE_ONLY", None
    metrics = observation["metrics"]
    scenario = observation["scenario"]
    if (
        scenario == "S01"
        and metrics.get("waiting_requests", 0) > 0
        and metrics.get("idle_connections") == 0
        and 0 < metrics.get("active_connections", 0) < metrics.get("db_capacity", 0)
    ):
        return "ACTIONABLE", "SET_CONFIG"
    if scenario == "S02" and metrics.get("stale_orders", 0) > 0:
        return "ACTIONABLE", "CLEAR_CACHE"
    if scenario == "S03" and metrics.get("health_check_failures", 0) >= 3:
        return "ACTIONABLE", "RESTART"
    return "NEEDS_MANUAL_REVIEW", None


def build_graph(tools, llm, checkpointer):
    def load(state):
        return tools.call("get_ticket_context", state)

    def retrieve(state):
        return tools.call("search_knowledge", state)

    def assess(state):
        if state.get("prior_evidence") and not tools.revalidate(state["prior_evidence"]):
            raise AgentFailure("KNOWLEDGE_STALE")
        return {} if state["evidence"] else {"error_code": "INSUFFICIENT_EVIDENCE"}

    def generate(state):
        if not tools.revalidate(state["evidence"] + state.get("prior_evidence", [])):
            raise AgentFailure("KNOWLEDGE_STALE")
        keys = state.get("followup_keys", [])
        kwargs = (
            {"followup_keys": keys, "prior_evidence": state["prior_evidence"][-5:]} if keys else {}
        )
        draft = llm.generate(state["ticket_context"], state["evidence"], **kwargs)
        return {"diagnostic_draft": draft, "model_usage": getattr(llm, "usage", {})}

    def validate(state):
        draft = validate_output(state["diagnostic_draft"], state["evidence"])
        # Keep local resource observations separate from external requests and model output.
        observation = state.get("observation")
        draft["decision_type"], draft["proposed_action"] = local_assessment(observation)
        draft["tool_calls"] = ["get_ticket_context"]
        if observation:
            draft["observation"] = observation
            draft["tool_calls"].extend(["simulation_logs", observation["probe"]])
        draft["tool_calls"].append("search_knowledge")
        draft["risk_note"] = "模拟操作可能未解除故障，需独立审批并人工核验结果。"
        return {"diagnostic_draft": draft}

    def review(state):
        decision = interrupt({"run_id": state["run_id"], "kind": "DIAGNOSTIC_REVIEW"})
        if isinstance(decision, dict) and decision.get("action") == "FOLLOWUP":
            round_number = state.get("round_number", 1) + 1
            if round_number > MAX_ROUNDS or decision.get("round_number") != round_number:
                raise AgentFailure("FOLLOWUP_ROUND_INVALID")
            return {
                "review_decision": "FOLLOWUP",
                "round_number": round_number,
                "followup_keys": [*state.get("followup_keys", []), decision["key"]],
                "followup_request_id": decision["request_id"],
                "prior_evidence": [*state.get("prior_evidence", []), *state["evidence"]],
                "evidence": [],
                "diagnostic_draft": {},
                "tool_calls": 0,
            }
        if not isinstance(decision, str) or decision not in {"APPROVE", "REJECT"}:
            raise AgentFailure("REVIEW_DECISION_INVALID")
        return {"review_decision": decision}

    graph = StateGraph(AgentState)
    for name, node in (
        ("load_ticket", load),
        ("retrieve_evidence", retrieve),
        ("assess_evidence", assess),
        ("generate_diagnosis", generate),
        ("validate_diagnosis", validate),
        ("human_review", review),
    ):
        graph.add_node(name, node)
    graph.add_edge(START, "load_ticket")
    graph.add_edge("load_ticket", "retrieve_evidence")
    graph.add_edge("retrieve_evidence", "assess_evidence")
    graph.add_conditional_edges(
        "assess_evidence",
        lambda s: "end" if s.get("error_code") else "generate",
        {"end": END, "generate": "generate_diagnosis"},
    )
    graph.add_edge("generate_diagnosis", "validate_diagnosis")
    graph.add_edge("validate_diagnosis", "human_review")
    graph.add_conditional_edges(
        "human_review",
        lambda s: "continue" if s["review_decision"] == "FOLLOWUP" else "end",
        {"continue": "load_ticket", "end": END},
    )
    return graph.compile(checkpointer=checkpointer)
