"""Fixed synthetic retrieval evaluation. No target score is fabricated or enforced."""

import hashlib
import json
import os
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from uuid import UUID

from app.db.session import create_db_engine, create_session_factory
from app.knowledge.embedding import PIPELINE
from app.knowledge.parsing import parse
from app.knowledge.storage import FileStore
from app.models.knowledge import KnowledgeChunk, KnowledgeVersion


def evaluate(config, token, documents, root, request, *, holdout=False, expanded=False):
    if holdout and expanded:
        raise ValueError("Select a single evaluation dataset")
    path = root / (
        "expanded.json" if expanded else "holdout.json" if holdout else "evaluation.json"
    )
    dataset = json.loads(path.read_text(encoding="utf-8"))
    reverse = {identifier: source for source, identifier in documents.items()}
    engine = create_db_engine(config)
    sessions = create_session_factory(engine)
    records, latencies, recalls = [], [], []
    checked = correct = 0
    try:
        for item in dataset["queries"]:
            started = time.perf_counter()
            code, data = request(
                "POST", "/api/v1/knowledge/search", token, {"query": item["query"], "top_k": 5}
            )
            latency = (time.perf_counter() - started) * 1000
            assert code == 200, "Evaluation HTTP query failed"
            latencies.append(latency)
            sources = [reverse[hit["document_id"]] for hit in data["items"]]
            relevant = set(item["relevant_sources"])
            recall = len(relevant.intersection(sources)) / len(relevant) if relevant else None
            if recall is not None:
                recalls.append(recall)
            hits = []
            for hit in data["items"]:
                checked += 1
                with sessions() as session:
                    chunk = session.get(KnowledgeChunk, UUID(hit["chunk_id"]))
                    version = session.get(KnowledgeVersion, chunk.version_id)
                    original = parse(
                        FileStore(config.knowledge_storage_path).path(version.storage_key),
                        version.mime_type,
                    )
                    valid = (
                        chunk.content
                        == hit["content"]
                        == original.text[hit["char_start"] : hit["char_end"]]
                        and str(version.document_id) == hit["document_id"]
                        and version.version_number == hit["version_number"]
                        and (chunk.page_start, chunk.page_end)
                        == (hit["page_start"], hit["page_end"])
                    )
                correct += int(valid)
                hits.append(
                    {
                        key: hit[key]
                        for key in (
                            "document_id",
                            "version_number",
                            "chunk_id",
                            "chunk_index",
                            "distance",
                            "page_start",
                            "page_end",
                            "char_start",
                            "char_end",
                        )
                    }
                    | {"source": reverse[hit["document_id"]], "citation_valid": valid}
                )
            records.append(
                {**item, "recall_at_5": recall, "latency_ms": round(latency, 3), "hits": hits}
            )
        result = {
            "dataset_version": dataset["version"],
            "dataset_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "code_snapshot": os.environ.get("KNOWOPS_CODE_VERSION", "not-recorded"),
            "model": config.embedding_model,
            "dimension": 1024,
            "pipeline_version": PIPELINE,
            "created_at": datetime.now(UTC).isoformat(),
            "queries": len(records),
            "answerable_queries": len(recalls),
            "recall_at_5": statistics.mean(recalls),
            "citation_correctness": correct / checked if checked else None,
            "citation_checks": checked,
            "p50_ms": statistics.median(latencies),
            "p95_ms": statistics.quantiles(latencies, n=100, method="inclusive")[94],
            "latency_scope": "sequential HTTP: API or cached vector plus PostgreSQL retrieval",
            "answerable_empty": sum(bool(r["relevant_sources"]) and not r["hits"] for r in records),
            "no_evidence_queries": sum(not r["relevant_sources"] for r in records),
            "no_evidence_with_results": sum(
                not r["relevant_sources"] and bool(r["hits"]) for r in records
            ),
            "failed_recall_queries": [
                r["id"] for r in records if r["recall_at_5"] is not None and r["recall_at_5"] < 1
            ],
            "records": records,
        }
        assert correct == checked, "Source reference verification failed"
        return result
    finally:
        engine.dispose()


def benchmark_repeats(token, request, records, workers=4):
    """Replay warmed synthetic requests, checking that ranking remains stable."""

    def timed(record):
        start = time.perf_counter()
        status, data = request(
            "POST", "/api/v1/knowledge/search", token, {"query": record["query"], "top_k": 5}
        )
        elapsed = (time.perf_counter() - start) * 1000
        assert status == 200
        assert [h["chunk_id"] for h in data["items"]] == [h["chunk_id"] for h in record["hits"]]
        return elapsed

    with ThreadPoolExecutor(max_workers=workers) as pool:
        start = time.perf_counter()
        samples = list(pool.map(timed, records))
        duration = time.perf_counter() - start
    return {
        "workers": workers,
        "requests": len(samples),
        "p50_ms": statistics.median(samples),
        "p95_ms": statistics.quantiles(samples, n=100, method="inclusive")[94],
        "qps": len(samples) / duration,
    }
