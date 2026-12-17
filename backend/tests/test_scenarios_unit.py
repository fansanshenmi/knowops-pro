from types import SimpleNamespace
from uuid import uuid4

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from app.agent.graph import build_graph, local_assessment
from app.agent.llm import LLM
from app.agent.synthetic import CASES, FIELDS, ROOT, SCENARIOS, approved_piece, registered_context
from app.agent.tools import observe
from app.knowledge.parsing import chunks, parse
from app.simulation import initial


@pytest.mark.parametrize(
    ("key", "action", "probe"),
    [
        ("pool", "SET_CONFIG", "pool_metrics"),
        ("cache", "CLEAR_CACHE", "cache_metrics"),
        ("stall", "RESTART", "health_probe"),
    ],
)
def test_scenario_assessment_is_local(settings, key, action, probe):
    case = CASES[key]
    context = {field: case[field] for field in FIELDS}
    assert registered_context(SimpleNamespace(**context))[0] == key
    piece = chunks(parse(ROOT / case["source"], "text/plain"))[0]
    assert approved_piece(key, piece.content)
    observation = observe(4, initial(SCENARIOS[key]))

    class LocalTools:
        def call(self, name, state):
            if name == "get_ticket_context":
                return {"ticket_context": context, "observation": observation}
            assert name == "search_knowledge"
            return {"evidence": [{"chunk_id": str(uuid4()), "content": piece.content}]}

        def revalidate(self, evidence):
            return True

    class StrictLLM(LLM):
        def generate(self, ticket, evidence):
            assert ticket == context
            assert set(evidence[0]) == {"chunk_id", "content"}
            return super().generate(ticket, evidence)

    llm = StrictLLM(settings.model_copy(update={"diagnostic_llm_backend": "mock"}))
    graph = build_graph(LocalTools(), llm, InMemorySaver())
    result = graph.invoke({"run_id": str(uuid4())}, {"configurable": {"thread_id": str(uuid4())}})
    draft = result["diagnostic_draft"]
    assert draft["observation"] == observation
    assert draft["decision_type"] == "ACTIONABLE"
    assert draft["proposed_action"] == action
    assert probe in draft["tool_calls"]
    assert "MOCK" in draft["summary"]
    assert local_assessment({**observation, "metrics": {}}) == ("NEEDS_MANUAL_REVIEW", None)
    assert local_assessment({**observation, "healthy": True}) == ("ADVICE_ONLY", None)
