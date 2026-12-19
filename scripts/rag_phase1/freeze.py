"""Pin code and source/question manifests before looking at any scores."""

import json

from build import HERE, digest

paths = [
    "build.py",
    "split.py",
    "benchmark.py",
    "cases.txt",
    "negatives.txt",
    "corpus.json",
    "sets/manifest.json",
    "sets/dev.json",
    "sets/validation.json",
    "sets/blind.json",
    "../../backend/app/knowledge/embedding.py",
    "../../backend/app/knowledge/parsing.py",
    "../../backend/app/knowledge/ranking.py",
    "../../backend/app/knowledge/synthetic/policy.json",
    "../../backend/app/services/knowledge_search.py",
]

if __name__ == "__main__":
    hashes = {p: digest((HERE / p).read_bytes().replace(b"\r\n", b"\n")) for p in paths}
    with (HERE / "freeze.json").open("x", encoding="utf8", newline="\n") as stream:
        json.dump(hashes, stream, indent=2)
        stream.write("\n")
