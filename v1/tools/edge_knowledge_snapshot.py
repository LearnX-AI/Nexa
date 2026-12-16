"""NEXA-M5-003: a snapshot of what a school node retrieves, for comparing runs.

Asks a fixed set of curriculum queries through the node's local retrieval
(/v1/knowledge/query, no answer cache, no model writing) and records, for each,
the ranked chunk IDs and whether every result carries its provenance. Two
snapshots taken around an event (a restart, a refused package, a reconnect)
must be identical: that is "deterministic, and not silently replaced".

    python -m v1.tools.edge_knowledge_snapshot --out snap.json
    python -m v1.tools.edge_knowledge_snapshot --compare a.json b.json
"""
from __future__ import annotations

import argparse
import json
import sys

import httpx

from v1.identity.tokens import issue_token

QUERIES = [
    "What are the stages of PCR?", "How does gel electrophoresis separate DNA fragments?",
    "Explain natural selection", "What is homeostasis?", "Describe the structure of DNA",
    "What is a covalent bond?", "Explain photosynthesis", "What is an acid?",
    "Newton's second law of motion", "How do enzymes work?",
]
PROVENANCE = ("source_id", "version_id", "title")


def snapshot(url: str) -> dict:
    tok = issue_token("user:knowledge-check", ["student"], "user", 600)
    out = {"queries": {}, "provenance_missing": []}
    with httpx.Client(base_url=url, timeout=120, headers={"Authorization": f"Bearer {tok}"}) as c:
        out["health"] = {k: c.get("/health").json().get(k) for k in ("active_index", "embed_fingerprint", "edge")}
        for q in QUERIES:
            r = c.post("/v1/knowledge/query", json={"query": q, "top_k": 5})
            r.raise_for_status()
            res = r.json()["results"]
            out["queries"][q] = [x["chunk_id"] for x in res]
            for x in res:
                p = x.get("provenance") or {}
                if not all(p.get(k) for k in PROVENANCE):
                    out["provenance_missing"].append({"query": q, "chunk": x["chunk_id"],
                                                      "missing": [k for k in PROVENANCE if not p.get(k)]})
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--url", default="http://127.0.0.1:8103")
    ap.add_argument("--out")
    ap.add_argument("--compare", nargs=2)
    a = ap.parse_args(argv)
    if a.compare:
        x, y = (json.load(open(f)) for f in a.compare)
        diff = [q for q in x["queries"] if x["queries"][q] != y["queries"].get(q)]
        same_index = x["health"] == y["health"]
        print(f"identical results: {len(x['queries']) - len(diff)}/{len(x['queries'])} queries; "
              f"same index and package: {same_index}" + (f"; differ: {diff}" if diff else ""))
        return 0 if not diff and same_index else 1
    s = snapshot(a.url)
    with open(a.out, "w") as fh:
        json.dump(s, fh, indent=1)
    n = sum(len(v) for v in s["queries"].values())
    print(f"{len(s['queries'])} queries, {n} results, provenance missing on {len(s['provenance_missing'])}; "
          f"package {(s['health'].get('edge') or {}).get('package_version')}")
    return 0 if n and not s["provenance_missing"] else 1


if __name__ == "__main__":
    sys.exit(main())
