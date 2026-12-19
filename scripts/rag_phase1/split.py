"""Create a one-time source-disjoint partition. Never overwrite frozen questions."""

import json
import random
import secrets
import sys

from build import HERE, ROOT, cases, digest, save


def generate(seed):
    rng = random.Random(seed)
    bank = cases()
    keys = list(bank)
    rng.shuffle(keys)
    negatives = (HERE / "negatives.txt").read_text(encoding="utf8").splitlines()
    assert len(negatives) == len(set(negatives)) == 81
    rng.shuffle(negatives)
    previous = [
        dict(query=q["query"], relevant_sources=q["relevant_sources"], kind="previous")
        for name in ("evaluation", "holdout", "expanded")
        for q in json.loads((ROOT / f"{name}.json").read_bytes())["queries"]
    ]
    assert len(previous) == 100
    data = {}
    for name, count, multi, english, logs, empty in [
        ("dev", 70, 18, 18, 13, 31),
        ("validation", 46, 13, 13, 8, 20),
        ("blind", 70, 19, 19, 12, 30),
    ]:
        rows = previous.copy() if name == "dev" else []
        group = [keys.pop() for _ in range(count)]
        for i, key in enumerate(group):
            tech, _, _, metric, _, question, en = bank[key]
            rows.append(dict(query=f"{tech}：{question}？", relevant_sources=[key], kind="symptom"))
            if i < multi:
                other = next(
                    (k for k in group[i + 1 :] if bank[k][0] == tech),
                    group[-1 - i],
                )
                second = bank[other]
                query = f"{tech} 出现{bank[key][2]}，另有{second[0]}提示 {second[3]}，分别查什么？"
                rows.append(dict(query=query, relevant_sources=[key, other], kind="multi"))
            elif i < multi + english:
                query = f"How should I investigate {en} in {tech}?"
                rows.append(dict(query=query, relevant_sources=[key], kind="english"))
            elif i < multi + english + logs:
                query = f"告警片段「{metric}」，下一步先看哪项证据？"
                rows.append(dict(query=query, relevant_sources=[key], kind="signal"))
        for _ in range(empty):
            rows.append(dict(query=negatives.pop(), relevant_sources=[], kind="negative"))
        rng.shuffle(rows)
        data[name] = [dict(id=f"{name}-{n:03}", **q) for n, q in enumerate(rows, 1)]
    return data


if __name__ == "__main__":
    seed = int(sys.argv[1]) if len(sys.argv) > 1 else secrets.randbits(64)
    target = HERE / "sets"
    target.mkdir()
    sets = generate(seed)
    assert len({r["query"] for rows in sets.values() for r in rows}) == 500
    for name, rows in sets.items():
        save(target / f"{name}.json", rows)
    save(
        target / "manifest.json",
        {
            "seed": seed,
            "sha256": {name: digest((target / f"{name}.json").read_bytes()) for name in sets},
        },
    )
    policy = json.loads((ROOT / "policy.json").read_bytes())
    policy["query_sha256"] = sorted(
        set(policy["query_sha256"])
        | {digest(q["query"].encode()) for rows in sets.values() for q in rows}
    )
    save(ROOT / "policy.json", policy)
