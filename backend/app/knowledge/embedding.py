"""OpenAI-compatible API adapter. Outbound content is restricted to approved synthetic data."""

import hashlib
import json
import math
from collections import OrderedDict
from threading import Lock
from time import monotonic
from typing import Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from app.core.config import Settings

PIPELINE = "api-v4:1024:normalize-v1:split350-50-v1"

# Cache only approved query vectors. Each shard serializes concurrent misses for a key.
_SHARDS = [(Lock(), OrderedDict()) for _ in range(32)]


class EmbeddingFailure(Exception):
    def __init__(self, code: str, retryable: bool = False):
        super().__init__(code)
        self.retryable = retryable


class EmbeddingAdapter(Protocol):
    def encode(self, texts: list[str], source_hash: str | None = None) -> list[list[float]]: ...


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise EmbeddingFailure("EMBEDDING_REDIRECT_FORBIDDEN")


class ApiEmbedding:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.base = (settings.embedding_base_url or "").rstrip("/")
        endpoint = urlsplit(self.base)
        if (
            endpoint.scheme != "https"
            or not (endpoint.hostname or "").endswith(".aliyuncs.com")
            or endpoint.username
            or endpoint.password
            or endpoint.query
            or endpoint.fragment
            or endpoint.port not in (None, 443)
            or not endpoint.path.endswith("/compatible-mode/v1")
        ):
            raise EmbeddingFailure("EMBEDDING_ENDPOINT_INVALID")
        if not settings.embedding_api_key or not settings.embedding_api_key.get_secret_value():
            raise EmbeddingFailure("EMBEDDING_NOT_CONFIGURED")
        try:
            self.policy = json.loads(
                settings.embedding_synthetic_manifest.read_text(encoding="utf-8")
            )
        except (OSError, ValueError):
            raise EmbeddingFailure("SYNTHETIC_POLICY_UNAVAILABLE") from None

    def query_vector(self, query: str) -> list[float]:
        digest = hashlib.sha256(query.encode()).hexdigest()
        if digest not in self.policy["query_sha256"]:
            raise EmbeddingFailure("EXTERNAL_QUERY_NOT_APPROVED")
        key = (self.base, self.settings.embedding_model, self.settings.embedding_dimension, digest)
        lock, cache = _SHARDS[hash(key) % len(_SHARDS)]
        with lock:
            entry = cache.get(key)
            if entry and monotonic() < entry[0]:
                cache.move_to_end(key)
                return list(entry[1])
            vector = self.encode([query])[0]
            cache[key] = (monotonic() + 600, tuple(vector))
            cache.move_to_end(key)
            if len(cache) > 8:
                cache.popitem(last=False)
            return vector

    def encode(self, texts, source_hash=None):
        if not texts or any(
            not isinstance(t, str) or not t.strip() or len(t) > 8000 for t in texts
        ):
            raise EmbeddingFailure("EMBEDDING_INPUT_INVALID")
        if source_hash is not None:
            if source_hash not in self.policy["source_sha256"]:
                raise EmbeddingFailure("EXTERNAL_SOURCE_NOT_APPROVED")
        elif any(
            hashlib.sha256(t.encode()).hexdigest() not in self.policy["query_sha256"] for t in texts
        ):
            raise EmbeddingFailure("EXTERNAL_QUERY_NOT_APPROVED")
        vectors = []
        for offset in range(0, len(texts), 10):
            batch = texts[offset : offset + 10]
            data = self._request(batch)
            try:
                if (
                    data.get("model", self.settings.embedding_model)
                    != self.settings.embedding_model
                ):
                    raise ValueError("model")
                rows = data["data"]
                if sorted(row["index"] for row in rows) != list(range(len(batch))):
                    raise ValueError("indices")
                for row in sorted(rows, key=lambda row: row["index"]):
                    vector = row["embedding"]
                    if len(vector) != 1024 or any(
                        isinstance(x, bool)
                        or not isinstance(x, (float, int))
                        or not math.isfinite(x)
                        for x in vector
                    ):
                        raise ValueError("dimension")
                    norm = math.sqrt(sum(x * x for x in vector))
                    if not math.isfinite(norm) or norm < 1e-12:
                        raise ValueError("zero")
                    vectors.append([x / norm for x in vector])
            except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
                raise EmbeddingFailure("EMBEDDING_RESPONSE_INVALID") from None
        return vectors

    def _request(self, texts):
        payload = json.dumps(
            {
                "model": self.settings.embedding_model,
                "input": texts,
                "dimensions": 1024,
                "encoding_format": "float",
            }
        ).encode()
        request = Request(
            self.base + "/embeddings",
            data=payload,
            headers={
                "Authorization": "Bearer " + self.settings.embedding_api_key.get_secret_value(),
                "Content-Type": "application/json",
            },
        )
        try:
            with build_opener(NoRedirect()).open(request, timeout=20) as response:
                body = response.read(4_000_001)
            if len(body) > 4_000_000:
                raise EmbeddingFailure("EMBEDDING_RESPONSE_TOO_LARGE")
            return json.loads(body)
        except HTTPError as error:
            raise EmbeddingFailure(
                "EMBEDDING_RATE_LIMIT" if error.code == 429 else "EMBEDDING_HTTP_ERROR",
                retryable=error.code == 429 or error.code >= 500,
            ) from None
        except (URLError, TimeoutError, OSError):
            raise EmbeddingFailure("EMBEDDING_UNAVAILABLE", retryable=True) from None
        except ValueError:
            raise EmbeddingFailure("EMBEDDING_RESPONSE_INVALID") from None
