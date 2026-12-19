import hashlib
import json
from pathlib import Path

import pytest

from app.knowledge.parsing import chunks, parse

BASE = Path(__file__).resolve().parents[2]
DATA = BASE / "scripts/rag_phase1"
ROOT = BASE / "backend/app/knowledge/synthetic"


def test_complete_corpus_and_provenance():
    catalog = json.loads((DATA / "corpus.json").read_bytes())
    assert len({d["title"] for d in catalog}) == len(catalog) == 200
    assert len({d["source"] for d in catalog}) == 200
    texts = set()
    for item in catalog:
        file = ROOT / item["filename"]
        doc = parse(file, "application/pdf" if file.suffix == ".pdf" else "text/plain")
        pieces = chunks(doc)
        assert len(pieces) == (6 if item["source"].startswith("R") else 1)
        for i, p in enumerate(pieces):
            assert p.index == i and p.content == doc.text[p.char_start : p.char_end]
            assert p.content not in texts
            texts.add(p.content)
    assert len(texts) == 1130


def test_partition_integrity_and_policy():
    catalog = json.loads((DATA / "corpus.json").read_bytes())
    known = {d["source"] for d in catalog}
    policy = json.loads((ROOT / "policy.json").read_bytes())
    hashes = json.loads((DATA / "sets/manifest.json").read_bytes())["sha256"]
    seen, sources = set(), set()
    for split, count in [("dev", 250), ("validation", 100), ("blind", 150)]:
        raw = (DATA / f"sets/{split}.json").read_bytes()
        assert hashlib.sha256(raw).hexdigest() == hashes[split]
        rows = json.loads(raw)
        assert len(rows) == count
        assert sum(not r["relevant_sources"] for r in rows) == count // 5
        group = {s for row in rows for s in row["relevant_sources"]}
        assert group <= known and not group.intersection(sources)
        sources.update(group)
        for row in rows:
            query = row["query"]
            assert query not in seen
            seen.add(query)
            assert hashlib.sha256(query.encode()).hexdigest() in policy["query_sha256"]
    assert sources == known


def test_rank_metrics_count_duplicate_document_once(monkeypatch):
    monkeypatch.syspath_prepend(str(DATA))
    from benchmark import metrics

    values = metrics(["A", "B"], ["Z", "A", "A", "X", "B"])
    assert values["r1"] == 0 and values["r3"] == 0.5 and values["r5"] == 1
    assert values["p5"] == 0.4 and values["mrr5"] == 0.5
    assert values["ndcg5"] == pytest.approx(0.62405, abs=0.001)
    assert metrics([], []) == {"rejected": 1}
    assert metrics([], ["A"]) == {"rejected": 0}
    assert metrics(["A"], [])["false_reject"] == 1
