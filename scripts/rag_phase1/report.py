"""Verify and summarize frozen results without querying the service or reading credentials."""

import json
import statistics
from collections import Counter

from benchmark import MODES, metrics, summary
from build import HERE, digest, save

OUTPUT = HERE.parents[1] / "docs/rag-phase1"


def load(name):
    result = json.loads((OUTPUT / f"{name}.json").read_bytes())
    questions = json.loads((HERE / f"sets/{name}.json").read_bytes())
    assert result["freeze"] == digest((HERE / "freeze.json").read_bytes())
    assert summary(result["records"]) == result["metrics"]
    for q, record in zip(questions, result["records"], strict=True):
        assert record["id"] == q["id"]
        assert record["expected"] == q["relevant_sources"]
        for mode in MODES:
            assert len(record[mode]["hits"]) <= 5 and record[mode]["ms"] > 0
    return result


def score(row, mode):
    return metrics(row["expected"], [h[0] for h in row[mode]["hits"]])


def analyze():
    results = {name: load(name) for name in ("dev", "validation", "blind")}
    rows = [row for result in results.values() for row in result["records"]]
    blind = results["blind"]["records"]
    answerable = [r for r in blind if r["expected"]]
    report = {name: result["metrics"] for name, result in results.items()}
    report["all"] = summary(rows)
    report["previous"] = summary([r for r in rows if r["kind"] == "previous"])
    report["by_kind"] = {
        kind: summary([r for r in blind if r["kind"] == kind])
        for kind in sorted({r["kind"] for r in blind})
    }
    report["blind_counts"] = {
        mode: {
            "empty_negatives": sum(not r[mode]["hits"] for r in blind if not r["expected"]),
            "first_hit": sum(score(r, mode)["r1"] > 0 for r in answerable),
            "fully_recalled": sum(score(r, mode)["r5"] == 1 for r in answerable),
            "empty_positives": sum(not r[mode]["hits"] for r in answerable),
            "missed": [r["id"] for r in answerable if score(r, mode)["r5"] < 1],
            "false_positives": [r["id"] for r in blind if not r["expected"] and r[mode]["hits"]],
            "vs_vector": dict(
                Counter(
                    "win" if a > b else "loss" if a < b else "tie"
                    for a, b in (
                        (score(r, mode)["r5"], score(r, "vector")["r5"]) for r in answerable
                    )
                )
            ),
        }
        for mode in MODES
    }
    batches = [b for result in results.values() for b in result["batches"]]
    report["embedding"] = {
        "batches": len(batches),
        "retries": sum(b["retries"] for b in batches),
        "batch_p50": statistics.median(b["ms"] for b in batches),
        "batch_p95": statistics.quantiles((b["ms"] for b in batches), n=100, method="inclusive")[
            94
        ],
    }
    return report


if __name__ == "__main__":
    save(OUTPUT / "summary.json", analyze())
