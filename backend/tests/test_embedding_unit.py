import hashlib
import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from pydantic import SecretStr, ValidationError

from app.knowledge.embedding import ApiEmbedding, EmbeddingFailure
from app.schemas.knowledge import SearchRequest


@pytest.fixture
def adapter(settings, tmp_path):
    query = "合成问题"
    policy = tmp_path / "policy.json"
    policy.write_text(
        json.dumps(
            {
                "source_sha256": ["a" * 64],
                "query_sha256": [hashlib.sha256(query.encode()).hexdigest()],
            }
        )
    )
    settings.embedding_base_url = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    settings.embedding_api_key = SecretStr("synthetic-test-key-not-a-real-credential")
    settings.embedding_synthetic_manifest = policy
    return ApiEmbedding(settings)


def test_dimension_normalization_and_query_policy(adapter, monkeypatch):
    calls = []

    def response(texts):
        calls.extend(texts)
        return {
            "data": [{"index": i, "embedding": [2.0] + [0.0] * 1023} for i in range(len(texts))]
        }

    monkeypatch.setattr(adapter, "_request", response)
    assert adapter.encode(["合成问题"])[0] == [1.0] + [0.0] * 1023
    assert calls == ["合成问题"]
    with pytest.raises(EmbeddingFailure, match="EXTERNAL_QUERY_NOT_APPROVED"):
        adapter.encode(["unapproved private text"])
    with pytest.raises(EmbeddingFailure, match="EXTERNAL_SOURCE_NOT_APPROVED"):
        adapter.encode(["unapproved private text"], source_hash="b" * 64)
    assert len(calls) == 1


def test_query_cache_rechecks_policy_and_expires(adapter, monkeypatch):
    import app.knowledge.embedding as embedding

    calls = []
    monkeypatch.setattr(embedding, "_SHARDS", [(embedding.Lock(), embedding.OrderedDict())])
    monkeypatch.setattr(embedding, "monotonic", lambda: 0)

    def encode(texts):
        calls.append(texts)
        if len(calls) == 1:
            raise EmbeddingFailure("EMBEDDING_UNAVAILABLE")
        return [[1.0] + [0.0] * 1023]

    monkeypatch.setattr(adapter, "encode", encode)
    with pytest.raises(EmbeddingFailure):
        adapter.query_vector("合成问题")
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(adapter.query_vector, ["合成问题"] * 8))
    results[0][0] = 0
    assert adapter.query_vector("合成问题")[0] == 1
    assert len(calls) == 2
    monkeypatch.setattr(embedding, "monotonic", lambda: 601)
    adapter.query_vector("合成问题")
    assert len(calls) == 3
    adapter.policy["query_sha256"].clear()
    with pytest.raises(EmbeddingFailure, match="EXTERNAL_QUERY_NOT_APPROVED"):
        adapter.query_vector("合成问题")


@pytest.mark.parametrize(
    "vector", [[1.0] * 512, [0.0] * 1024, [float("nan")] * 1024, [True] * 1024]
)
def test_bad_vectors(adapter, monkeypatch, vector):
    monkeypatch.setattr(
        adapter, "_request", lambda texts: {"data": [{"index": 0, "embedding": vector}]}
    )
    with pytest.raises(EmbeddingFailure, match="EMBEDDING_RESPONSE_INVALID"):
        adapter.encode(["合成问题"])


def test_model_mismatch(adapter, monkeypatch):
    monkeypatch.setattr(adapter, "_request", lambda texts: {"model": "wrong-model", "data": []})
    with pytest.raises(EmbeddingFailure, match="EMBEDDING_RESPONSE_INVALID"):
        adapter.encode(["合成问题"])


@pytest.mark.parametrize(
    "data",
    [
        {"query": " "},
        {"query": "x", "top_k": 0},
        {"query": "x", "top_k": 21},
        {"query": "x", "top_k": True},
        {"query": "x", "top_k": "5"},
        {"query": "x", "unknown": 1},
    ],
)
def test_search_boundaries(data):
    with pytest.raises(ValidationError):
        SearchRequest(**data)


def test_dimension_from_environment(settings, monkeypatch):
    from app.core.config import Settings

    monkeypatch.setenv("EMBEDDING_DIMENSION", "1024")
    data = settings.model_dump(exclude={"embedding_dimension"})
    assert Settings(_env_file=None, **data).embedding_dimension == 1024
    monkeypatch.setenv("EMBEDDING_DIMENSION", "512")
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **data)


@pytest.mark.parametrize("status,retryable", [(401, False), (429, True), (503, True)])
def test_safe_http_failure_classification(adapter, monkeypatch, status, retryable):
    from urllib.error import HTTPError

    import app.knowledge.embedding as embedding

    class Unavailable:
        def open(self, *args, **kwargs):
            raise HTTPError("https://dashscope.aliyuncs.com", status, "synthetic", None, None)

    monkeypatch.setattr(embedding, "build_opener", lambda *args: Unavailable())
    with pytest.raises(EmbeddingFailure) as error:
        adapter.encode(["合成问题"])
    assert error.value.retryable is retryable
    assert str(error.value) in {"EMBEDDING_HTTP_ERROR", "EMBEDDING_RATE_LIMIT"}


def test_synthetic_manifest_matches_committed_bytes():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "app/knowledge/synthetic"
    policy = json.loads((root / "policy.json").read_text(encoding="utf-8"))
    actual = {
        hashlib.sha256(path.read_bytes()).hexdigest()
        for path in root.rglob("*")
        if path.suffix in {".txt", ".md", ".pdf"}
    }
    assert actual == set(policy["source_sha256"])
    dataset = json.loads((root / "evaluation.json").read_text(encoding="utf-8"))
    assert len(dataset["queries"]) == 42
    assert all(
        hashlib.sha256(item["query"].encode()).hexdigest() in policy["query_sha256"]
        for item in dataset["queries"]
    )
