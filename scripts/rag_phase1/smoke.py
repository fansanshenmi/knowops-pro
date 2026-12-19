"""Compare a small development sample through the authenticated Nginx route."""

import json
import os
import statistics
import time

from build import HERE
from ingest import request

from app.core.config import Settings


def run():
    cfg = Settings()
    if cfg.sqlalchemy_url.database != "knowops_test":
        raise RuntimeError("Test only")
    token = request(
        "auth/login",
        json.dumps({"username": "operator", "password": os.environ["DEMO_OPERATOR_PASSWORD"]}),
    )["access_token"]
    corpus = json.loads((HERE / "corpus.json").read_bytes())
    sources = {item["title"]: item["source"] for item in corpus}
    rows = json.loads((HERE / "sets/dev.json").read_bytes())
    dev = cfg.knowledge_storage_path / "phase1/dev.json"
    records = json.loads(dev.read_bytes())["records"]
    sample = []
    for kind in ("previous", "symptom", "english", "multi", "signal", "negative"):
        i = next(i for i, q in enumerate(rows) if q["kind"] == kind)
        q = rows[i]
        expected = records[i]["rerank"]["hits"]
        assert q["id"] == records[i]["id"]
        times = []
        for _ in range(2):
            start = time.perf_counter()
            data = request("knowledge/search", json.dumps({"query": q["query"], "top_k": 5}), token)
            times.append(round((time.perf_counter() - start) * 1000, 3))
            hits = [[sources[h["document_title"]], h["chunk_index"]] for h in data["items"]]
            assert hits == expected, q["id"]
        sample.append(dict(id=q["id"], kind=kind, hits=hits, ms=times))
    print(
        json.dumps(
            dict(
                sample=sample,
                first_median=statistics.median(s["ms"][0] for s in sample),
                repeat_median=statistics.median(s["ms"][1] for s in sample),
            )
        )
    )


if __name__ == "__main__":
    run()
