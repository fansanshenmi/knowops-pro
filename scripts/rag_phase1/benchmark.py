"""Frozen VM comparison against the active synthetic library. Read-only database access."""

import json
import math
import random
import statistics
import sys
import time
from collections import defaultdict

from build import HERE, ROOT, digest
from sqlalchemy import select, text

from app.core.config import Settings
from app.db.session import create_db_engine, create_session_factory
from app.knowledge.embedding import PIPELINE, ApiEmbedding, EmbeddingFailure
from app.knowledge.parsing import chunks, parse
from app.knowledge.ranking import evidence_candidates, rerank, unsupported
from app.models.knowledge import KnowledgeChunk, KnowledgeDocument, KnowledgeVersion
from app.services.knowledge_search import candidates

MODES = ("keyword", "vector", "hybrid", "rerank")


def retrieve(session, cfg, query, vector, mode):
    rows = candidates(
        session, query, vector, cfg, None, 5, mode="hybrid" if mode == "rerank" else mode
    )
    if mode == "rerank":
        return rerank(query, rows, 5)
    if unsupported(query):
        return []
    if mode == "keyword":
        return rows
    if mode == "vector":
        return [r for r in rows if r["distance"] <= 0.5]
    # Reciprocal rank fusion over the same two 20-chunk lists, before the final cutoff.
    by_distance = sorted(rows, key=lambda r: (r["distance"], r["chunk_id"]))
    by_words = sorted((r for r in by_distance if r["matches"]), key=lambda r: -r["matches"])
    score = defaultdict(float)
    for ranking in (by_distance, by_words):
        for rank, row in enumerate(ranking[:20], 1):
            score[row["chunk_id"]] += 1 / (60 + rank)
    eligible = evidence_candidates(query, by_distance)
    return sorted(eligible, key=lambda r: -score[r["chunk_id"]])[:5]


def metrics(expected, hits):
    expected = set(expected)
    if not expected:
        return {"rejected": int(not hits)}
    seen = set()
    ranks = []
    for rank, source in enumerate(hits, 1):
        if source in expected and source not in seen:
            ranks.append(rank)
            seen.add(source)
    return {
        **{f"r{k}": len(expected.intersection(hits[:k])) / len(expected) for k in (1, 3, 5)},
        "p5": len(ranks) / 5,
        "mrr5": 1 / ranks[0] if ranks else 0,
        "ndcg5": sum(1 / math.log2(i + 1) for i in ranks)
        / sum(1 / math.log2(i + 2) for i in range(min(5, len(expected)))),
        "false_reject": int(not hits),
    }


def audit(session, cfg):
    identity = session.execute(text("select current_database(), current_schema()")).one()
    if tuple(identity) != ("knowops_test", "public"):
        raise RuntimeError("Wrong test database")
    by_title = {d["title"]: d for d in json.loads((HERE / "corpus.json").read_bytes())}
    result, sources = {}, set()
    stmt = (
        select(KnowledgeDocument, KnowledgeVersion, KnowledgeChunk)
        .join(KnowledgeVersion, KnowledgeDocument.active_version_id == KnowledgeVersion.id)
        .join(KnowledgeChunk, KnowledgeChunk.version_id == KnowledgeVersion.id)
        .where(KnowledgeDocument.deleted_at.is_(None))
        .order_by(KnowledgeDocument.id, KnowledgeChunk.chunk_index)
    )
    for doc, version, chunk in session.execute(stmt):
        item = by_title[doc.title]
        if chunk.chunk_index == 0:
            assert item["source"] not in sources
            sources.add(item["source"])
            path = ROOT / item["filename"]
            assert digest(path.read_bytes()) == version.content_sha256
            assert version.document_id == doc.id and version.status == "COMPLETED"
            assert (
                version.pipeline_version == PIPELINE
                and version.embedding_model == cfg.embedding_model
            )
            assert version.embedding_dimension == 1024
            pieces = chunks(parse(path, version.mime_type))
            assert len(pieces) == version.chunk_count
        piece = pieces[chunk.chunk_index]
        assert (
            piece.content,
            piece.char_start,
            piece.char_end,
            piece.page_start,
            piece.page_end,
        ) == (chunk.content, chunk.char_start, chunk.char_end, chunk.page_start, chunk.page_end)
        result[chunk.id] = (item["source"], chunk.chunk_index, doc.id, version.version_number)
    assert len(sources) == 200 and len(result) == 1130
    return result


def summary(records):
    report = {}
    for mode in MODES:
        values = defaultdict(list)
        latencies = []
        for r in records:
            hits = r[mode]["hits"]
            for key, val in metrics(r["expected"], [h[0] for h in hits]).items():
                values[key].append(val)
            latencies.append(r[mode]["ms"])
        report[mode] = {k: statistics.mean(v) for k, v in values.items()}
        report[mode].update(
            citations=sum(len(r[mode]["hits"]) for r in records),
            p50=statistics.median(latencies),
            p95=statistics.quantiles(latencies, n=100, method="inclusive")[94],
            p99=statistics.quantiles(latencies, n=100, method="inclusive")[98],
            sequential_qps=1000 / statistics.mean(latencies),
        )
    return report


def run(split):
    cfg = Settings()
    if cfg.sqlalchemy_url.database != "knowops_test" or not __debug__:
        raise RuntimeError("Requires isolated knowops_test with assertions enabled")
    frozen = json.loads((HERE / "freeze.json").read_bytes())
    for name, expected in frozen.items():
        assert digest((HERE / name).read_bytes().replace(b"\r\n", b"\n")) == expected, name
    out = cfg.knowledge_storage_path / "phase1"
    out.mkdir(exist_ok=True)
    if split == "blind":
        for name in ("dev", "validation"):
            assert (out / f"{name}.json").is_file()
    target = out / f"{split}.json"
    if target.exists():
        raise RuntimeError("Run already completed")
    adapter = ApiEmbedding(cfg)
    questions = json.loads((HERE / f"sets/{split}.json").read_bytes())
    engine = create_db_engine(cfg)
    records = []
    batches = []
    rng = random.Random(20261217)
    with create_session_factory(engine)() as session:
        session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
        refs = audit(session, cfg)
        print(split, "verified chunks", len(refs), flush=True)
        for i in range(0, len(questions), 10):
            batch = questions[i : i + 10]
            started = time.perf_counter()
            for attempt in range(4):
                try:
                    vectors = adapter.encode([q["query"] for q in batch])
                    break
                except EmbeddingFailure as error:
                    if not error.retryable or attempt == 3:
                        raise
                    time.sleep(2**attempt)
            batches.append(
                dict(ms=round(1000 * (time.perf_counter() - started), 3), retries=attempt)
            )
            for q, vector in zip(batch, vectors, strict=True):
                entry = dict(id=q["id"], kind=q["kind"], expected=q["relevant_sources"])
                for mode in rng.sample(MODES, len(MODES)):
                    start = time.perf_counter()
                    rows = retrieve(session, cfg, q["query"], vector, mode)
                    ms = round((time.perf_counter() - start) * 1000, 3)
                    hits = []
                    for row in rows:
                        source, index, doc, version = refs[row["chunk_id"]]
                        assert (row["document_id"], row["version_number"], row["chunk_index"]) == (
                            doc,
                            version,
                            index,
                        )
                        hits.append([source, index])
                    entry[mode] = dict(hits=hits, ms=ms)
                records.append(entry)
            print(split, len(records), flush=True)
    result = dict(
        freeze=digest((HERE / "freeze.json").read_bytes()),
        batches=batches,
        metrics=summary(records),
        records=records,
    )
    with target.open("x", encoding="utf8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2)
    print(json.dumps(result["metrics"]), flush=True)


if __name__ == "__main__":
    if sys.argv[1] not in {"dev", "validation", "blind"}:
        raise ValueError("Unknown split")
    run(sys.argv[1])
