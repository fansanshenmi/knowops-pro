from uuid import uuid4

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from app.agent.graph import build_graph
from app.agent.llm import LLM


class MockTools:
    def __init__(self, empty=False):
        self.evidence = [] if empty else [{"chunk_id": str(uuid4())}]
        self.calls = []

    def call(self, name, state):
        self.calls.append(name)
        if name == "get_ticket_context":
            return {"ticket_context": {"title": "MOCK"}, "tool_calls": 1}
        return {"evidence": self.evidence, "tool_calls": 2}

    def revalidate(self, evidence):
        return True


@pytest.mark.parametrize("decision", ["APPROVE", "REJECT"])
def test_mock_graph_interrupt_resume(settings, decision):
    tools = MockTools()
    llm = LLM(settings.model_copy(update={"diagnostic_llm_backend": "mock"}))
    graph = build_graph(tools, llm, InMemorySaver())
    config = {"configurable": {"thread_id": str(uuid4())}}
    result = graph.invoke({"run_id": str(uuid4()), "tool_calls": 0}, config)
    assert result["__interrupt__"]
    assert len(tools.calls) == 2
    result = graph.invoke(Command(resume=decision), config)
    assert result["review_decision"] == decision
    assert len(tools.calls) == 2  # Resuming does not repeat retrieval.


def test_mock_graph_no_evidence_never_calls_model(settings):
    class ForbiddenLLM:
        def generate(self, *args):
            pytest.fail("No evidence must short circuit before a model call")

    graph = build_graph(MockTools(empty=True), ForbiddenLLM(), InMemorySaver())
    result = graph.invoke({"run_id": str(uuid4())}, {"configurable": {"thread_id": str(uuid4())}})
    assert result["error_code"] == "INSUFFICIENT_EVIDENCE"
    assert "__interrupt__" not in result
