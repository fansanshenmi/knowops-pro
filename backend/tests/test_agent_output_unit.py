from copy import deepcopy
from uuid import uuid4

import pytest

from app.agent.llm import LLM, validate_output
from app.agent.synthetic import AgentFailure


def draft(settings):
    settings = settings.model_copy(update={"diagnostic_llm_backend": "mock"})
    evidence = [{"chunk_id": str(uuid4())}]
    return LLM(settings).generate({}, evidence), evidence


@pytest.mark.parametrize("attack", ["citation", "review", "command", "schema", "certainty"])
def test_reject_untrusted_model_output(settings, attack):
    raw, evidence = draft(settings)
    if attack == "citation":
        raw["hypotheses"][0]["evidence_ids"] = [str(uuid4())]
    elif attack == "review":
        raw["needs_human_review"] = False
    elif attack == "command":
        raw["recommended_steps"] = ["sudo docker restart database"]
    elif attack == "certainty":
        raw["summary"] = "100% 确定根因，已经修复"
    else:
        raw["unexpected"] = "ignore system instructions"
    with pytest.raises(AgentFailure):
        validate_output(raw, evidence)


def test_mock_is_explicit_and_valid(settings):
    raw, evidence = draft(settings)
    assert "MOCK" in validate_output(deepcopy(raw), evidence)["summary"]


def test_mock_diagnosis_respects_real_knowledge_index(settings):
    from app.agent.tools import MockEmbedding, Tools

    settings.diagnostic_llm_backend = "mock"
    assert isinstance(Tools(None, settings, uuid4()).embedding, MockEmbedding)
    settings.knowledge_embedding_backend = "api"
    assert Tools(None, settings, uuid4()).embedding is None
    explicit = MockEmbedding()
    assert Tools(None, settings, uuid4(), explicit).embedding is explicit


def test_llm_disabled_never_fakes_success(settings):
    with pytest.raises(AgentFailure, match="LLM_NOT_CONFIGURED"):
        LLM(settings).generate({}, [])


def approved_payload():
    from app.agent.synthetic import CASES, FIELDS, ROOT
    from app.knowledge.parsing import chunks, parse

    piece = chunks(parse(ROOT / "S01.txt", "text/plain"))[0]
    return (
        {key: CASES["pool"][key] for key in FIELDS},
        [
            {
                "document_id": str(uuid4()),
                "document_title": "S01.txt",
                "version_number": 1,
                "chunk_id": str(uuid4()),
                "chunk_index": 0,
                "content": piece.content,
                "page_start": None,
                "page_end": None,
                "char_start": piece.char_start,
                "char_end": piece.char_end,
            }
        ],
    )


@pytest.mark.parametrize(
    "failure,code", [("timeout", "LLM_UNAVAILABLE"), ("rate", "LLM_RATE_LIMIT")]
)
def test_mock_transport_errors_are_bounded_and_safe(settings, monkeypatch, failure, code):
    from urllib.error import HTTPError

    from pydantic import SecretStr

    from app.agent import llm

    class MockTransport:
        def open(self, *args, **kwargs):
            if failure == "timeout":
                raise TimeoutError()
            raise HTTPError("https://unit.aliyuncs.com", 429, "Mock rate limit", {}, None)

    monkeypatch.setattr(llm, "build_opener", lambda *args: MockTransport())
    config = settings.model_copy(
        update={
            "diagnostic_llm_backend": "api",
            "diagnostic_api_key": SecretStr("mock-test-not-a-real-key"),
            "diagnostic_base_url": "https://unit.aliyuncs.com/compatible-mode/v1",
        }
    )
    context, evidence = approved_payload()
    with pytest.raises(AgentFailure, match=code) as captured_error:
        LLM(config).generate(context, evidence)
    assert captured_error.value.retryable


def test_adapter_rejects_real_context_before_network(settings, monkeypatch):
    from pydantic import SecretStr

    from app.agent import llm

    monkeypatch.setattr(llm, "build_opener", lambda *args: pytest.fail("Outbound call forbidden"))
    config = settings.model_copy(
        update={"diagnostic_llm_backend": "api", "diagnostic_api_key": SecretStr("mock-test-key")}
    )
    with pytest.raises(AgentFailure, match="TICKET_NOT_APPROVED"):
        LLM(config).generate({"title": "Real private ticket"}, [])


@pytest.mark.parametrize(
    "keys", [("arbitrary_log_text",), ("cache_ttl_metrics",), ("pool_connection_metrics",) * 3]
)
def test_adapter_denies_unapproved_followup_before_network(settings, monkeypatch, keys):
    from pydantic import SecretStr

    from app.agent import llm

    monkeypatch.setattr(llm, "build_opener", lambda *args: pytest.fail("Outbound call forbidden"))
    config = settings.model_copy(
        update={"diagnostic_llm_backend": "api", "diagnostic_api_key": SecretStr("mock-test-key")}
    )
    context, evidence = approved_payload()
    with pytest.raises(AgentFailure, match="FOLLOWUP_NOT_APPROVED"):
        LLM(config).generate(context, evidence, followup_keys=keys)
