"""Upload only the new, approved synthetic sources to the isolated VM demo."""

import json
import os
import time
from http.client import HTTPConnection

from build import HERE, ROOT, digest

from app.core.config import Settings


def request(path, payload=None, token="", mime="application/json"):
    conn = HTTPConnection("ragweb", 8080, timeout=60)
    try:
        headers = {"Content-Type": mime}
        if token:
            headers["Authorization"] = "Bearer " + token
        conn.request("GET" if payload is None else "POST", "/api/v1/" + path, payload, headers)
        response = conn.getresponse()
        if response.status not in (200, 202):
            raise RuntimeError(f"{path} HTTP {response.status}")
        return json.load(response)
    finally:
        conn.close()


def main():
    if Settings().sqlalchemy_url.database != "knowops_test":
        raise RuntimeError("Requires isolated knowops_test")
    token = request(
        "auth/login",
        json.dumps({"username": "admin", "password": os.environ["DEMO_ADMIN_PASSWORD"]}),
    )["access_token"]
    base = "knowledge/documents"
    existing = {}
    for n in range(0, 201, 50):
        page = request(f"{base}?limit=50&offset={n}", token=token)
        for row in page["items"]:
            existing[row["title"]] = row["id"]
        if n + 50 >= page["total"]:
            break
    approved = json.loads((ROOT / "policy.json").read_bytes())["source_sha256"]
    corpus = json.loads((HERE / "corpus.json").read_bytes())
    for item in corpus[14:]:
        title = item["title"]
        path = ROOT / item["filename"]
        raw = path.read_bytes()
        if digest(raw) not in approved:
            raise ValueError("Unapproved source")
        if title in existing:
            doc = request(base + "/" + existing[title], token=token)
            version = doc["versions"][0]
            if version["content_sha256"] != digest(raw):
                raise ValueError("Existing title conflict")
            if version["status"] == "FAILED":
                request(base + "/" + doc["id"] + "/retry", b"", token)
            continue
        body = (
            (
                f'--phase1\r\nContent-Disposition: form-data; name="title"\r\n\r\n{title}\r\n'
                f'--phase1\r\nContent-Disposition: form-data; name="file"; filename="{path.name}"'
                "\r\nContent-Type: text/markdown\r\n\r\n"
            ).encode()
            + raw
            + b"\r\n--phase1--\r\n"
        )
        request(base, body, token, "multipart/form-data; boundary=phase1")
        print("accepted", item["source"], flush=True)
        time.sleep(0.15)


if __name__ == "__main__":
    main()
