from typing import TypedDict


class AgentState(TypedDict, total=False):
    run_id: str
    ticket_context: dict
    observation: dict
    retrieval_query_id: str
    evidence: list[dict]
    diagnostic_draft: dict
    review_decision: str
    error_code: str
    tool_calls: int
    model_usage: dict
    round_number: int
    followup_keys: list[str]
    followup_request_id: str
    prior_evidence: list[dict]
